"""Tests for CRS-driven axis order in CQL filters (findings 7, 11, 12).

CQL literals must be in the layer's native CRS, in that CRS's EPSG axis order:
north-first CRSs (EPSG:4326, EPSG:2193) swap x/y; east-first CRSs
(EPSG:3857, UTM) do not.
"""

import re

import pandas as pd
import pytest
from shapely.geometry import box

from kapipy._geometry import (
    bbox_cql_filter,
    crs_is_north_first,
    geometry_cql_filter,
    read_filter,
)


# The query path: recognise the frame, then build the CQL.
def bbox_gdf_into_cql_filter(frame, geometry_field, srid):
    return bbox_cql_filter(*read_filter(frame, "bbox_geometry", ""), geometry_field, srid)


def geom_gdf_into_cql_filter(frame, geometry_field, srid):
    return geometry_cql_filter(*read_filter(frame, "filter_geometry", ""), geometry_field, srid)


bbox_sdf_into_cql_filter = bbox_gdf_into_cql_filter
geom_sdf_into_cql_filter = geom_gdf_into_cql_filter



# A whole-metre NZTM box: shapely writes these as integers, without a '.'.
NZTM_BOX = box(1750000, 5900000, 1751000, 5901000)


def _numbers(text):
    return [float(v) for v in re.findall(r"-?\d+(?:\.\d+)?", text)]


@pytest.mark.parametrize(
    "srid, north_first",
    [(4326, True), (2193, True), (4167, True), (3857, False), (32760, False)],
)
def test_crs_is_north_first(srid, north_first):
    assert crs_is_north_first(srid) is north_first


# --- geopandas --------------------------------------------------------------

needs_geopandas = pytest.mark.backend("geopandas")


def _gdf(geom, epsg):
    import geopandas as gpd

    return gpd.GeoDataFrame(geometry=[geom], crs=f"EPSG:{epsg}")


@needs_geopandas
def test_bbox_2193_swaps():
    cql = bbox_gdf_into_cql_filter(_gdf(NZTM_BOX, 2193), "geom", 2193)
    assert cql == "bbox(geom,5900000.0,1750000.0,5901000.0,1751000.0)"


@needs_geopandas
@pytest.mark.parametrize("srid", [3857, 32760])
def test_bbox_east_first_does_not_swap(srid):
    cql = bbox_gdf_into_cql_filter(_gdf(box(100, 200, 300, 400), srid), "geom", srid)
    assert cql == "bbox(geom,100.0,200.0,300.0,400.0)"


@needs_geopandas
def test_bbox_4326_swaps():
    cql = bbox_gdf_into_cql_filter(_gdf(box(174, -41, 175, -40), 4326), "geom", 4326)
    assert cql == "bbox(geom,-41.0,174.0,-40.0,175.0)"


@needs_geopandas
def test_geom_2193_integer_coordinates_swap():
    """Finding 11: the old regex skipped integer coordinates."""
    cql = geom_gdf_into_cql_filter(_gdf(NZTM_BOX, 2193), "geom", 2193)
    assert "5900000 1750000" in cql
    assert "1750000 5900000" not in cql
    nums = _numbers(cql.split(",", 1)[1])
    # Every pair is northing first.
    assert all(n > 5_000_000 for n in nums[0::2])
    assert all(n < 2_000_000 for n in nums[1::2])


@needs_geopandas
def test_geom_mixed_integer_and_decimal_coordinates_swap():
    geom = box(1750000.5, 5900000, 1751000, 5901000.25)
    cql = geom_gdf_into_cql_filter(_gdf(geom, 2193), "geom", 2193)
    nums = _numbers(cql.split(",", 1)[1])
    assert all(n > 5_000_000 for n in nums[0::2])


@needs_geopandas
@pytest.mark.parametrize("srid", [3857, 32760])
def test_geom_east_first_does_not_swap(srid):
    cql = geom_gdf_into_cql_filter(_gdf(box(100, 200, 300, 400), srid), "geom", srid)
    assert cql.startswith("INTERSECTS(geom,POLYGON ((300 200,")


