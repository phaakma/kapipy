"""Tests that kapipy never changes the caller's data (findings 16, 21, 22; triage R2)."""

import pytest

from kapipy._geometry import (
    bbox_cql_filter,
    export_extent,
    geometry_cql_filter,
    read_filter,
)

needs_arcgis = pytest.mark.backend("arcgis")
needs_geopandas = pytest.mark.backend("geopandas")

NZTM_BOX = [[1750000, 5420000], [1750000, 5430000], [1760000, 5430000], [1760000, 5420000], [1750000, 5420000]]

# Finding 21 (geojson_to_featureset changing the item's FieldDefs) went with
# the FeatureSet route: the feature table copies its input
# (tests/backends/test_feature_table.py).


def _export_polygon(frame):
    return export_extent(*read_filter(frame, "filter_geometry", ""))


def _export_bbox(frame):
    return export_extent(*read_filter(frame, "bbox_geometry", ""), bbox=True)


def _bbox_cql(frame, srid=4326):
    return bbox_cql_filter(*read_filter(frame, "bbox_geometry", ""), "shape", srid)


def _geom_cql(frame, srid=4326):
    return geometry_cql_filter(*read_filter(frame, "filter_geometry", ""), "shape", srid)


HELPERS = [_export_polygon, _export_bbox, _bbox_cql, _geom_cql]
HELPER_IDS = ["polygon-extent", "bbox-extent", "bbox-cql", "geom-cql"]


# --- finding 22: GeoDataFrames without a CRS -------------------------------


def _gdf_without_crs(coords):
    import geopandas as gpd
    from shapely.geometry import Polygon

    return gpd.GeoDataFrame({"id": [1]}, geometry=[Polygon(coords)])


WGS_BOX = [[174, -41], [174, -40], [175, -40], [175, -41], [174, -41]]


@needs_geopandas
@pytest.mark.parametrize("helper", HELPERS, ids=HELPER_IDS)
def test_gdf_helpers_leave_caller_crs_unset(helper):
    gdf = _gdf_without_crs(WGS_BOX)
    before = gdf.copy()

    helper(gdf)

    assert gdf.crs is None
    assert gdf.equals(before)


# --- finding 16: SEDF filters are read, never reprojected in place ---------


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
@pytest.mark.parametrize("helper", HELPERS, ids=HELPER_IDS)
def test_sdf_filter_helpers_leave_caller_frame_unchanged(helper):
    """Reprojecting a 2193 SEDF to 4326 works on shapely copies, not the frame."""
    sdf = _nztm_sdf()
    before = _snapshot(sdf)

    helper(sdf)

    assert _snapshot(sdf) == before


@needs_arcgis
def test_sdf_extent_is_reprojected_with_pyproj():
    sdf = _nztm_sdf()

    extent = _export_polygon(sdf)

    xs = [x for x, _ in extent["coordinates"][0]]
    ys = [y for _, y in extent["coordinates"][0]]
    assert all(172 < x < 179 for x in xs) and all(-48 < y < -34 for y in ys)
