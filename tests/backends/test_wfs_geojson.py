"""Unit tests for the WFS GeoJSON → FeatureTable parser (B24, ADR 0002).

The recorded LINZ fixtures cover integer, bigint and string fields, nulls,
Point geometry in EPSG:2193 and EPSG:4326, and a table. None of them has a
float, boolean, date or datetime field, so those are tested with synthetic
features.
"""

import json
import logging
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest
from shapely.geometry import Point, Polygon

from kapipy._wfs_geojson import feature_table_from_wfs_geojson, logical_type_for
from kapipy.backends import Column, FeatureTable
from kapipy.data_classes import FieldDef

FIXTURE_DIR = Path(__file__).resolve().parent.parent / "fixtures" / "linz"


def recorded(item_id):
    """The item's field definitions and its recorded WFS GetFeature response."""
    exchanges = json.loads((FIXTURE_DIR / f"{item_id}.json").read_text(encoding="utf-8"))["exchanges"]
    item = next(x["json"] for x in exchanges if isinstance(x["json"], dict) and "data" in x["json"])
    fields = item["data"]["fields"]
    wfs = next(x["json"] for x in exchanges if x["method"] == "POST")
    return [FieldDef(**f) for f in fields], wfs


def feature_collection(*properties, geometry=None, crs="urn:ogc:def:crs:EPSG::2193"):
    return {
        "type": "FeatureCollection",
        "crs": {"type": "name", "properties": {"name": crs}},
        "features": [
            {"type": "Feature", "geometry": geometry, "properties": p} for p in properties
        ],
    }


# --- recorded fixtures ------------------------------------------------------------


def test_rail_stations_2193():
    fields, wfs = recorded("50318")
    ft = feature_table_from_wfs_geojson(wfs, fields)
    assert isinstance(ft, FeatureTable)
    assert len(ft) == 5
    assert ft.epsg == 2193
    assert {n: c.logical_type for n, c in ft.columns.items()} == {
        "t50_fid": "integer",  # bigint
        "name_ascii": "string",
        "macronated": "string",
        "name": "string",
    }
    assert ft.columns["t50_fid"].values == tuple(
        f["properties"]["t50_fid"] for f in wfs["features"]
    )
    assert ft.columns["name"].values[1] == "Gore Station"
    assert ft.geometry[0].equals(Point(1280790.6916213585, 4875815.524659342))


def test_basepoints_4326_coordinates_pass_through_unswapped():
    fields, wfs = recorded("50844")
    ft = feature_table_from_wfs_geojson(wfs, fields)
    assert ft.epsg == 4326
    assert ft.geometry[0].equals(Point(172.166958611, -34.129744444))
    assert list(ft.columns)[:2] == ["basepoint", "marzoneid"]
    assert all(c.logical_type == "string" for c in ft.columns.values())
    assert ft.columns["eezid"].values[0] is None


def test_table_has_no_geometry():
    fields, wfs = recorded("113761")
    ft = feature_table_from_wfs_geojson(wfs, fields)
    assert ft.geometry is None
    assert ft.epsg is None
    assert list(ft.columns) == ["id", "suburb_locality_id", "adjacent_id"]
    assert ft.columns["adjacent_id"].values[:2] == (2148, 2317)
    assert len(ft) == 5


def test_does_not_change_the_response_or_fields():
    fields, wfs = recorded("50318")
    before = json.dumps(wfs, sort_keys=True), list(fields)
    feature_table_from_wfs_geojson(wfs, fields)
    assert (json.dumps(wfs, sort_keys=True), list(fields)) == before


# --- shape of the result --------------------------------------------------------


def test_accepts_dict_fields_and_a_feature_list():
    fc = feature_collection({"a": 1})
    ft = feature_table_from_wfs_geojson(fc["features"], [{"name": "a", "type": "integer"}])
    assert ft.columns["a"].values == (1,)


def test_rejects_other_input():
    with pytest.raises(ValueError, match="FeatureCollection"):
        feature_table_from_wfs_geojson({"type": "Feature"}, [])


def test_empty_vector_result_keeps_a_geometry_column():
    fields = [FieldDef("GEOMETRY", "geometry"), FieldDef("id", "integer")]
    ft = feature_table_from_wfs_geojson(feature_collection(), fields)
    assert ft.geometry is not None and len(ft.geometry) == 0
    assert ft.epsg == 2193
    assert ft.columns["id"].values == ()


