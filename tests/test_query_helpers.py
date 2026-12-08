"""Unit tests for the pure query helpers in ``kapipy._query`` (B22). No HTTP."""

import re
from dataclasses import asdict
import hashlib
import logging
from datetime import datetime, timedelta, timezone

import pytest

from kapipy._query import (
    AuditRecord,
    ChangesetWindow,
    build_audit_record,
    filter_signature,
    parse_utc,
    resolve_changeset_window,
    window_end_text,
    wire_time,
    type_name_for,
)
from kapipy.wfs_utils import WFS_REQUEST_HEADERS, wfs_request_params


NOW = datetime(2026, 3, 4, 5, 6, 7, tzinfo=timezone.utc)
NOW_WIRE = "2026-03-04T05:06:07.000000"


def never_called():
    raise AssertionError("must not be called")


def resolve(from_time, to_time, *, supports=True, enabled=never_called,
            baseline=never_called, overlap=None, now=lambda: NOW):
    return resolve_changeset_window(
        from_time,
        to_time,
        item_id=1,
        supports_changesets=supports,
        audit_enabled=enabled,
        baseline_window_end=baseline,
        overlap=overlap,
        now=now,
    )


# --- resolve_changeset_window ----------------------------------------------------


def test_no_times_is_a_plain_query_without_checks():
    # supports=False shows the changeset check is skipped for a plain query.
    assert resolve(None, None, supports=False) == ChangesetWindow(None, False)


def test_explicit_window_sent_unchanged():
    window = resolve("2026-01-01", "2026-01-02T00:00:00Z")
    assert window == ChangesetWindow(
        "from:2026-01-01;to:2026-01-02T00:00:00Z",
        True,
        datetime(2026, 1, 2, tzinfo=timezone.utc),
    )


def test_to_time_defaults_to_now():
    window = resolve("A", None)
    assert window.viewparams == f"from:A;to:{NOW_WIRE}"
    assert window.window_end == NOW


def test_default_now_is_naive_utc_iso_with_microseconds():
    window = resolve_changeset_window(
        "A", None, item_id=1, supports_changesets=True,
        audit_enabled=never_called, baseline_window_end=never_called,
    )
    to_time = window.viewparams.split(";to:")[1]
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{6}", to_time)
    assert window.window_end.tzinfo is timezone.utc


def test_offset_to_time_is_sent_unchanged_and_ends_in_utc():
    window = resolve("A", "2026-01-02T12:00:00+12:00")
    assert window.viewparams == "from:A;to:2026-01-02T12:00:00+12:00"
    assert window.window_end == datetime(2026, 1, 2, tzinfo=timezone.utc)


def test_unparseable_to_time_is_sent_but_has_no_window_end(caplog):
    window = resolve("A", "yesterday")
    assert window.viewparams == "from:A;to:yesterday"
    assert window.is_changeset is True
    assert window.window_end is None
    assert "cannot be a baseline" in caplog.text


def test_unsupported_item_raises_before_missing_from_time():
    with pytest.raises(ValueError, match="does not support changesets"):
        resolve(None, "B", supports=False)


def test_to_time_without_from_time_raises():
    with pytest.raises(ValueError, match="from_time must be provided"):
        resolve(None, "B")


def test_audit_manager_disabled_raises_without_lookup():
    with pytest.raises(ValueError, match="not enabled"):
        resolve("AUDIT_MANAGER", None, enabled=lambda: False)


def test_audit_manager_starts_at_the_baseline_window_end():
    window = resolve(
        "AUDIT_MANAGER", None, enabled=lambda: True,
        baseline=lambda: "2026-01-01T00:00:00.250000+00:00",
    )
    assert window == ChangesetWindow(
        f"from:2026-01-01T00:00:00.250000;to:{NOW_WIRE}", True, NOW
    )


def test_audit_manager_overlap_moves_the_start_back():
    window = resolve(
        "AUDIT_MANAGER", "2026-02-01T00:00:00", enabled=lambda: True,
        baseline=lambda: "2026-01-10T00:00:00.000000+00:00", overlap=timedelta(days=1),
    )
    assert window.viewparams == "from:2026-01-09T00:00:00.000000;to:2026-02-01T00:00:00"


@pytest.mark.parametrize("to_time", [None, "B"])
def test_audit_manager_without_baseline_is_a_plain_query(to_time, caplog):
    with caplog.at_level(logging.INFO, logger="kapipy._query"):
        window = resolve("AUDIT_MANAGER", to_time, enabled=lambda: True, baseline=lambda: None)
    assert window == ChangesetWindow(None, False)
    assert any(
        r.levelno == logging.INFO and "No changeset baseline" in r.getMessage()
        for r in caplog.records
    )


@pytest.mark.parametrize("from_time", [None, "2026-01-01"])
def test_overlap_without_audit_manager_raises(from_time):
    with pytest.raises(ValueError, match="overlap can only be used"):
        resolve(from_time, None, overlap=timedelta(hours=1))


