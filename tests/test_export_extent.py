"""Tests for the export extent (findings 13, 14, 41, 42).

HTTP is faked with respx on a non-LINZ portal.
"""

import json

import httpx
import pytest
import respx
from dacite import from_dict
from shapely.geometry import LinearRing, MultiPolygon, Point, Polygon, shape

from kapipy._geometry import export_extent_geojson, geometry_cql_filter, read_filter
from kapipy.gis import GISK
from kapipy.vector_item import VectorItem
from sample_api_data import LAYER_JSON

PORTAL = "https://example.test/"

CCW_BOX = {
    "type": "Polygon",
    "coordinates": [[[174.0, -41.0], [175.0, -41.0], [175.0, -40.0], [174.0, -40.0], [174.0, -41.0]]],
}


class RecordingAudit:
    enabled = True

    def add_request_record(self, **kwargs):
        pass


class StubContent:
    def __init__(self):
        self.jobs = []


def make_layer():
    item = from_dict(data_class=VectorItem, data=LAYER_JSON)
    gisk = GISK(url=PORTAL, api_key="dummy-key")
    item.attach_resources(session=gisk.session, audit=RecordingAudit(), content=StubContent())
    return item


def exterior_rings(geojson):
    geom = shape(geojson)
    polygons = geom.geoms if isinstance(geom, MultiPolygon) else [geom]
    return [p.exterior for p in polygons]


def run_export(**kwargs):
    """Runs export() against faked endpoints and returns the extents sent."""
    with respx.mock() as router:
        validate = router.post(url__regex=r".*/exports/validate/$").mock(
            return_value=httpx.Response(200, json={"items": [{"is_valid": True}]})
        )
        export = router.post(url__regex=r".*/exports/$").mock(
            return_value=httpx.Response(
                201, json={"id": 1, "url": f"{PORTAL}services/api/v1.x/exports/1/"}
            )
        )
        make_layer().export("geopackage", **kwargs)
    return (
        json.loads(validate.calls.last.request.content)["extent"],
        json.loads(export.calls.last.request.content)["extent"],
    )


def ring_of_n_vertices(n):
    """A polygon whose ring has n coordinates, including the closing one."""
    circle = Point(174.5, -41.0).buffer(0.5, quad_segs=400)
    coords = list(circle.exterior.coords)[: n - 1]
    return Polygon(coords + [coords[0]])


def test_geojson_extent_sent_clockwise():
    """Finding 41: an anticlockwise GeoJSON extent reaches the API clockwise."""
    validated, exported = run_export(filter_geometry=CCW_BOX)

    for extent in (validated, exported):
        assert extent["type"] == "Polygon"
        assert not LinearRing(extent["coordinates"][0]).is_ccw
        assert shape(extent).equals(shape(CCW_BOX))


def test_multipolygon_extent_accepted():
    """Finding 14: a MultiPolygon extent is accepted, with every outer ring clockwise."""
    multi = {
        "type": "MultiPolygon",
        "coordinates": [
            CCW_BOX["coordinates"],
            [[[176.0, -39.0], [177.0, -39.0], [177.0, -38.0], [176.0, -38.0], [176.0, -39.0]]],
        ],
    }
    _, exported = run_export(filter_geometry=multi)

    assert exported["type"] == "MultiPolygon"
    assert all(not ring.is_ccw for ring in exterior_rings(exported))


def test_holes_sent_anticlockwise():
    with_hole = Polygon(
        [(174, -41), (175, -41), (175, -40), (174, -40)],
        [[(174.2, -40.8), (174.2, -40.2), (174.8, -40.2), (174.8, -40.8)]],
    )
    result = export_extent_geojson(json.loads(json.dumps(with_hole.__geo_interface__)))

    assert not LinearRing(result["coordinates"][0]).is_ccw
    assert LinearRing(result["coordinates"][1]).is_ccw


def test_extent_over_1000_vertices_raises_on_export():
    """Finding 42: the 1,000-vertex limit applies to the export extent."""
    big = json.loads(json.dumps(ring_of_n_vertices(1001).__geo_interface__))

    with respx.mock(assert_all_called=False) as router:
        router.route().mock(side_effect=AssertionError("unexpected HTTP request"))
        with pytest.raises(ValueError, match="1,000"):
            make_layer().export("geopackage", filter_geometry=big)


def test_extent_of_1000_vertices_is_accepted():
    ok = json.loads(json.dumps(ring_of_n_vertices(1000).__geo_interface__))
    assert export_extent_geojson(ok)["type"] == "Polygon"


def test_non_polygon_extent_raises():
    with pytest.raises(ValueError, match="Polygon or MultiPolygon"):
        export_extent_geojson({"type": "Point", "coordinates": [174.0, -41.0]})


@pytest.mark.backend("geopandas")
def test_gdf_bbox_extent_sent_clockwise():
    """Finding 41: the bbox_geometry extent built with shapely.box() is sent clockwise."""
    import geopandas as gpd

    gdf = gpd.GeoDataFrame(geometry=[shape(CCW_BOX)], crs="EPSG:4326")
    _, exported = run_export(bbox_geometry=gdf)

    assert not LinearRing(exported["coordinates"][0]).is_ccw


@pytest.mark.backend("geopandas")
def test_gdf_multipolygon_filter_accepted():
    """Finding 14: a GeoDataFrame of MultiPolygons is accepted on the export path."""
    import geopandas as gpd

    multi = MultiPolygon([shape(CCW_BOX), Polygon([(176, -39), (177, -39), (177, -38), (176, -38)])])
    gdf = gpd.GeoDataFrame(geometry=[multi], crs="EPSG:4326")
    _, exported = run_export(filter_geometry=gdf)

    assert exported["type"] == "MultiPolygon"
    assert all(not ring.is_ccw for ring in exterior_rings(exported))