def test_all_null_geometries_keep_a_geometry_column():
    fields = [FieldDef("GEOMETRY", "geometry"), FieldDef("id", "integer")]
    ft = feature_table_from_wfs_geojson(feature_collection({"id": 1}), fields)
    assert list(ft.geometry) == [None]


def test_explicit_epsg_wins_over_crs_member():
    fields = [FieldDef("GEOMETRY", "geometry")]
    fc = feature_collection({}, geometry={"type": "Point", "coordinates": [1, 2]})
    assert feature_table_from_wfs_geojson(fc, fields, epsg=4326).epsg == 4326


@pytest.mark.parametrize("name", ["EPSG:4167", "urn:ogc:def:crs:EPSG::4167", "urn:x-ogc:def:crs:EPSG:4167"])
def test_epsg_from_crs_member(name):
    fields = [FieldDef("GEOMETRY", "geometry")]
    fc = feature_collection({}, geometry={"type": "Point", "coordinates": [1, 2]}, crs=name)
    assert feature_table_from_wfs_geojson(fc, fields).epsg == 4167


def test_geometry_without_any_crs_raises():
    fc = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "geometry": {"type": "Point", "coordinates": [1, 2]}, "properties": {}}
    ]}
    with pytest.raises(ValueError, match="EPSG"):
        feature_table_from_wfs_geojson(fc, [FieldDef("GEOMETRY", "geometry")])


def test_polygon_geometry():
    ring = [[0, 0], [0, 1], [1, 1], [0, 0]]
    fc = feature_collection({}, geometry={"type": "Polygon", "coordinates": [ring]})
    ft = feature_table_from_wfs_geojson(fc, [FieldDef("GEOMETRY", "geometry")])
    assert ft.geometry[0].equals(Polygon(ring))


def test_properties_not_in_fields_are_kept_as_string():
    # A changeset row carries __change__, which apply_changes splits on.
    fc = feature_collection({"id": 1, "__change__": "INSERT"}, {"id": 2, "__change__": "DELETE", "x": 5})
    ft = feature_table_from_wfs_geojson(fc, [FieldDef("id", "integer")])
    assert list(ft.columns) == ["id", "__change__", "x"]
    assert ft.columns["__change__"] == Column("string", ("INSERT", "DELETE"))
    assert ft.columns["x"].values == (None, "5")


def test_listed_field_missing_from_features_is_null():
    ft = feature_table_from_wfs_geojson(feature_collection({}), [FieldDef("a", "float")])
    assert ft.columns["a"].values == (None,)
    assert ft.columns["a"].logical_type == "float"


# --- field typing ---------------------------------------------------------------


@pytest.mark.parametrize(
    "portal, logical",
    [
        ("integer", "integer"),
        ("bigint", "integer"),
        ("numeric", "float"),
        ("float", "float"),
        ("string", "string"),
        ("boolean", "boolean"),
        ("date", "date"),
        ("datetime", "datetime"),
        ("Integer", "integer"),
    ],
)
def test_portal_type_mapping(portal, logical, caplog):
    with caplog.at_level(logging.WARNING):
        assert logical_type_for(portal, "f") == logical
    assert caplog.records == []


def test_unknown_portal_type_is_string_with_a_warning(caplog):
    fc = feature_collection({"g": "{abc}"}, {"g": None})
    with caplog.at_level(logging.WARNING, logger="kapipy"):
        ft = feature_table_from_wfs_geojson(fc, [FieldDef("g", "guid")])
    assert ft.columns["g"].logical_type == "string"
    assert ft.columns["g"].values == ("{abc}", None)
    assert len(caplog.records) == 1
    assert "'guid'" in caplog.records[0].getMessage()


def test_values_are_typed():
    fields = [
        FieldDef("i", "integer"),
        FieldDef("n", "numeric"),
        FieldDef("s", "string"),
        FieldDef("b", "boolean"),
        FieldDef("d", "date"),
        FieldDef("dt", "datetime"),
    ]
    fc = feature_collection(
        {"i": 2**60, "n": 3, "s": "x", "b": True, "d": "2026-03-01Z", "dt": "2026-03-01T10:00:00Z"},
        {"i": None, "n": 1.5, "s": None, "b": False, "d": "2026-03-02", "dt": "2026-03-01T10:00:00+13:00"},
        {"i": -1, "n": None, "s": "", "b": None, "d": None, "dt": None},
    )
    cols = feature_table_from_wfs_geojson(fc, fields).columns
    assert cols["i"].values == (2**60, None, -1)
    assert cols["n"].values == (3.0, 1.5, None)
    assert type(cols["n"].values[0]) is float
    assert cols["s"].values == ("x", None, "")
    assert cols["b"].values == (True, False, None)
    assert cols["d"].values == (date(2026, 3, 1), date(2026, 3, 2), None)
    assert cols["dt"].values == (
        datetime(2026, 3, 1, 10, tzinfo=timezone.utc),
        datetime(2026, 2, 28, 21, tzinfo=timezone.utc),
        None,
    )


