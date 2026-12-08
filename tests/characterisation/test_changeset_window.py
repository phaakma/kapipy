"""Characterisation tests: the changeset request ``query()`` sends.

These pin kapipy 0.4.3's changesets: the ``-changeset`` type name, the
``viewparams`` window ``from:<from_time>;to:<to_time>``, the default ``to_time``
(now, in UTC, naive ISO format with microseconds), and ``from_time="AUDIT_MANAGER"``,
which takes ``from`` from the item's latest audit record (whole seconds) or,
with no record, sends a plain query. The item metadata is replayed from the
recorded LINZ responses (see ``linz_fixtures.py``); changeset requests get an
empty canned page, because what is pinned is what kapipy sends.

Not pinned, because they are bugs in 0.4.3 or change in 0.5 (B23):

- the ``AUDIT_MANAGER`` baseline is the latest record of any request type,
  including exports and filtered queries (finding 19);
- two records in the same second tie, and either may be returned as the latest.

A deliberate change updates the pinned value in the same PR, with a changelog
line, and the PR description names it.
"""

import re
from datetime import datetime, timezone

import pytest

from kapipy.gis import GISK
from linz_fixtures import replay, wfs_forms

ITEMS = [
    pytest.param("50318", "layer-50318", id="layer"),
    pytest.param("113761", "table-113761", id="table"),
]

NAIVE_ISO_MICROSECONDS = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{6}")
NAIVE_ISO_SECONDS = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d")


def utc_now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def run_queries(item_id, calls, audit_folder=None):
    """
    Runs each ``query(**kwargs)`` in ``calls`` on one item and returns the
    WFS forms sent and the results.
    """
    with replay(item_id) as router:
        gis = GISK(name="linz", api_key="dummy-key")
        if audit_folder is not None:
            gis.audit.enable_auditing(str(audit_folder))
        item = gis.content.get(item_id)
        results = [item.query(**kwargs) for kwargs in calls]
        forms = wfs_forms(router)
    assert len(forms) == len(calls)
    return forms, results


@pytest.mark.parametrize("item_id, type_name", ITEMS)
def test_plain_query_has_no_window(item_id, type_name):
    [form], [result] = run_queries(item_id, [{}])
    assert form["typeNames"] == type_name
    assert "viewparams" not in form
    assert result.is_changeset is False


@pytest.mark.parametrize("item_id, type_name", ITEMS)
def test_explicit_window(item_id, type_name):
    kwargs = {"from_time": "2026-01-01T00:00:00", "to_time": "2026-02-01T12:30:00"}
    [form], [result] = run_queries(item_id, [kwargs])
    assert form["typeNames"] == f"{type_name}-changeset"
    assert form["viewparams"] == "from:2026-01-01T00:00:00;to:2026-02-01T12:30:00"
    assert result.is_changeset is True


def test_window_strings_are_sent_unchanged():
    kwargs = {"from_time": "2026-01-01", "to_time": "2026-01-02T00:00:00Z"}
    [form], _ = run_queries("50318", [kwargs])
    assert form["viewparams"] == "from:2026-01-01;to:2026-01-02T00:00:00Z"


@pytest.mark.parametrize("item_id, type_name", ITEMS)
def test_to_time_defaults_to_now_utc(item_id, type_name):
    before = utc_now()
    [form], _ = run_queries(item_id, [{"from_time": "2026-01-01T00:00:00"}])
    after = utc_now()
    assert form["typeNames"] == f"{type_name}-changeset"
    prefix, to_time = form["viewparams"].split(";to:")
    assert prefix == "from:2026-01-01T00:00:00"
    assert NAIVE_ISO_MICROSECONDS.fullmatch(to_time)
    assert before <= datetime.fromisoformat(to_time) <= after


def test_to_time_without_from_time_raises():
    with replay("50318"):
        item = GISK(name="linz", api_key="dummy-key").content.get("50318")
        with pytest.raises(ValueError, match="from_time must be provided"):
            item.query(to_time="2026-01-01T00:00:00")


def test_item_without_changesets_raises():
    # 50844 has no wfs-changesets service.
    with replay("50844"):
        item = GISK(name="linz", api_key="dummy-key").content.get("50844")
        with pytest.raises(ValueError, match="does not support changesets"):
            item.query(from_time="2026-01-01T00:00:00")


def test_audit_manager_needs_auditing():
    with replay("50318"):
        item = GISK(name="linz", api_key="dummy-key").content.get("50318")
        with pytest.raises(ValueError, match="Audit manager is not enabled"):
            item.query(from_time="AUDIT_MANAGER")


@pytest.mark.parametrize("item_id, type_name", ITEMS)
def test_audit_manager_without_a_record_sends_a_plain_query(item_id, type_name, tmp_path):
    [form], [result] = run_queries(item_id, [{"from_time": "AUDIT_MANAGER"}], audit_folder=tmp_path)
    assert form["typeNames"] == type_name
    assert "viewparams" not in form
    assert result.is_changeset is False


@pytest.mark.parametrize("item_id, type_name", ITEMS)
def test_audit_manager_starts_from_the_last_request(item_id, type_name, tmp_path):
    before = utc_now().replace(microsecond=0)
    calls = [{}, {"from_time": "AUDIT_MANAGER"}]
    [_, form], [_, result] = run_queries(item_id, calls, audit_folder=tmp_path)
    after = utc_now()
    assert form["typeNames"] == f"{type_name}-changeset"
    from_part, to_part = form["viewparams"].split(";")
    from_time = from_part.removeprefix("from:")
    to_time = to_part.removeprefix("to:")
    # from: the first query's request time, in whole seconds.
    assert NAIVE_ISO_SECONDS.fullmatch(from_time)
    assert before <= datetime.fromisoformat(from_time) <= after
    # to: now, as for an explicit from_time.
    assert NAIVE_ISO_MICROSECONDS.fullmatch(to_time)
    assert datetime.fromisoformat(from_time) <= datetime.fromisoformat(to_time) <= after
    assert result.is_changeset is True


def test_audit_manager_with_to_time(tmp_path):
    calls = [{}, {"from_time": "AUDIT_MANAGER", "to_time": "2099-01-01T00:00:00"}]
    [_, form], _ = run_queries("50318", calls, audit_folder=tmp_path)
    assert re.fullmatch(r"from:\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d;to:2099-01-01T00:00:00", form["viewparams"])