@pytest.mark.backend("geopandas")
def test_cql_filter_has_no_vertex_limit():
    """Finding 42: the vertex limit is not applied to CQL filters."""
    import geopandas as gpd

    gdf = gpd.GeoDataFrame(geometry=[ring_of_n_vertices(1200)], crs="EPSG:4326")
    cql = geometry_cql_filter(*read_filter(gdf, "filter_geometry", ""), "shape", 4326)
    assert cql.startswith("INTERSECTS(shape,POLYGON")


@pytest.mark.backend("arcgis")
def test_sdf_multipart_filter_sent_as_clockwise_multipolygon():
    """Findings 13 and 41: a two-part SEDF polygon exports as a clockwise MultiPolygon."""
    import pandas as pd
    from arcgis.geometry import Polygon as EsriPolygon

    part_a = [[174, -41], [174, -40], [175, -40], [175, -41], [174, -41]]
    part_b = [[176, -39], [176, -38], [177, -38], [177, -39], [176, -39]]
    geom = EsriPolygon({"rings": [part_a, part_b], "spatialReference": {"wkid": 4326}})
    sdf = pd.DataFrame({"id": [1], "SHAPE": [geom]})
    sdf.spatial.set_geometry("SHAPE")

    _, exported = run_export(filter_geometry=sdf)

    assert exported["type"] == "MultiPolygon"
    assert shape(exported).area == pytest.approx(2)
    assert all(not ring.is_ccw for ring in exterior_rings(exported))


NZTM_SHELL = [[1750000, 5420000], [1750000, 5430000], [1760000, 5430000], [1760000, 5420000], [1750000, 5420000]]
NZTM_HOLE = [[1752000, 5422000], [1758000, 5422000], [1758000, 5428000], [1752000, 5428000], [1752000, 5422000]]


@pytest.mark.backend("arcgis")
@pytest.mark.parametrize("as_sdf", [True, False], ids=["sdf", "arcgis-polygon"])
def test_reprojected_esri_polygon_keeps_hole(as_sdf):
    """A polygon with a hole in EPSG:2193 survives reprojection to the export extent."""
    import pandas as pd
    from arcgis.geometry import Polygon as EsriPolygon

    geom = EsriPolygon({"rings": [NZTM_SHELL, NZTM_HOLE], "spatialReference": {"wkid": 2193}})
    if as_sdf:
        value = pd.DataFrame({"id": [1], "SHAPE": [geom]})
        value.spatial.set_geometry("SHAPE")
    else:
        value = geom

    _, exported = run_export(filter_geometry=value)

    assert exported["type"] == "Polygon"
    assert len(exported["coordinates"]) == 2
    assert not LinearRing(exported["coordinates"][0]).is_ccw
    assert LinearRing(exported["coordinates"][1]).is_ccw
    outer = Polygon(exported["coordinates"][0]).area
    assert shape(exported).area == pytest.approx(outer * (1 - 0.36), rel=0.01)


def _read_esri(rings):
    from arcgis.geometry import Polygon as EsriPolygon

    from kapipy.backends import ArcgisBackend

    geom = EsriPolygon({"rings": rings, "spatialReference": {"wkid": 2193}})
    geoms, crs = ArcgisBackend().read_filter_geometry(geom)
    assert crs == 2193
    return geoms[0]


@pytest.mark.backend("arcgis")
def test_esri_multipart_polygon_becomes_multipolygon():
    """Finding 13: two Esri outer rings are two polygons, not a polygon with a hole."""
    geom = _read_esri(
        [
            [[0, 0], [0, 1], [1, 1], [1, 0], [0, 0]],
            [[5, 5], [5, 6], [6, 6], [6, 5], [5, 5]],
        ]
    )

    assert geom.geom_type == "MultiPolygon"
    assert geom.is_valid
    assert geom.area == pytest.approx(2)


@pytest.mark.backend("arcgis")
def test_esri_polygon_with_hole():
    """Finding 13: an anticlockwise Esri ring is a hole in the outer ring containing it."""
    geom = _read_esri(
        [
            [[0, 0], [0, 10], [10, 10], [10, 0], [0, 0]],
            [[2, 2], [8, 2], [8, 8], [2, 8], [2, 2]],
        ]
    )

    assert geom.geom_type == "Polygon"
    assert len(geom.interiors) == 1
    assert geom.area == pytest.approx(64)


@pytest.mark.backend("arcgis")
def test_esri_hole_lands_in_its_own_shell():
    """With two shells, a hole listed last belongs to the shell that contains it."""
    geom = _read_esri(
        [
            [[0, 0], [0, 10], [10, 10], [10, 0], [0, 0]],
            [[20, 20], [20, 30], [30, 30], [30, 20], [20, 20]],
            [[22, 22], [28, 22], [28, 28], [22, 28], [22, 22]],
        ]
    )

    assert geom.geom_type == "MultiPolygon"
    assert geom.is_valid
    assert geom.area == pytest.approx(200 - 36)


@pytest.mark.backend("arcgis")
def test_curved_esri_geometry_raises():
    """A true curve cannot go through GeoJSON, so it raises rather than being dropped."""
    from arcgis.geometry import Geometry

    from kapipy.backends import ArcgisBackend

    curved = Geometry(
        {
            "curveRings": [[[0, 0], [0, 10], {"c": [[10, 0], [5, 5]]}]],
            "spatialReference": {"wkid": 2193},
        }
    )
    with pytest.raises(ValueError, match="curves"):
        ArcgisBackend().read_filter_geometry(curved)
