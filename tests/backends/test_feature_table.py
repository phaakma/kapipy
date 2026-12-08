"""Unit tests for the FeatureTable constructor (B24, ADR 0002)."""

import logging
from datetime import date, datetime, timedelta, timezone

import numpy as np
import pytest
from shapely.geometry import Point

from kapipy.backends import LOGICAL_TYPES, Column, FeatureTable

NZST = timezone(timedelta(hours=12))


def test_logical_types():
    assert LOGICAL_TYPES == {"integer", "float", "string", "boolean", "date", "datetime"}


def test_columns_geometry_and_epsg():
    ft = FeatureTable(
        {"id": ("integer", [1, 2]), "name": Column("string", ("a", None))},
        geometry=[Point(1, 2), None],
        epsg=2193,
    )
    assert len(ft) == 2
    assert list(ft.columns) == ["id", "name"]
    assert ft.columns["id"] == Column("integer", (1, 2))
    assert ft.columns["name"].values == ("a", None)
    assert ft.geometry.dtype == object
    assert ft.geometry[0].equals(Point(1, 2))
    assert ft.geometry[1] is None
    assert ft.epsg == 2193


def test_table_without_geometry():
    ft = FeatureTable({"id": ("integer", [1, 2, 3])})
    assert ft.geometry is None
    assert ft.epsg is None
    assert len(ft) == 3


def test_empty():
    ft = FeatureTable({"id": ("integer", [])}, geometry=[], epsg=4326)
    assert len(ft) == 0
    assert ft.geometry is not None and len(ft.geometry) == 0
    assert len(FeatureTable({})) == 0


def test_geometry_only():
    ft = FeatureTable({}, geometry=[Point(0, 0)], epsg=4326)
    assert len(ft) == 1


def test_is_read_only():
    ft = FeatureTable({"id": ("integer", [1])}, geometry=[Point(0, 0)], epsg=4326)
    with pytest.raises(ValueError):
        ft.geometry[0] = None
    ft.columns["id"] = Column("integer", (9,))
    assert ft.columns["id"].values == (1,)


def test_does_not_change_the_input():
    values = [datetime(2026, 1, 1, tzinfo=NZST), datetime(2026, 1, 1)]
    geoms = [Point(0, 0), None]
    FeatureTable({"when": ("datetime", values)}, geometry=geoms, epsg=4326)
    assert values == [datetime(2026, 1, 1, tzinfo=NZST), datetime(2026, 1, 1)]
    assert values[0].tzinfo is NZST
    assert geoms == [Point(0, 0), None]


def test_repr():
    ft = FeatureTable({"id": ("integer", [1])}, geometry=[Point(0, 0)], epsg=2193)
    assert repr(ft) == "FeatureTable(rows=1, geometry=EPSG:2193, columns={id: integer})"


# --- validation -----------------------------------------------------------------


def test_unknown_logical_type_raises():
    with pytest.raises(ValueError, match="unknown logical type 'bigint'"):
        FeatureTable({"id": ("bigint", [1])})


def test_different_lengths_raise():
    with pytest.raises(ValueError, match="different lengths"):
        FeatureTable({"a": ("integer", [1, 2]), "b": ("integer", [1])})


def test_geometry_length_must_match():
    with pytest.raises(ValueError, match="different lengths"):
        FeatureTable({"a": ("integer", [1, 2])}, geometry=[Point(0, 0)], epsg=4326)


def test_geometry_needs_epsg():
    with pytest.raises(ValueError, match="EPSG"):
        FeatureTable({}, geometry=[Point(0, 0)])


@pytest.mark.parametrize("epsg", ["2193", 2193.0, True])
def test_epsg_must_be_int(epsg):
    with pytest.raises(TypeError, match="epsg"):
        FeatureTable({}, geometry=[Point(0, 0)], epsg=epsg)


def test_geometry_must_be_shapely():
    with pytest.raises(TypeError, match="row 1"):
        FeatureTable({}, geometry=[Point(0, 0), {"type": "Point", "coordinates": [0, 0]}], epsg=4326)


def test_column_names_must_be_strings():
    with pytest.raises(TypeError, match="names"):
        FeatureTable({1: ("integer", [1])})