@pytest.mark.parametrize("overlap", [timedelta(seconds=-1), 3600])
def test_overlap_must_be_a_non_negative_timedelta(overlap):
    with pytest.raises(ValueError, match="non-negative"):
        resolve("AUDIT_MANAGER", None, enabled=lambda: True, baseline=lambda: None, overlap=overlap)


# --- parse_utc and the stored and sent forms ----------------------------------------


@pytest.mark.parametrize(
    "text, expected",
    [
        ("2026-01-01", datetime(2026, 1, 1, tzinfo=timezone.utc)),
        ("2026-01-01T10:00:00", datetime(2026, 1, 1, 10, tzinfo=timezone.utc)),
        ("2026-01-01T10:00:00Z", datetime(2026, 1, 1, 10, tzinfo=timezone.utc)),
        ("2026-01-01T22:00:00+12:00", datetime(2026, 1, 1, 10, tzinfo=timezone.utc)),
        ("not a time", None),
        ("", None),
        (None, None),
    ],
)
def test_parse_utc(text, expected):
    assert parse_utc(text) == expected


def test_window_end_and_wire_forms_always_have_microseconds():
    value = datetime(2026, 1, 1, tzinfo=timezone.utc)
    assert window_end_text(value) == "2026-01-01T00:00:00.000000+00:00"
    assert wire_time(value) == "2026-01-01T00:00:00.000000"
    assert parse_utc(window_end_text(value)) == value


# --- filter_signature --------------------------------------------------------------


def test_filter_signature_known_answer():
    # Pinned: changing it would orphan every stored baseline.
    payload = '{"bbox":null,"cql_filter":"a = 1","type_name":"layer-50318"}'
    assert filter_signature("layer-50318", "a = 1", None) == hashlib.sha256(payload.encode()).hexdigest()


def test_filter_signature_ignores_changeset_suffix():
    assert filter_signature("layer-1-changeset", None, None) == filter_signature("layer-1", None, None)


@pytest.mark.parametrize(
    "other",
    [("layer-2", None, None), ("layer-1", "a = 1", None), ("layer-1", None, "1,2,3,4")],
)
def test_filter_signature_differs_by_filter(other):
    assert filter_signature(*other) != filter_signature("layer-1", None, None)


# --- type_name_for -----------------------------------------------------------------


@pytest.mark.parametrize(
    "is_changeset, expected", [(False, "layer-50318"), (True, "layer-50318-changeset")]
)
def test_type_name_for(is_changeset, expected):
    assert type_name_for("layer", 50318, is_changeset) == expected


# --- build_audit_record ------------------------------------------------------------


def record(is_changeset=False, **params):
    return build_audit_record(
        item_id=1,
        item_kind="vector",
        item_type="layer",
        is_changeset=is_changeset,
        url="https://example.test/services/wfs",
        headers=WFS_REQUEST_HEADERS,
        wfs_params=params,
        request_time=datetime(2026, 1, 1),
        total_features=7,
    )


def test_audit_record_fields_match_add_request_record():
    assert asdict(record(typeNames="layer-1")) == {
        "item_id": 1,
        "item_kind": "vector",
        "item_type": "layer",
        "request_type": "wfs-query",
        "request_url": "https://example.test/services/wfs",
        "request_method": "POST",
        "request_time": datetime(2026, 1, 1),
        "request_headers": {"Content-Type": "application/x-www-form-urlencoded"},
        "request_params": {"typeNames": "layer-1"},
        "total_features": 7,
        "window_end": None,
        "filter_signature": None,
    }
    assert isinstance(record(), AuditRecord)


def test_audit_record_changeset_request_type():
    assert record(is_changeset=True).request_type == "wfs-changeset"


def test_audit_record_drops_paging_keys_and_keeps_none_values():
    params = record(typeNames="t", startIndex=0, count=10, viewparams=None).request_params
    assert params == {"typeNames": "t", "viewparams": None}


def test_audit_record_copies_headers():
    rec = record()
    rec.request_headers["Authorization"] = "x"
    assert "Authorization" not in WFS_REQUEST_HEADERS


# --- wfs_request_params ------------------------------------------------------------


def test_wfs_request_params_leaves_out_download_only_arguments():
    params = wfs_request_params(
        typeNames="table-1",
        viewparams=None,
        cql_filter="a=1",
        out_fields=["a", "b"],
        result_record_count=5,
        page_count=2,
        cache_mode="DISK",
        temp_file_path="x.geojson",
    )
    assert params == {
        "service": "WFS",
        "version": "2.0.0",
        "request": "GetFeature",
        "outputFormat": "json",
        "typeNames": "table-1",
        "srsName": "EPSG:2193",
        "viewparams": None,
        "cql_filter": "a=1",
        "PropertyName": "(a,b)",
    }
