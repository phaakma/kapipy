"""Tests that kapipy never changes the caller's data (findings 16, 21, 22; triage R2)."""

import copy

import pytest

from kapipy import conversion
from kapipy.conversion import (
    bbox_gdf_into_cql_filter,
    bbox_sdf_into_cql_filter,
    gdf_to_single_extent_geojson,
    gdf_to_single_polygon_geojson,
    geojson_to_featureset,
    geom_gdf_into_cql_filter,
    geom_sdf_into_cql_filter,
    project_sdf,
    sdf_to_single_polygon_geojson,
)
from kapipy.data_classes import FieldDef
from kapipy.gis import arcgis_available, has_arcpy, has_geopandas

needs_arcgis = pytest.mark.skipif(not arcgis_available(), reason="arcgis module not installed")
needs_geopandas = pytest.mark.skipif(not has_geopandas, reason="geopandas not installed")

NZTM_BOX = [[1750000, 5420000], [1750000, 5430000], [1760000, 5430000], [1760000, 5420000], [1750000, 5420000]]


# --- finding 21: geojson_to_featureset and the item's FieldDefs ---------------


@needs_arcgis
def test_geojson_to_featureset_leaves_field_defs_unchanged():
    """An unparseable date is sent as a string without changing the item's FieldDef."""
    fields = [FieldDef(name="id", type="integer"), FieldDef(name="when", type="date")]
    before = copy.deepcopy(fields)
    geojson = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "geometry": {"type": "Point", "x": 1.0, "y": 2.0},
                "properties": {"id": 1, "when": "not a date"},
            }
        ],
    }

    fs = geojson_to_featureset(geojson, "esriGeometryPoint", fields)

    assert fields == before
    when = next(f for f in fs.fields if f["name"] == "when")
    assert when["type"] == "esriFieldTypeString"


# --- finding 22: GeoDataFrames without a CRS -------------------------------


def _gdf_without_crs(coords):
    import geopandas as gpd
    from shapely.geometry import Polygon

    return gpd.GeoDataFrame({"id": [1]}, geometry=[Polygon(coords)])


WGS_BOX = [[174, -41], [174, -40], [175, -40], [175, -41], [174, -41]]


@needs_geopandas
@pytest.mark.parametrize(
    "helper",
    [
        gdf_to_single_polygon_geojson,
        gdf_to_single_extent_geojson,
        lambda gdf: bbox_gdf_into_cql_filter(gdf, "shape", 4326),
        lambda gdf: geom_gdf_into_cql_filter(gdf, "shape", 4326),
    ],
    ids=["polygon-geojson", "extent-geojson", "bbox-cql", "geom-cql"],
)
def test_gdf_helpers_leave_caller_crs_unset(helper):
    gdf = _gdf_without_crs(WGS_BOX)
    before = gdf.copy()

    helper(gdf)

    assert gdf.crs is None
    assert gdf.equals(before)


# --- finding 16: project_sdf -----------------------------------------------


def _nztm_sdf():
    import pandas as pd
    from arcgis.geometry import Polygon as EsriPolygon

    geom = EsriPolygon({"rings": [NZTM_BOX], "spatialReference": {"wkid": 2193}})
    sdf = pd.DataFrame({"id": [1], "SHAPE": [geom]})
    sdf.spatial.set_geometry("SHAPE")
    return sdf


def _snapshot(sdf):
    return [dict(g) for g in sdf["SHAPE"]], sdf.spatial.sr.wkid


@needs_arcgis
@pytest.mark.parametrize(
    "use_arcpy",
    [pytest.param(True, marks=pytest.mark.skipif(not has_arcpy, reason="arcpy not available")), False],
    ids=["arcpy", "pyproj"],
)
def test_project_sdf_leaves_caller_frame_unchanged(monkeypatch, use_arcpy):
    monkeypatch.setattr(conversion, "has_arcpy", use_arcpy)
    sdf = _nztm_sdf()
    before = _snapshot(sdf)

    projected = project_sdf(sdf, target_wkid=4326)

    assert projected is not sdf
    assert _snapshot(sdf) == before
    assert projected.spatial.sr.wkid == 4326
    x, y = projected["SHAPE"][0].centroid
    assert 172 < x < 179 and -48 < y < -34


@needs_arcgis
@pytest.mark.parametrize("use_arcpy", [True, False], ids=["arcpy", "pyproj"])
def test_project_sdf_same_crs_short_circuits(monkeypatch, use_arcpy):
    """Both branches return the frame untouched when it is already in the target CRS."""
    monkeypatch.setattr(conversion, "has_arcpy", use_arcpy)
    sdf = _nztm_sdf()
    before = _snapshot(sdf)

    result = project_sdf(sdf, target_wkid=2193)

    assert result is sdf
    assert _snapshot(sdf) == before


@needs_arcgis
@pytest.mark.parametrize(
    "helper",
    [
        sdf_to_single_polygon_geojson,
        lambda sdf: bbox_sdf_into_cql_filter(sdf, "shape", 4326),
        lambda sdf: geom_sdf_into_cql_filter(sdf, "shape", 4326),
    ],
    ids=["polygon-geojson", "bbox-cql", "geom-cql"],
)
def test_sdf_filter_helpers_leave_caller_frame_unchanged(helper):
    sdf = _nztm_sdf()
    before = _snapshot(sdf)

    helper(sdf)

    assert _snapshot(sdf) == before
