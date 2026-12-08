"""Changeset baselines and the audit schema migration (B23; ADR 0001, findings 19, 26).

``from_time="AUDIT_MANAGER"`` starts at the window end of the latest baseline:
a successful, uncapped WFS fetch of the same item with the same filter
signature. Exports, capped queries, differently filtered queries and failed
downloads are never baselines. The item metadata is replayed from the recorded
LINZ responses (see ``linz_fixtures.py``).
"""

import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest

from kapipy.custom_errors import BadRequest
from kapipy.gis import GISK
from linz_fixtures import WFS_URL, audit_rows, form_of, load_cassette, needs_geopandas, replay, signature

API_KEY = "dummy-key"

# The audit table as kapipy 0.4.3 created it.
LEGACY_DDL = """
CREATE TABLE requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    item_id INTEGER,
    item_kind TEXT,
    item_type TEXT,
    request_type TEXT,
    request_url TEXT,
    request_method TEXT,
    request_time TEXT,
    request_headers TEXT,
    request_params TEXT,
    total_features INTEGER
);
CREATE INDEX idx_requests_item_id ON requests (item_id);
CREATE INDEX idx_requests_request_time ON requests (request_time);
"""


def wfs_windows(router):
    """(typeNames, from, to) of every WFS POST, with None for a plain query."""
    windows = []
    for call in router.calls:
        if call.request.method != "POST" or str(call.request.url) != WFS_URL:
            continue
        form = form_of(call.request)
        start = end = None
        if "viewparams" in form:
            from_part, to_part = form["viewparams"].split(";")
            start, end = from_part.removeprefix("from:"), to_part.removeprefix("to:")
        windows.append((form["typeNames"], start, end))
    return windows


def run(item_id, action, folder):
    """Runs ``action(item)`` with auditing on; returns the WFS windows and audit rows."""
    with replay(item_id) as router:
        gis = GISK(name="linz", api_key=API_KEY)
        gis.audit.enable_auditing(str(folder))
        action(gis.content.get(item_id))
        windows = wfs_windows(router)
    return windows, audit_rows(gis)


def naive(window_end):
    return datetime.fromisoformat(window_end).astimezone(timezone.utc).replace(tzinfo=None).isoformat(
        timespec="microseconds"
    )


# --- chaining ----------------------------------------------------------------------


def test_chain_has_no_gap_and_no_overlap(tmp_path):
    def action(item):
        item.query()
        item.query(from_time="AUDIT_MANAGER")
        item.query(from_time="AUDIT_MANAGER")

    windows, rows = run("50318", action, tmp_path)
    (_, _, _), (_, from1, to1), (_, from2, to2) = windows
    # Each changeset starts exactly where the previous fetch's window ended.
    assert from1 == naive(rows[0]["window_end"])
    assert to1 == naive(rows[1]["window_end"])
    assert from2 == to1
    assert to2 == naive(rows[2]["window_end"])
    # Windows clock resolution can make consecutive instants equal.
    assert from1 <= to1 <= to2


def test_explicit_changeset_is_a_baseline(tmp_path):
    def action(item):
        item.query(from_time="2026-01-01T00:00:00", to_time="2026-02-01T00:00:00Z")
        item.query(from_time="AUDIT_MANAGER", to_time="2026-03-01T00:00:00")

    windows, _ = run("50318", action, tmp_path)
    assert windows[1] == ("layer-50318-changeset", "2026-02-01T00:00:00.000000", "2026-03-01T00:00:00")


def test_overlap_moves_the_start_back(tmp_path):
    def action(item):
        item.query(from_time="2026-01-01T00:00:00", to_time="2026-02-01T00:00:00")
        item.query(from_time="AUDIT_MANAGER", to_time="2026-03-01T00:00:00", overlap=timedelta(days=1))

    windows, rows = run("50318", action, tmp_path)
    assert windows[1][1] == "2026-01-31T00:00:00.000000"
    # The window end is still the to that was sent.
    assert rows[1]["window_end"] == "2026-03-01T00:00:00.000000+00:00"


def test_overlap_without_audit_manager_raises(tmp_path):
    with replay("50318"):
        item = GISK(name="linz", api_key=API_KEY).content.get("50318")
        with pytest.raises(ValueError, match="overlap can only be used"):
            item.query(from_time="2026-01-01", overlap=timedelta(days=1))
        with pytest.raises(ValueError, match="overlap can only be used"):
            item.query(overlap=timedelta(days=1))


def test_baseline_ties_go_to_the_latest_row(tmp_path):
    def action(item):
        item.query(from_time="2026-01-01", to_time="2026-02-01T00:00:00")
        item.query(from_time="2025-01-01", to_time="2026-02-01T00:00:00")
        item.query(from_time="AUDIT_MANAGER", to_time="2026-03-01T00:00:00")

    windows, _ = run("50318", action, tmp_path)
    assert windows[2][1] == "2026-02-01T00:00:00.000000"


# --- never a baseline --------------------------------------------------------------


@pytest.mark.parametrize(
    "first",
    [
        pytest.param(lambda item: item.export("geopackage"), id="export"),
        pytest.param(lambda item: item.query(result_record_count=2), id="capped"),
        pytest.param(lambda item: item.query(cql_filter="name = 'x'"), id="other-filter"),
        pytest.param(lambda item: item.query(from_time="2026-01-01", to_time="yesterday"), id="unparseable-to"),
    ],
)
def test_not_a_baseline(first, tmp_path):
    def action(item):
        first(item)
        item.query(from_time="AUDIT_MANAGER")

    windows, rows = run("50318", action, tmp_path)
    assert windows[-1] == ("layer-50318", None, None)
    assert rows[0]["filter_signature"] is None or rows[0]["filter_signature"] != rows[-1]["filter_signature"]


