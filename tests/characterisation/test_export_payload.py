"""Characterisation tests: the JSON body ``export()`` sends.

These pin kapipy 0.4.3's export request: the ``items``, ``formats``, ``crs`` and
``extent`` that ``item.export(...)`` POSTs to ``exports/validate/`` and then to
``exports/``. The item metadata is replayed from the recorded LINZ responses
(see ``linz_fixtures.py``); the export endpoints get canned answers, because
what is pinned is what kapipy sends.

The extent is GeoJSON in WGS84 with **clockwise** rings, whatever the input
orientation, because the export API reads an anticlockwise ring as crossing
the antimeridian.

- WGS84 input: the exact extent.
- ``bbox_geometry=`` differs by frame: a ``.gdf`` bbox is the WGS84 envelope of
  the reprojected frame, an ``.sdf`` bbox is the frame's own-CRS envelope,
  reprojected; and their rings start at different corners.
- Reprojected input (EPSG:2193): each coordinate matches the pinned value to a
  relative 1e-9, as PROJ builds differ in the last digits.

A deliberate change updates the pinned value in the same PR, with a changelog
line, and the PR description names it.
"""

import pandas as pd
import pytest

from kapipy.gis import GISK
from linz_fixtures import (
    API_URL,
    EXPORT_URL,
    EXPORT_VALIDATE_URL,
    needs_arcgis,
    needs_geopandas,
    posted_json,
    replay,
)

# Anticlockwise, so that the clockwise rewrite shows.
WGS84_CCW_RING = [(174.5, -41.25), (174.75, -41.25), (174.75, -41.0), (174.5, -41.0), (174.5, -41.25)]
NZTM_RING = [(1750000, 5900000), (1750000, 5901000), (1751000, 5901000), (1751000, 5900000), (1750000, 5900000)]

RAIL_STATIONS = {"items": [{"item": f"{API_URL}layers/50318/"}], "formats": {"vector": "application/x-ogc-gpkg"}}


def sent_bodies(item_id, **kwargs):
    """Runs ``export(**kwargs)`` and returns the validate body and the export body."""
    with replay(item_id) as router:
        item = GISK(name="linz", api_key="dummy-key").content.get(item_id)
        job = item.export(**kwargs)
        validate = posted_json(router, EXPORT_VALIDATE_URL)
        export = posted_json(router, EXPORT_URL)
    assert job.id == 1
    assert len(validate) == 1 and len(export) == 1
    return validate[0], export[0]


def sent_body(item_id, **kwargs):
    """The export body, after checking that validation was sent the same body."""
    validate, export = sent_bodies(item_id, **kwargs)
    assert validate == export
    return export


def _gdf(ring, epsg):
    import geopandas as gpd
    from shapely.geometry import Polygon

    return gpd.GeoDataFrame({"id": [1]}, geometry=[Polygon(ring)], crs=f"EPSG:{epsg}")


def _sdf(ring, epsg):
    from arcgis.geometry import Polygon

    polygon = Polygon({"rings": [[list(p) for p in ring]], "spatialReference": {"wkid": epsg}})
    sdf = pd.DataFrame({"id": [1], "SHAPE": [polygon]})
    sdf.spatial.set_geometry("SHAPE")
    return sdf



def polygon(*ring):
    return {"type": "Polygon", "coordinates": [[list(p) for p in ring]]}


def assert_extent_close(actual, expected):
    """Same structure; each coordinate within a relative 1e-9."""
    assert actual["type"] == expected["type"]
    [actual_ring] = actual["coordinates"]
    [expected_ring] = expected["coordinates"]
    assert len(actual_ring) == len(expected_ring)
    for a, e in zip(actual_ring, expected_ring):
        assert a == pytest.approx(e, rel=1e-9, abs=0)


# --- no extent -----------------------------------------------------------------


def test_layer_defaults_to_native_crs():
    assert sent_body("50318", export_format="geopackage") == {**RAIL_STATIONS, "crs": "EPSG:2193"}


def test_layer_out_sr():
    assert sent_body("50318", export_format="geopackage", out_sr=4326) == {**RAIL_STATIONS, "crs": "EPSG:4326"}


@pytest.mark.parametrize("export_format", ["csv", "CSV", "text/csv"])
def test_table_has_no_crs_or_extent(export_format):
    assert sent_body("113761", export_format=export_format) == {
        "items": [{"item": f"{API_URL}tables/113761/"}],
        "formats": {"table": "text/csv"},
    }


