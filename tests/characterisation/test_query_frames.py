"""Characterisation tests: what ``query()`` returns as ``.df``, ``.gdf`` and ``.sdf``.

These pin kapipy 0.4.3's public behaviour against recorded LINZ responses
(see ``linz_fixtures.py``): columns and their order, logical dtypes, CRS and
row count. They use only the public API, so they hold through the 0.5
refactor. A deliberate change updates the pinned value in the same PR, with a
changelog line, and the PR description names it.

Dtypes are compared as logical types, so that pandas 2 (object strings,
``datetime64[ns]``) and pandas 3 (``str``, ``datetime64[us]``) pin the same.

Changed in 0.5 (B25): ``.df`` and ``.gdf`` columns are typed from the item's
fields, so the basepoints' empty string columns are ``string``, not untyped
``null`` columns; and ``.gdf`` on a table returns a plain pandas
``DataFrame`` (finding 50; in 0.4.3 it raised ``CRSError``).

Changed in 0.5 (B26): ``.sdf`` comes from the arcgis backend. Its attribute
columns have the same dtypes as ``.df`` (in 0.4.3 they were all strings,
finding 47), it keeps arcgis's ``OBJECTID`` column, and ``.sdf`` on a table returns
a plain pandas ``DataFrame`` (finding 51; in 0.4.3 it raised
``AttributeError``).
"""

import pandas as pd
import pytest
from pandas.api import types as ptypes

from kapipy.gis import GISK
from linz_fixtures import needs_arcgis, needs_geopandas, replay


def logical_dtype(series: pd.Series) -> str:
    """The logical type of a column, independent of the pandas version."""
    dtype = series.dtype
    if str(dtype) == "geometry":  # geopandas and arcgis both name theirs so
        return "geometry"
    if ptypes.is_bool_dtype(dtype):
        return "boolean"
    if ptypes.is_integer_dtype(dtype):
        return "integer"
    if ptypes.is_float_dtype(dtype):
        return "float"
    if ptypes.is_datetime64_any_dtype(dtype):
        return "datetime"
    if ptypes.is_string_dtype(dtype) and not ptypes.is_object_dtype(dtype):
        return "string"
    values = series.dropna()
    if values.empty:
        return "null"  # an object column with no values
    if all(isinstance(v, str) for v in values):
        return "string"
    return "object"


def logical_dtypes(frame: pd.DataFrame) -> dict:
    return {column: logical_dtype(frame[column]) for column in frame.columns}


def query(item_id, **kwargs):
    """``gis.content.get(item_id).query(**kwargs)`` against the recorded responses."""
    with replay(item_id):
        item = GISK(name="linz", api_key="dummy-key").content.get(item_id)
        return item.query(**kwargs)


RAIL_STATIONS_DF = {
    "t50_fid": "integer",
    "name_ascii": "string",
    "macronated": "string",
    "name": "string",
}

BASEPOINT_ATTRIBUTES = [
    "basepoint",
    "marzoneid",
    "eezid",
    "checkdate",
    "mainchart",
    "mainchtrev",
    "lscchart",
    "lscchtrev",
    "scale",
    "feattype",
    "locality",
    "notes",
]
# Every field is a string field. Every column after the first two has no
# value in the recorded features; typing makes them string columns of nulls.
BASEPOINTS_DF = {column: "string" for column in BASEPOINT_ATTRIBUTES}

TABLE_DF = {"id": "integer", "suburb_locality_id": "integer", "adjacent_id": "integer"}

# The first recorded feature of each layer, as the WFS returned it.
RAIL_STATION_0 = (1280790.6916213585, 4875815.524659342)
# GeoJSON from the WFS is lon/lat, even for the north-first EPSG:4326, and
# kapipy passes it through unswapped.
BASEPOINT_0 = (172.166958611, -34.129744444)


# --- the response -------------------------------------------------------------


@pytest.mark.parametrize("item_id", ["50318", "113761", "50844"])
def test_total_features(item_id):
    response = query(item_id)
    assert response.total_features == 5
    assert len(response.json["features"]) == 5


@pytest.mark.parametrize("item_id, out_sr", [("50318", 2193), ("50844", 4326)])
def test_out_sr_defaults_to_native_crs(item_id, out_sr):
    assert query(item_id).out_sr == out_sr


# --- .df ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "item_id, expected",
    [("50318", RAIL_STATIONS_DF), ("113761", TABLE_DF), ("50844", BASEPOINTS_DF)],
)
def test_df(item_id, expected):
    df = query(item_id).df
    assert type(df) is pd.DataFrame
    assert logical_dtypes(df) == expected  # dict equality ignores order...
    assert list(df.columns) == list(expected)  # ...so check it too
    assert len(df) == 5


# --- .gdf ---------------------------------------------------------------------


@needs_geopandas
@pytest.mark.parametrize(
    "item_id, attributes, epsg, first_point",
    [
        ("50318", RAIL_STATIONS_DF, 2193, RAIL_STATION_0),
        ("50844", BASEPOINTS_DF, 4326, BASEPOINT_0),
    ],
)
def test_gdf(item_id, attributes, epsg, first_point):
    gdf = query(item_id).gdf
    expected = attributes | {"geometry": "geometry"}
    assert logical_dtypes(gdf) == expected
    assert list(gdf.columns) == list(expected)
    assert gdf.geometry.name == "geometry"
    assert gdf.crs.to_epsg() == epsg
    assert len(gdf) == 5
    assert set(gdf.geom_type) == {"Point"}
    first = gdf.geometry.iloc[0]
    assert (first.x, first.y) == first_point


@needs_geopandas
def test_gdf_on_a_table_is_a_dataframe():
    gdf = query("113761").gdf
    assert type(gdf) is pd.DataFrame
    assert logical_dtypes(gdf) == TABLE_DF
    assert list(gdf.columns) == list(TABLE_DF)
    assert len(gdf) == 5


# --- .sdf ---------------------------------------------------------------------

# The same columns and dtypes as .df, then OBJECTID (as arcgis's own readers
# add it) and the SHAPE geometry column.
RAIL_STATIONS_SDF = RAIL_STATIONS_DF | {"OBJECTID": "integer", "SHAPE": "geometry"}
BASEPOINTS_SDF = BASEPOINTS_DF | {"OBJECTID": "integer", "SHAPE": "geometry"}


@needs_arcgis
@pytest.mark.parametrize(
    "item_id, expected, wkid, first_point",
    [
        ("50318", RAIL_STATIONS_SDF, 2193, RAIL_STATION_0),
        ("50844", BASEPOINTS_SDF, 4326, BASEPOINT_0),
    ],
)
def test_sdf(item_id, expected, wkid, first_point):
    sdf = query(item_id).sdf
    assert logical_dtypes(sdf) == expected
    assert list(sdf.columns) == list(expected)
    assert sdf.spatial.name == "SHAPE"
    assert sdf.spatial.sr["wkid"] == wkid
    assert len(sdf) == 5
    assert sdf["OBJECTID"].tolist() == [1, 2, 3, 4, 5]
    first = sdf["SHAPE"].iloc[0]
    assert (first["x"], first["y"]) == first_point
    assert first["spatialReference"]["wkid"] == wkid


@needs_arcgis
def test_sdf_table_is_a_dataframe():
    """Finding 51: ``.sdf`` on a table gives a plain DataFrame, typed like ``.df``."""
    sdf = query("113761").sdf
    assert type(sdf) is pd.DataFrame
    assert logical_dtypes(sdf) == TABLE_DF
    assert list(sdf.columns) == list(TABLE_DF)
    assert len(sdf) == 5
