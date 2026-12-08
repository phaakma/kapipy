"""Characterisation tests: the record the audit manager writes.

These pin kapipy 0.4.3's audit database: one row per ``query()`` or
``export()``, with every column as written. ``request_time`` is UTC, naive, in
whole seconds. ``request_headers`` and ``request_params`` are JSON, and never
hold the API key. The item metadata is replayed from the recorded LINZ
responses (see ``linz_fixtures.py``).

The rows are read from the SQLite file, as a user would read them: the schema
is public. B23 (0.5) added ``window_end`` (aware UTC ISO text with microseconds)
and ``filter_signature`` (NULL for exports and capped queries), and rows are
written only after a successful request. ``GISK.reset()`` keeps the audit
settings (finding 26).

A deliberate change updates the pinned value in the same PR, with a changelog
line, and the PR description names it.
"""

import json
import re
from datetime import datetime, timezone

import pytest

from kapipy.gis import GISK
from linz_fixtures import API_URL, EXPORT_URL, WFS_URL, audit_rows, replay, signature

API_KEY = "dummy-key"
WFS_HEADERS = {"Content-Type": "application/x-www-form-urlencoded"}
WFS_PARAMS = {"service": "WFS", "version": "2.0.0", "request": "GetFeature", "outputFormat": "json"}
WHOLE_SECONDS = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d")
AWARE_MICROSECONDS = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{6}\+00:00")
# A full query's window_end is checked against the clock in ``audited``.
NOW = "<now>"


def utc_now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def audited(item_id, action, tmp_path):
    """
    Runs ``action(item)`` with auditing on, and returns the audit rows with
    ``request_time`` checked and removed and the JSON columns parsed.
    """
    before = utc_now().replace(microsecond=0)
    with replay(item_id):
        gis = GISK(name="linz", api_key=API_KEY)
        gis.audit.enable_auditing(str(tmp_path))
        action(gis.content.get(item_id))
    after = utc_now()
    rows = audit_rows(gis)
    for row in rows:
        assert API_KEY not in json.dumps(row)
        request_time = row.pop("request_time")
        assert WHOLE_SECONDS.fullmatch(request_time)
        assert before <= datetime.fromisoformat(request_time) <= after
        window_end = row["window_end"]
        if window_end is not None:
            assert AWARE_MICROSECONDS.fullmatch(window_end)
            if row["request_type"] == "wfs-query":
                instant = datetime.fromisoformat(window_end).replace(tzinfo=None)
                assert before <= instant <= after
                row["window_end"] = NOW
        row["request_headers"] = json.loads(row["request_headers"])
        row["request_params"] = json.loads(row["request_params"])
    return rows


def test_layer_query(tmp_path):
    rows = audited("50318", lambda item: item.query(), tmp_path)
    assert rows == [
        {
            "id": 1,
            "item_id": 50318,
            "item_kind": "vector",
            "item_type": "layer",
            "request_type": "wfs-query",
            "request_url": WFS_URL,
            "request_method": "POST",
            "request_headers": WFS_HEADERS,
            "request_params": {**WFS_PARAMS, "typeNames": "layer-50318", "srsName": "EPSG:2193", "viewparams": None},
            "total_features": 5,
            "window_end": NOW,
            "filter_signature": signature("layer-50318", None, None),
        }
    ]


def test_layer_query_with_options(tmp_path):
    def action(item):
        item.query(out_sr=4326, out_fields=["name", "t50_fid"], cql_filter="name = 'x'", result_record_count=3)

    [row] = audited("50318", action, tmp_path)
    assert row["request_params"] == {
        **WFS_PARAMS,
        "typeNames": "layer-50318",
        "srsName": "EPSG:4326",
        "viewparams": None,
        "cql_filter": "name = 'x'",
        "PropertyName": "(name,t50_fid)",
    }
    assert row["total_features"] == 3
    # A capped query is never a baseline.
    assert row["window_end"] == NOW
    assert row["filter_signature"] is None


def test_table_query(tmp_path):
    rows = audited("113761", lambda item: item.query(), tmp_path)
    assert rows == [
        {
            "id": 1,
            "item_id": 113761,
            "item_kind": "table",
            "item_type": "table",
            "request_type": "wfs-query",
            "request_url": WFS_URL,
            "request_method": "POST",
            "request_headers": WFS_HEADERS,
            # A table query sends the default srsName.
            "request_params": {**WFS_PARAMS, "typeNames": "table-113761", "srsName": "EPSG:2193", "viewparams": None},
            "total_features": 5,
            "window_end": NOW,
            "filter_signature": signature("table-113761", None, None),
        }
    ]


def test_changeset_query(tmp_path):
    window = {"from_time": "2026-01-01T00:00:00", "to_time": "2026-02-01T00:00:00"}
    [row] = audited("50318", lambda item: item.query(**window), tmp_path)
    assert row["request_type"] == "wfs-changeset"
    assert row["request_params"] == {
        **WFS_PARAMS,
        "typeNames": "layer-50318-changeset",
        "srsName": "EPSG:2193",
        "viewparams": "from:2026-01-01T00:00:00;to:2026-02-01T00:00:00",
    }
    assert row["total_features"] == 0  # the canned changeset page is empty
    # The window end is the to that was sent; the signature is the base type name's.
    assert row["window_end"] == "2026-02-01T00:00:00.000000+00:00"
    assert row["filter_signature"] == signature("layer-50318", None, None)


def test_one_row_per_request(tmp_path):
    def action(item):
        item.query()
        item.query(from_time="AUDIT_MANAGER")
        item.export("geopackage")

    rows = audited("50318", action, tmp_path)
    assert [(r["id"], r["request_type"]) for r in rows] == [(1, "wfs-query"), (2, "wfs-changeset"), (3, "export")]


@pytest.mark.parametrize(
    "item_id, kind, item_type, body",
    [
        pytest.param(
            "50318",
            "vector",
            "layer",
            {
                "items": [{"item": f"{API_URL}layers/50318/"}],
                "formats": {"vector": "application/x-ogc-gpkg"},
                "crs": "EPSG:2193",
            },
            id="layer",
        ),
        pytest.param(
            "113761",
            "table",
            "table",
            {"items": [{"item": f"{API_URL}tables/113761/"}], "formats": {"table": "application/x-ogc-gpkg"}},
            id="table",
        ),
    ],
)
def test_export(item_id, kind, item_type, body, tmp_path):
    rows = audited(item_id, lambda item: item.export("geopackage"), tmp_path)
    assert rows == [
        {
            "id": 1,
            "item_id": int(item_id),
            "item_kind": kind,
            "item_type": item_type,
            "request_type": "export",
            "request_url": EXPORT_URL,
            "request_method": "POST",
            "request_headers": {},
            "request_params": body,
            "total_features": None,
            "window_end": None,
            "filter_signature": None,
        }
    ]


def test_nothing_is_written_with_auditing_off():
    with replay("50318"):
        gis = GISK(name="linz", api_key=API_KEY)
        item = gis.content.get("50318")
        item.query()
        item.export("geopackage")
    assert gis.audit.enabled is False
    assert gis.audit.folder is None