@needs_geopandas
def test_geom_4326_swaps():
    cql = geom_gdf_into_cql_filter(_gdf(box(174, -41, 175, -40), 4326), "geom", 4326)
    nums = _numbers(cql.split(",", 1)[1])
    assert all(n < 0 for n in nums[0::2])  # latitude first


@needs_geopandas
def test_gdf_projects_to_native_crs():
    cql = bbox_gdf_into_cql_filter(_gdf(box(174, -41, 175, -40), 4326), "geom", 2193)
    min_n, min_e, max_n, max_e = _numbers(cql.split(",", 1)[1])
    assert 5_400_000 < min_n < max_n < 5_600_000
    assert 1_600_000 < min_e < max_e < 1_800_000


@needs_geopandas
def test_cql_is_deterministic():
    gdf = _gdf(box(174.1, -41.2, 174.9, -40.3), 4326)
    first = geom_gdf_into_cql_filter(gdf, "geom", 2193)
    second = geom_gdf_into_cql_filter(gdf, "geom", 2193)
    assert first == second
    assert bbox_gdf_into_cql_filter(gdf, "geom", 2193) == bbox_gdf_into_cql_filter(gdf, "geom", 2193)


# --- arcgis SEDF ------------------------------------------------------------

needs_arcgis = pytest.mark.backend("arcgis")


def _sdf(rings, wkid):
    from arcgis.geometry import Polygon

    poly = Polygon({"rings": rings, "spatialReference": {"wkid": wkid}})
    sdf = pd.DataFrame({"id": [1], "SHAPE": [poly]})
    sdf.spatial.set_geometry("SHAPE")
    return sdf


WGS84_RINGS = [[[174, -41], [174, -40], [175, -40], [175, -41], [174, -41]]]
NZTM_RINGS = [[[1750000, 5900000], [1750000, 5901000], [1751000, 5901000], [1751000, 5900000], [1750000, 5900000]]]


@needs_arcgis
def test_sdf_bbox_projects_to_native_crs_not_4326():
    """Finding 7: an SDF in 4326 for a 2193 layer was projected to 4326."""
    cql = bbox_sdf_into_cql_filter(_sdf(WGS84_RINGS, 4326), "geom", 2193)
    min_n, min_e, max_n, max_e = _numbers(cql.split(",", 1)[1])
    assert 5_400_000 < min_n < max_n < 5_600_000
    assert 1_600_000 < min_e < max_e < 1_800_000


@needs_arcgis
def test_sdf_geom_projects_to_native_crs_not_4326():
    cql = geom_sdf_into_cql_filter(_sdf(WGS84_RINGS, 4326), "geom", 2193)
    nums = _numbers(cql.split(",", 1)[1])
    assert all(5_400_000 < n < 5_600_000 for n in nums[0::2])
    assert all(1_600_000 < n < 1_800_000 for n in nums[1::2])


@needs_arcgis
def test_sdf_geom_2193_integer_coordinates_swap():
    cql = geom_sdf_into_cql_filter(_sdf(NZTM_RINGS, 2193), "geom", 2193)
    nums = _numbers(cql.split(",", 1)[1])
    assert all(n > 5_000_000 for n in nums[0::2])
    assert all(n < 2_000_000 for n in nums[1::2])


@needs_arcgis
def test_sdf_bbox_east_first_does_not_swap():
    rings = [[[100, 200], [100, 400], [300, 400], [300, 200], [100, 200]]]
    cql = bbox_sdf_into_cql_filter(_sdf(rings, 3857), "geom", 3857)
    assert cql == "bbox(geom,100.0,200.0,300.0,400.0)"


@needs_arcgis
def test_sdf_cql_is_deterministic():
    sdf = _sdf(WGS84_RINGS, 4326)
    assert geom_sdf_into_cql_filter(sdf, "geom", 2193) == geom_sdf_into_cql_filter(sdf, "geom", 2193)