def test_date_from_a_full_timestamp_keeps_the_written_date():
    fc = feature_collection({"d": "2026-03-01T23:30:00+13:00"})
    ft = feature_table_from_wfs_geojson(fc, [FieldDef("d", "date")])
    assert ft.columns["d"].values == (date(2026, 3, 1),)


def test_naive_datetimes_stay_naive():
    fc = feature_collection({"dt": "2026-03-01T10:00:00"})
    ft = feature_table_from_wfs_geojson(fc, [FieldDef("dt", "datetime")])
    assert ft.columns["dt"].values == (datetime(2026, 3, 1, 10),)


def test_mixed_datetime_column_is_utc(caplog):
    fc = feature_collection({"dt": "2026-03-01T10:00:00"}, {"dt": "2026-03-01T10:00:00+13:00"})
    with caplog.at_level(logging.WARNING, logger="kapipy"):
        ft = feature_table_from_wfs_geojson(fc, [FieldDef("dt", "datetime")])
    assert ft.columns["dt"].values == (
        datetime(2026, 3, 1, 10, tzinfo=timezone.utc),
        datetime(2026, 2, 28, 21, tzinfo=timezone.utc),
    )
    assert len(caplog.records) == 1


def test_numbers_in_a_string_field_are_stringified(caplog):
    fc = feature_collection({"s": 12}, {"s": 1.5}, {"s": "x"})
    with caplog.at_level(logging.WARNING):
        ft = feature_table_from_wfs_geojson(fc, [FieldDef("s", "string")])
    assert ft.columns["s"].values == ("12", "1.5", "x")
    assert caplog.records == []


@pytest.mark.parametrize(
    "portal, values, expected",
    [
        ("integer", [1, "n/a"], ("1", "n/a")),
        ("integer", [1, 2.5], ("1", "2.5")),
        ("integer", [1, True], ("1", "True")),
        ("bigint", [1, 2**64], ("1", str(2**64))),
        ("numeric", [1.5, "1,5"], ("1.5", "1,5")),
        ("boolean", [True, "yes"], ("True", "yes")),
        ("boolean", [True, 1], ("True", "1")),
        ("date", ["2026-01-01", "unknown"], ("2026-01-01", "unknown")),
        ("date", ["2026-01-01", 1767225600000], ("2026-01-01", "1767225600000")),
        ("date", ["2026-01-01", "2026-13-01"], ("2026-01-01", "2026-13-01")),
        ("datetime", ["2026-01-01T00:00:00Z", "yesterday"], ("2026-01-01T00:00:00Z", "yesterday")),
    ],
)
def test_unparseable_value_makes_the_field_string(portal, values, expected, caplog):
    fc = feature_collection(*({"f": v} for v in values + [None]))
    with caplog.at_level(logging.WARNING, logger="kapipy"):
        ft = feature_table_from_wfs_geojson(fc, [FieldDef("f", portal)])
    column = ft.columns["f"]
    assert column.logical_type == "string"
    assert column.values == expected + (None,)
    assert len(caplog.records) == 1
    assert "'f'" in caplog.records[0].getMessage()


def test_unparseable_field_does_not_affect_other_fields():
    fc = feature_collection({"a": "x", "b": 1})
    ft = feature_table_from_wfs_geojson(fc, [FieldDef("a", "integer"), FieldDef("b", "integer")])
    assert ft.columns["a"].logical_type == "string"
    assert ft.columns["b"].logical_type == "integer"


def test_offset_without_colon_parses():
    # isoparse accepts +1300; the parser does not have to be stricter than that.
    fc = feature_collection({"dt": "2026-03-01T10:00:00+1300"})
    ft = feature_table_from_wfs_geojson(fc, [FieldDef("dt", "datetime")])
    assert ft.columns["dt"].values[0] == datetime(2026, 3, 1, 10, tzinfo=timezone(timedelta(hours=13))).astimezone(timezone.utc)
