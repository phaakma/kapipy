"""The backend contract suite (ADR 0002, ticket 007).

Every built-in backend must pass it.
Assertions are version-neutral: CI runs pandas 2.3 and 3.0.
"""

from datetime import date, datetime, timedelta, timezone

import pandas as pd
import pytest
from pandas.api import types as ptypes
from shapely.geometry import Point

from kapipy.backends import LOGICAL_TYPES, FeatureTable

BACKENDS = ["pandas", "geopandas", "arcgis"]
SPATIAL = {"geopandas", "arcgis"}

pytestmark = pytest.mark.parametrize("backend", BACKENDS, indirect=True)

NZST = timezone(timedelta(hours=12))

COLUMNS = {
    "i": ("integer", [1, None, 2**40]),
    "f": ("float", [1.5, None, 3.0]),
    "s": ("string", ["a", None, "c"]),
    "b": ("boolean", [True, None, False]),
    "d": ("date", [date(2024, 1, 2), None, date(9999, 12, 31)]),
    "t": ("datetime", [datetime(2024, 1, 2, 3, 4, 5, tzinfo=NZST), None, datetime(2024, 6, 1, tzinfo=timezone.utc)]),
    "n": ("datetime", [datetime(2024, 1, 2, 3, 4, 5), None, None]),
}


def feature_table(geometry=True):
    geoms = [Point(1, 2), None, Point(3, 4)] if geometry else None
    return FeatureTable(COLUMNS, geometry=geoms, epsg=2193 if geometry else None)


def geometry_column(frame):
    """The geometry column's name: geopandas or arcgis (SEDF), else None."""
    name = getattr(frame, "_geometry_column_name", None)
    if name is None and "arcgis.features" in __import__("sys").modules:
        try:
            name = frame.spatial.name
        except Exception:
            name = None
    return name


def epsg_of(frame):
    if hasattr(frame, "crs"):
        return frame.crs.to_epsg()
    return frame.spatial.sr["wkid"]


def attribute_columns(frame):
    extra = {geometry_column(frame)}
    if geometry_column(frame) is not None and "OBJECTID" in frame.columns:
        extra.add("OBJECTID")  # arcgis adds one to every SEDF
    return [c for c in frame.columns if c not in extra]


def test_members(backend):
    assert isinstance(backend.name, str)
    assert backend.is_available() is True
    assert set(backend.dtypes) >= LOGICAL_TYPES


def test_columns_rows_and_order(backend):
    out = backend.from_feature_table(feature_table())
    assert len(out) == 3
    assert attribute_columns(out) == list(COLUMNS)


def test_dtypes_follow_the_dtype_table(backend):
    out = backend.from_feature_table(feature_table())
    for name in ["i", "f", "s", "b", "d", "t"]:
        expected = pd.api.types.pandas_dtype(backend.dtypes[COLUMNS[name][0]])
        assert out[name].dtype == expected, name
    # A datetime column with no offsets stays naive.
    assert ptypes.is_datetime64_dtype(out["n"].dtype)
    assert getattr(out["n"].dtype, "tz", None) is None


def test_values_and_nulls(backend):
    out = backend.from_feature_table(feature_table())
    assert out["i"].iloc[2] == 2**40
    assert out["i"].isna().tolist() == [False, True, False]  # never 0
    assert out["b"].isna().tolist() == [False, True, False]  # never False
    assert out["s"].iloc[0] == "a" and pd.isna(out["s"].iloc[1])
    assert out["d"].iloc[0] == pd.Timestamp(2024, 1, 2)
    assert out["d"].iloc[2] == pd.Timestamp(9999, 12, 31)
    assert out["t"].iloc[0] == pd.Timestamp("2024-01-01T15:04:05Z")


def test_no_geometry_gives_a_plain_dataframe(backend):
    out = backend.from_feature_table(feature_table(geometry=False))
    assert type(out) is pd.DataFrame
    assert list(out.columns) == list(COLUMNS)
    assert out["i"].dtype == pd.api.types.pandas_dtype(backend.dtypes["integer"])


def test_empty_feature_table(backend):
    ft = FeatureTable({"i": ("integer", [])}, geometry=[], epsg=2193)
    out = backend.from_feature_table(ft)
    assert len(out) == 0
    assert attribute_columns(out) == ["i"]


def test_geometry_and_crs(backend):
    out = backend.from_feature_table(feature_table())
    if backend.name not in SPATIAL:
        assert "geometry" not in out.columns
        return
    assert epsg_of(out) == 2193
    name = geometry_column(out)
    assert list(out.columns)[-1] == name
    first = out[name].iloc[0]
    first = first if isinstance(first, Point) else Point(first["x"], first["y"])
    assert first.equals(Point(1, 2))
    assert out[name].iloc[1] is None


def test_is_native_is_strict(backend):
    is_native = getattr(backend, "is_native", None)
    if is_native is None:
        pytest.skip("output-only backend")
    assert not is_native(pd.DataFrame({"a": [1]}))
    assert not is_native(Point(0, 0))
    assert is_native(backend.from_feature_table(feature_table()))
