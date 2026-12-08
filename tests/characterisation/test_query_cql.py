"""Characterisation tests: the CQL that ``query()`` sends for a geometry filter.

These pin kapipy 0.4.3's ``cql_filter`` for ``bbox_geometry=`` and
``filter_geometry=``, read from the WFS request that kapipy sends to the
recorded LINZ responses (see ``linz_fixtures.py``). The literal is in the
layer's native CRS, in that CRS's EPSG axis order: EPSG:2193 and EPSG:4326 are
both north first.

- No reprojection: the exact string.
- Reprojection: the same input twice in one process gives the same string, and
  each coordinate matches the pinned value to a relative 1e-9 (about 2 mm in
  NZTM). PROJ builds differ in the last digits: arcpy and pyproj already do.

A deliberate change updates the pinned value in the same PR, with a changelog
line, and the PR description names it.
"""

import re

import pandas as pd
import pytest

from kapipy.gis import GISK
from linz_fixtures import needs_arcgis, needs_geopandas, replay, wfs_forms

# Whole metres and binary-exact degrees, so that every shapely and GEOS
# version writes them the same way.
NZTM_RING = [(1750000, 5900000), (1750000, 5901000), (1751000, 5901000), (1751000, 5900000), (1750000, 5900000)]
WGS84_RING = [(174.5, -41.25), (174.5, -41.0), (174.75, -41.0), (174.75, -41.25), (174.5, -41.25)]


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


FRAME_MAKERS = [
    pytest.param(_gdf, id="gdf", marks=needs_geopandas),
    pytest.param(_sdf, id="sdf", marks=needs_arcgis),
]


def sent_cql(item_id, calls):
    """
    Runs each ``query(**kwargs)`` in ``calls`` on one item and returns the
    ``cql_filter`` of each WFS request.
    """
    with replay(item_id) as router:
        item = GISK(name="linz", api_key="dummy-key").content.get(item_id)
        for kwargs in calls:
            item.query(**kwargs)
        forms = wfs_forms(router)
    assert len(forms) == len(calls)
    return [form.get("cql_filter") for form in forms]


NUMBER = re.compile(r"-?\d+(?:\.\d+)?")


def assert_cql_close(actual, expected):
    """Same text apart from the numbers; each number within a relative 1e-9."""
    assert NUMBER.sub("#", actual) == NUMBER.sub("#", expected)
    actual_numbers = [float(n) for n in NUMBER.findall(actual)]
    expected_numbers = [float(n) for n in NUMBER.findall(expected)]
    assert actual_numbers == pytest.approx(expected_numbers, rel=1e-9, abs=0)


# --- no reprojection: exact ---------------------------------------------------

EXACT = [
    pytest.param(
        "50318",
        {"bbox_geometry": NZTM_RING},
        2193,
        "bbox(GEOMETRY,5900000.0,1750000.0,5901000.0,1751000.0)",
        id="2193-bbox",
    ),
    pytest.param(
        "50318",
        {"bbox_geometry": NZTM_RING, "cql_filter": "name = 'Mataura Station'"},
        2193,
        "bbox(GEOMETRY,5900000.0,1750000.0,5901000.0,1751000.0) AND name = 'Mataura Station'",
        id="2193-bbox-and-filter",
    ),
    pytest.param(
        "50318",
        {"filter_geometry": NZTM_RING},
        2193,
        "INTERSECTS(GEOMETRY,POLYGON ((5900000 1750000, 5901000 1750000, "
        "5901000 1751000, 5900000 1751000, 5900000 1750000)))",
        id="2193-filter",
    ),
    pytest.param(
        "50844",
        {"bbox_geometry": WGS84_RING},
        4326,
        "bbox(GEOMETRY,-41.25,174.5,-41.0,174.75)",
        id="4326-bbox",
    ),
    pytest.param(
        "50844",
        {"filter_geometry": WGS84_RING},
        4326,
        "INTERSECTS(GEOMETRY,POLYGON ((-41.25 174.5, -41 174.5, -41 174.75, "
        "-41.25 174.75, -41.25 174.5)))",
        id="4326-filter",
    ),
]


@pytest.mark.parametrize("make_frame", FRAME_MAKERS)
@pytest.mark.parametrize("item_id, kwargs, epsg, expected", EXACT)
def test_cql_without_reprojection(make_frame, item_id, kwargs, epsg, expected):
    kwargs = {k: make_frame(v, epsg) if k.endswith("_geometry") else v for k, v in kwargs.items()}
    assert sent_cql(item_id, [kwargs]) == [expected]


# --- reprojection: EPSG:4326 filter on the EPSG:2193 layer --------------------

REPROJECTED = [
    pytest.param(
        "bbox_geometry",
        "bbox(GEOMETRY,5432013.3254462695,1725676.331584295,5460159.417624241,1747180.9112946503)",
        id="bbox",
    ),
    pytest.param(
        "filter_geometry",
        "INTERSECTS(GEOMETRY,POLYGON ((5432405.140258569 1725676.331584295, "
        "5460159.417624241 1726154.3323277845, 5459768.072170155 1747180.9112946503, "
        "5432013.3254462695 1746623.1880016583, 5432405.140258569 1725676.331584295)))",
        id="filter",
    ),
]


@pytest.mark.parametrize("make_frame", FRAME_MAKERS)
@pytest.mark.parametrize("argument, expected", REPROJECTED)
def test_cql_with_reprojection(make_frame, argument, expected):
    calls = [{argument: make_frame(WGS84_RING, 4326)} for _ in range(2)]
    first, second = sent_cql("50318", calls)
    assert first == second
    assert_cql_close(first, expected)
