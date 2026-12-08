"""Unit tests for the pure query helpers in ``kapipy._query`` (B22). No HTTP."""

import re
from dataclasses import asdict
from datetime import datetime

import pytest

from kapipy._query import (
    AuditRecord,
    ChangesetWindow,
    build_audit_record,
    resolve_changeset_window,
    type_name_for,
)
from kapipy.wfs_utils import WFS_REQUEST_HEADERS, wfs_request_params


def never_called():
    raise AssertionError("must not be called")


def resolve(from_time, to_time, *, supports=True, enabled=never_called,
            latest=never_called, now=lambda: "NOW"):
    return resolve_changeset_window(
        from_time,
        to_time,
        item_id=1,
        supports_changesets=supports,
        audit_enabled=enabled,
        latest_request_time=latest,
        now=now,
    )


# --- resolve_changeset_window ----------------------------------------------------


def test_no_times_is_a_plain_query_without_checks():
    # supports=False shows the changeset check is skipped for a plain query.
    assert resolve(None, None, supports=False) == ChangesetWindow(None, False)


def test_explicit_window_sent_unchanged():
    window = resolve("2026-01-01", "2026-01-02T00:00:00Z")
    assert window == ChangesetWindow("from:2026-01-01;to:2026-01-02T00:00:00Z", True)


def test_to_time_defaults_to_now():
    assert resolve("A", None).viewparams == "from:A;to:NOW"


def test_default_now_is_naive_utc_iso_with_microseconds():
    window = resolve_changeset_window(
        "A", None, item_id=1, supports_changesets=True,
        audit_enabled=never_called, latest_request_time=never_called,
    )
    to_time = window.viewparams.split(";to:")[1]
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{6}", to_time)


def test_unsupported_item_raises_before_missing_from_time():
    with pytest.raises(ValueError, match="does not support changesets"):
        resolve(None, "B", supports=False)


def test_to_time_without_from_time_raises():
    with pytest.raises(ValueError, match="from_time must be provided"):
        resolve(None, "B")


def test_audit_manager_disabled_raises_without_lookup():
    with pytest.raises(ValueError, match="not enabled"):
        resolve("AUDIT_MANAGER", None, enabled=lambda: False)


def test_audit_manager_uses_latest_request_time():
    window = resolve("AUDIT_MANAGER", "B", enabled=lambda: True, latest=lambda: "T0")
    assert window == ChangesetWindow("from:T0;to:B", True)


@pytest.mark.parametrize("to_time", [None, "B"])
def test_audit_manager_without_record_is_a_plain_query(to_time):
    window = resolve("AUDIT_MANAGER", to_time, enabled=lambda: True, latest=lambda: None)
    assert window == ChangesetWindow(None, False)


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