def test_filtered_sync_chains_on_its_own_filter(tmp_path):
    def action(item):
        item.query(cql_filter="name = 'x'")
        item.query()
        item.query(from_time="AUDIT_MANAGER", cql_filter="name = 'x'")

    windows, rows = run("50318", action, tmp_path)
    assert windows[2][1] == naive(rows[0]["window_end"])
    assert rows[0]["filter_signature"] == signature("layer-50318", "name = 'x'", None)


def test_failed_download_writes_no_row(tmp_path):
    # The item metadata comes from the cassette; every WFS request fails with 400.
    exchanges = [x for x in load_cassette("50318")["exchanges"] if x["method"] == "GET"]

    def answer(request):
        for exchange in exchanges:
            if exchange["url"] == str(request.url):
                return httpx.Response(exchange["status"], json=exchange["json"])
        return httpx.Response(400, json={"error": "bad request"})

    gis = GISK(name="linz", api_key=API_KEY, transport=httpx.MockTransport(answer))
    gis.audit.enable_auditing(str(tmp_path))
    item = gis.content.get("50318")
    with pytest.raises(BadRequest):
        item.query()
    assert audit_rows(gis) == []


# --- migration ---------------------------------------------------------------------


def legacy_db(folder: Path) -> Path:
    path = folder / "audit_db.sqlite"
    conn = sqlite3.connect(path)
    conn.executescript(LEGACY_DDL)
    conn.executemany(
        "INSERT INTO requests (item_id, item_kind, item_type, request_type, request_url, request_method,"
        " request_time, request_headers, request_params, total_features) VALUES (?,?,?,?,?,?,?,?,?,?)",
        [
            (50318, "vector", "layer", "wfs-query", WFS_URL, "POST", "2026-01-01T00:00:00", "{}", "{}", 5),
            (50318, "vector", "layer", "export", "x", "POST", "2026-01-02T00:00:00", "{}", "{}", None),
            (50318, "vector", "layer", "wfs-query", WFS_URL, "POST", "", "{}", "{}", 5),
        ],
    )
    conn.commit()
    conn.close()
    return path


def schema(path):
    conn = sqlite3.connect(path)
    try:
        columns = [row[1] for row in conn.execute("PRAGMA table_info(requests)")]
        indexes = {row[1] for row in conn.execute("PRAGMA index_list(requests)")}
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        rows = conn.execute("SELECT window_end, filter_signature FROM requests ORDER BY id").fetchall()
        return columns, indexes, version, rows
    finally:
        conn.close()


def test_migration_of_a_legacy_database(tmp_path):
    path = legacy_db(tmp_path)
    GISK(name="linz", api_key=API_KEY).audit.enable_auditing(str(tmp_path))
    columns, indexes, version, rows = schema(path)
    assert columns[-2:] == ["window_end", "filter_signature"]
    assert "idx_requests_baseline" in indexes
    assert version == 1
    assert rows == [
        ("2026-01-01T00:00:00.000000+00:00", None),
        ("2026-01-02T00:00:00.000000+00:00", None),
        (None, None),
    ]


def test_migration_runs_once(tmp_path):
    path = legacy_db(tmp_path)
    GISK(name="linz", api_key=API_KEY).audit.enable_auditing(str(tmp_path))
    once = schema(path)
    GISK(name="linz", api_key=API_KEY).audit.enable_auditing(str(tmp_path))
    assert schema(path) == once


def test_fresh_database_has_the_current_schema(tmp_path):
    GISK(name="linz", api_key=API_KEY).audit.enable_auditing(str(tmp_path))
    columns, indexes, version, rows = schema(tmp_path / "audit_db.sqlite")
    assert columns[-2:] == ["window_end", "filter_signature"]
    assert "idx_requests_baseline" in indexes
    assert version == 1
    assert rows == []


def test_first_audit_manager_query_after_upgrade_is_a_full_query(tmp_path):
    legacy_db(tmp_path)

    def action(item):
        first = item.query(from_time="AUDIT_MANAGER")
        assert first.is_changeset is False
        second = item.query(from_time="AUDIT_MANAGER")
        assert second.is_changeset is True

    windows, rows = run("50318", action, tmp_path)
    assert windows[0] == ("layer-50318", None, None)
    assert windows[1][1] == naive(rows[3]["window_end"])


# --- GISK.reset (finding 26) -------------------------------------------------------


def test_reset_keeps_the_audit_settings(tmp_path):
    gis = GISK(name="linz", api_key=API_KEY)
    gis.audit.enable_auditing(str(tmp_path), retain_data=False)
    old = gis.audit
    gis.reset()
    assert gis.audit is not old
    assert (gis.audit.enabled, gis.audit.folder, gis.audit.retain_data) == (True, str(tmp_path), False)
    assert (tmp_path / "audit_db.sqlite").exists()


# --- the same geometry gives the same signature ------------------------------------


@needs_geopandas
def test_same_geometry_filter_chains(tmp_path):
    import geopandas as gpd
    from shapely.geometry import Polygon

    def area():
        ring = [(1748000, 5428000), (1749000, 5428000), (1749000, 5429000), (1748000, 5429000)]
        return gpd.GeoDataFrame(geometry=[Polygon(ring)], crs="EPSG:2193")

    def action(item):
        item.query(filter_geometry=area())
        item.query(from_time="AUDIT_MANAGER", filter_geometry=area())

    windows, rows = run("50318", action, tmp_path)
    assert rows[0]["filter_signature"] is not None
    assert rows[1]["filter_signature"] == rows[0]["filter_signature"]
    assert windows[1][1] == naive(rows[0]["window_end"])