@pytest.mark.parametrize(
    "logical, value",
    [
        ("integer", True),  # bool is an int subclass
        ("integer", 1.0),
        ("integer", "1"),
        ("float", "1.5"),
        ("float", False),
        ("string", 1),
        ("boolean", 1),
        ("boolean", "true"),
        ("date", datetime(2026, 1, 1)),  # datetime is a date subclass
        ("date", "2026-01-01"),
        ("datetime", date(2026, 1, 1)),
        ("datetime", "2026-01-01T00:00:00Z"),
    ],
)
def test_value_must_match_logical_type(logical, value):
    with pytest.raises(TypeError, match=r"row 1"):
        FeatureTable({"c": (logical, [None, value])})


@pytest.mark.parametrize("value", [2**63, -(2**63) - 1])
def test_integer_out_of_64_bit_range_raises(value):
    with pytest.raises(ValueError, match="64-bit"):
        FeatureTable({"c": ("integer", [value])})


def test_integer_64_bit_extremes_are_exact():
    values = [2**63 - 1, -(2**63), 2**53 + 1]
    assert FeatureTable({"c": ("integer", values)}).columns["c"].values == tuple(values)


def test_numpy_scalars_are_normalised():
    ft = FeatureTable(
        {
            "i": ("integer", [np.int64(3)]),
            "f": ("float", [np.float32(0.5)]),
            "b": ("boolean", [np.bool_(True)]),
        }
    )
    assert type(ft.columns["i"].values[0]) is int
    assert type(ft.columns["f"].values[0]) is float
    assert type(ft.columns["b"].values[0]) is bool


def test_int_in_float_column_becomes_float():
    values = FeatureTable({"f": ("float", [1, 2.5, None])}).columns["f"].values
    assert values == (1.0, 2.5, None)
    assert type(values[0]) is float


def test_nan_is_a_float():
    values = FeatureTable({"f": ("float", [float("nan")])}).columns["f"].values
    assert values[0] != values[0]


def test_nulls_are_allowed_in_every_type():
    ft = FeatureTable({t: (t, [None]) for t in LOGICAL_TYPES})
    assert all(c.values == (None,) for c in ft.columns.values())


# --- datetimes, per column ------------------------------------------------------


def test_naive_datetime_column_stays_naive(caplog):
    values = [datetime(2026, 1, 1, 12), None]
    with caplog.at_level(logging.WARNING):
        ft = FeatureTable({"when": ("datetime", values)})
    assert ft.columns["when"].values == (datetime(2026, 1, 1, 12), None)
    assert caplog.records == []


def test_aware_datetimes_become_utc(caplog):
    values = [datetime(2026, 1, 1, 12, tzinfo=NZST), datetime(2026, 6, 1, tzinfo=timezone.utc)]
    with caplog.at_level(logging.WARNING):
        out = FeatureTable({"when": ("datetime", values)}).columns["when"].values
    assert out == (
        datetime(2026, 1, 1, 0, tzinfo=timezone.utc),
        datetime(2026, 6, 1, tzinfo=timezone.utc),
    )
    assert all(v.tzinfo is timezone.utc for v in out)
    assert caplog.records == []


def test_mixed_column_takes_naive_values_as_utc_with_one_warning(caplog):
    values = [
        datetime(2026, 1, 1, 12, tzinfo=NZST),
        datetime(2026, 1, 1, 12),
        datetime(2026, 1, 2, 12),
        None,
    ]
    with caplog.at_level(logging.WARNING, logger="kapipy"):
        out = FeatureTable({"when": ("datetime", values)}).columns["when"].values
    assert out == (
        datetime(2026, 1, 1, 0, tzinfo=timezone.utc),
        datetime(2026, 1, 1, 12, tzinfo=timezone.utc),
        datetime(2026, 1, 2, 12, tzinfo=timezone.utc),
        None,
    )
    assert all(v is None or v.tzinfo is timezone.utc for v in out)
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1
    assert "'when'" in warnings[0].getMessage()
    assert "2 value(s)" in warnings[0].getMessage()


def test_datetime_rule_is_per_column():
    ft = FeatureTable(
        {
            "aware": ("datetime", [datetime(2026, 1, 1, tzinfo=NZST)]),
            "naive": ("datetime", [datetime(2026, 1, 1)]),
        }
    )
    assert ft.columns["aware"].values[0].tzinfo is timezone.utc
    assert ft.columns["naive"].values[0].tzinfo is None
