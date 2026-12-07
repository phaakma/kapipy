"""Tests for filter input recognition (findings 8, 9, 10, 15).

HTTP is faked with respx on a non-LINZ portal.
"""

import json

import httpx
import pandas as pd
import pytest
import respx
from dacite import from_dict
from shapely.geometry import shape

from kapipy.conversion import get_data_type, sdf_to_single_geometry
from kapipy.gis import GISK, arcgis_available
from kapipy.vector_item import VectorItem
from sample_api_data import LAYER_JSON

PORTAL = "https://example.test/"

has_arcgis = arcgis_available()

GEOJSON_POLYGON = {
    "type": "Polygon",
    "coordinates": [[[174.0, -41.0], [175.0, -41.0], [175.0, -40.0], [174.0, -41.0]]],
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
    item._supports_wfs = True
    return item


@pytest.fixture
def no_http():
    """Fails the test if any request is sent."""
    with respx.mock(assert_all_called=False) as router:
        router.route().mock(side_effect=AssertionError("unexpected HTTP request"))
        yield router


UNRECOGNISED = [
    pytest.param("POLYGON((0 0, 1 0, 1 1, 0 0))", id="wkt-string"),
    pytest.param([174.0, -41.0, 175.0, -40.0], id="list"),
    pytest.param({"not": "geojson"}, id="non-geojson-dict"),
]


@pytest.mark.parametrize("value", UNRECOGNISED)
@pytest.mark.parametrize("argument", ["bbox_geometry", "filter_geometry"])
def test_query_unrecognised_filter_raises(no_http, argument, value):
    """Finding 8: an unrecognised filter raises instead of fetching the whole layer."""
    with pytest.raises(TypeError, match=argument):
        make_layer().query(**{argument: value})


def test_query_geojson_dict_filter_raises(no_http):
    """query() does not take GeoJSON dicts, so it must not silently drop one."""
    with pytest.raises(TypeError, match="filter_geometry"):
        make_layer().query(filter_geometry=GEOJSON_POLYGON)


@pytest.mark.parametrize("value", UNRECOGNISED)
@pytest.mark.parametrize("argument", ["bbox_geometry", "filter_geometry"])
def test_export_unrecognised_filter_raises(no_http, argument, value):
    """Finding 9: an unrecognised export filter raises instead of exporting everything."""
    with pytest.raises(TypeError, match=argument):
        make_layer().export("geopackage", **{argument: value})


def test_export_geojson_dict_filter_is_sent():
    """Finding 9: a GeoJSON dict filter_geometry reaches the API as the extent."""
    item = make_layer()
    with respx.mock() as router:
        validate = router.post(url__regex=r".*/exports/validate/$").mock(
            return_value=httpx.Response(200, json={"items": [{"is_valid": True}]})
        )
        export = router.post(url__regex=r".*/exports/$").mock(
            return_value=httpx.Response(
                201, json={"id": 1, "url": f"{PORTAL}services/api/v1.x/exports/1/"}
            )
        )

        item.export("geopackage", filter_geometry=GEOJSON_POLYGON)

    # The extent is the same shape; B10 sends its ring clockwise.
    for call in (validate.calls.last, export.calls.last):
        extent = json.loads(call.request.content)["extent"]
        assert shape(extent).equals(shape(GEOJSON_POLYGON))


def test_get_data_type_geojson_dict():
    assert get_data_type(GEOJSON_POLYGON) == "geojson"
    assert get_data_type({"type": "Feature"}) == "unknown"


@pytest.mark.skipif(not has_arcgis, reason="arcgis module not installed")
def test_plain_dataframe_is_not_sdf():
    """Finding 10: with arcgis installed, a DataFrame without geometry is not an SEDF."""
    df = pd.DataFrame({"id": [1, 2], "name": ["a", "b"]})
    assert get_data_type(df) == "unknown"


@pytest.mark.skipif(not has_arcgis, reason="arcgis module not installed")
@pytest.mark.parametrize("index", [[7, 3], [1, 0]])
def test_sdf_to_single_geometry_permuted_index(index):
    """Finding 15: the union uses positions, not index labels."""
    from arcgis.geometry import Polygon

    sr = {"wkid": 2193}
    left = Polygon({"rings": [[[0, 0], [0, 10], [10, 10], [10, 0], [0, 0]]], "spatialReference": sr})
    right = Polygon({"rings": [[[10, 0], [10, 10], [20, 10], [20, 0], [10, 0]]], "spatialReference": sr})
    sdf = pd.DataFrame({"id": [1, 2], "SHAPE": [left, right]}, index=index)
    sdf.spatial.set_geometry("SHAPE")
    assert get_data_type(sdf) == "sdf"

    geom = sdf_to_single_geometry(sdf)

    assert geom.area == pytest.approx(200)
