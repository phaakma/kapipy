"""apply_changes date values (ticket 010): pure logic, runs in every CI job."""

from datetime import date, datetime, timedelta, timezone

import pytest

from kapipy.helpers import _date_value

NAIVE = datetime(2024, 5, 6, 7, 8, 9)


@pytest.mark.parametrize(
    "value",
    [
        "2024-05-06T07:08:09Z",  # what a 0.4 changeset carried
        "2024-05-06T07:08:09+00:00",
        "2024-05-06T19:08:09+12:00",
        NAIVE,
        NAIVE.replace(tzinfo=timezone.utc),
        datetime(2024, 5, 6, 19, 8, 9, tzinfo=timezone(timedelta(hours=12))),
    ],
)
def test_strings_and_datetimes_give_naive_utc(value):
    assert _date_value(value) == NAIVE


def test_pandas_timestamp():
    pd = pytest.importorskip("pandas")
    assert _date_value(pd.Timestamp("2024-05-06T07:08:09Z")) == NAIVE
    assert type(_date_value(pd.Timestamp(NAIVE))) is datetime


def test_date_is_midnight():
    assert _date_value(date(2024, 5, 6)) == datetime(2024, 5, 6)


def test_none_stays_none():
    assert _date_value(None) is None


def test_other_types_raise():
    with pytest.raises(TypeError):
        _date_value(20240506)
    with pytest.raises(ValueError):
        _date_value("not a date")