def test_extra_keyword_arguments_go_into_the_body():
    body = sent_body("50318", export_format="geopackage", options={"layer_name": "x"})
    assert body == {**RAIL_STATIONS, "options": {"layer_name": "x"}, "crs": "EPSG:2193"}


# --- WGS84 extent: exact -------------------------------------------------------

CLOCKWISE_FROM_GEOJSON = polygon((174.5, -41.25), (174.5, -41.0), (174.75, -41.0), (174.75, -41.25), (174.5, -41.25))


def test_geojson_filter_geometry_is_sent_clockwise():
    body = sent_body("50318", export_format="geopackage", filter_geometry=polygon(*WGS84_CCW_RING))
    assert body == {**RAIL_STATIONS, "crs": "EPSG:2193", "extent": CLOCKWISE_FROM_GEOJSON}


BBOX_CLOCKWISE_FROM_EAST = polygon((174.75, -41.25), (174.5, -41.25), (174.5, -41.0), (174.75, -41.0), (174.75, -41.25))

# (argument, frame) -> extent. Since B27 a .gdf and an .sdf give the same
# extent: both are read into shapely and boxed by core.
WGS84_EXTENTS = [
    pytest.param("bbox_geometry", _gdf, BBOX_CLOCKWISE_FROM_EAST, id="bbox-gdf", marks=needs_geopandas),
    pytest.param("bbox_geometry", _sdf, BBOX_CLOCKWISE_FROM_EAST, id="bbox-sdf", marks=needs_arcgis),
    pytest.param("filter_geometry", _gdf, CLOCKWISE_FROM_GEOJSON, id="filter-gdf", marks=needs_geopandas),
    pytest.param("filter_geometry", _sdf, CLOCKWISE_FROM_GEOJSON, id="filter-sdf", marks=needs_arcgis),
]


@pytest.mark.parametrize("argument, make_frame, expected", WGS84_EXTENTS)
def test_wgs84_frame_extent(argument, make_frame, expected):
    body = sent_body("50318", export_format="geopackage", **{argument: make_frame(WGS84_CCW_RING, 4326)})
    assert body == {**RAIL_STATIONS, "crs": "EPSG:2193", "extent": expected}


# --- EPSG:2193 extent: reprojected to WGS84 ------------------------------------

# The NZTM square, reprojected to WGS84: no longer axis-aligned.
NZTM_SQUARE_IN_WGS84 = polygon(
    (174.68653554801026, -37.03423442704711),
    (174.68633627756532, -37.0252239577795),
    (174.69757404286315, -37.02506368644275),
    (174.697774639699, -37.03407410360207),
    (174.68653554801026, -37.03423442704711),
)
# Its WGS84 envelope: a little larger.
NZTM_SQUARE_WGS84_ENVELOPE = polygon(
    (174.697774639699, -37.03423442704711),
    (174.68633627756532, -37.03423442704711),
    (174.68633627756532, -37.02506368644275),
    (174.697774639699, -37.02506368644275),
    (174.697774639699, -37.03423442704711),
)

# A bbox is taken after reprojecting to WGS84, for a .gdf and an .sdf alike.
# (Before B27 an .sdf bbox was taken in the frame's CRS and then reprojected,
# so it was the reprojected square.)
NZTM_EXTENTS = [
    pytest.param("bbox_geometry", _gdf, NZTM_SQUARE_WGS84_ENVELOPE, id="bbox-gdf", marks=needs_geopandas),
    pytest.param("bbox_geometry", _sdf, NZTM_SQUARE_WGS84_ENVELOPE, id="bbox-sdf", marks=needs_arcgis),
    pytest.param("filter_geometry", _gdf, NZTM_SQUARE_IN_WGS84, id="filter-gdf", marks=needs_geopandas),
    pytest.param("filter_geometry", _sdf, NZTM_SQUARE_IN_WGS84, id="filter-sdf", marks=needs_arcgis),
]


@pytest.mark.parametrize("argument, make_frame, expected", NZTM_EXTENTS)
def test_nztm_frame_extent(argument, make_frame, expected):
    body = sent_body("50318", export_format="geopackage", **{argument: make_frame(NZTM_RING, 2193)})
    extent = body.pop("extent")
    assert body == {**RAIL_STATIONS, "crs": "EPSG:2193"}
    assert_extent_close(extent, expected)
