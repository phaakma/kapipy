"""Tests for kapipy.crop_layers_manager (findings 4, 20, 43).

Response shapes follow the live LINZ crop-layer API, with the host
rewritten to a non-LINZ portal.
"""

import httpx
import pytest
import respx

from kapipy.gis import GISK

PORTAL = "https://example.test/"
API = f"{PORTAL}services/api/v1.x/"
CROP_LAYERS_URL = f"{API}exports/croplayers/"
LAYER_URL = f"{CROP_LAYERS_URL}2005/"
FEATURES_URL = f"{LAYER_URL}cropfeatures/"
FEATURE_URL = f"{FEATURES_URL}12012/"

GEOMETRY = {
    "type": "MultiPolygon",
    "coordinates": [[[[168.48, -46.27], [168.61, -44.65], [170.12, -44.70], [168.48, -46.27]]]],
}

CROP_LAYERS = [
    {
        "id": 2005,
        "name": "Map Sheets",
        "url": LAYER_URL,
        "features": FEATURES_URL,
        "extent": GEOMETRY,
        "source_layer": f"{API}layers/50169/versions/412155/",
        "source_layer_id": 50169,
        "label_attribute": "sheet_name",
        "state": "active",
        "feature_count": 1,
    }
]
CROP_FEATURES = [{"id": 12012, "name": "Alexandra", "url": FEATURE_URL}]
CROP_FEATURE = {"id": 12012, "name": "Alexandra", "url": FEATURE_URL, "geometry": GEOMETRY}


@pytest.fixture
def gisk():
    return GISK(url=PORTAL, api_key="dummy-key")


@pytest.fixture
def portal():
    """Fakes the crop-layer API on a non-LINZ portal and watches the LINZ host."""
    with respx.mock(assert_all_called=False) as router:
        router.get(CROP_LAYERS_URL).mock(return_value=httpx.Response(200, json=CROP_LAYERS))
        router.get(FEATURES_URL).mock(return_value=httpx.Response(200, json=CROP_FEATURES))
        router.get(FEATURE_URL).mock(return_value=httpx.Response(200, json=CROP_FEATURE))
        router.linz = router.route(host="data.linz.govt.nz").mock(
            return_value=httpx.Response(200, json=CROP_LAYERS)
        )
        yield router


def assert_only_portal_called(router):
    assert not router.linz.called, "a request (with the API key) went to the LINZ host"
    assert router.calls, "no request was made"
    for call in router.calls:
        assert call.request.url.host == "example.test"


def test_crop_layers_use_the_sessions_portal(gisk, portal):
    """Findings 20, 43: a non-LINZ GISK never sends a request (or its key) to LINZ."""
    layers = gisk.content.crop_layers.all()

    assert [layer.id for layer in layers] == [2005]
    assert gisk.content.crop_layers.base_url == CROP_LAYERS_URL
    assert_only_portal_called(portal)


@respx.mock
def test_portal_without_crop_layers(gisk):
    """Portals without crop layers (e.g. Stats NZ) return an empty list, not an error."""
    respx.get(CROP_LAYERS_URL).mock(return_value=httpx.Response(200, json=[]))
    crop_layers = gisk.content.crop_layers

    assert crop_layers.all() == []
    with pytest.raises(KeyError):
        crop_layers.get(2005)
    assert crop_layers.find_item("map sheets") is None
    with pytest.raises(KeyError):
        crop_layers[2005]


def test_linz_portal_still_uses_linz_crop_layers():
    gisk = GISK(name="linz", api_key="dummy-key")

    assert gisk.content.crop_layers.base_url == (
        "https://data.linz.govt.nz/services/api/v1.x/exports/croplayers/"
    )


def test_crop_layers_follow_api_version():
    gisk = GISK(url=PORTAL, api_key="dummy-key", api_version="v1.2")

    assert gisk.content.crop_layers.base_url == f"{PORTAL}services/api/v1.2/exports/croplayers/"


def test_crop_layers_getitem_by_id_and_name(gisk, portal):
    """Finding 4: CropLayersManager.__getitem__ by name called an undefined find()."""
    crop_layers = gisk.content.crop_layers

    assert crop_layers[2005].name == "Map Sheets"
    assert crop_layers["map sheets"].id == 2005
    with pytest.raises(KeyError):
        crop_layers[9999]
    assert_only_portal_called(portal)


def test_crop_feature_fetch_and_getitem(gisk, portal):
    """Finding 4: feature fetch used the undefined features_url, and lookups by
    name called an undefined find()."""
    manager = gisk.content.crop_layers[2005]["Alexandra"]

    assert [f.id for f in manager.all()] == [12012]
    assert manager[12012].name == "Alexandra"
    assert manager["alexandra"].id == 12012
    assert [f.id for f in manager] == [12012]
    assert manager.all()[0].geometry == GEOMETRY
    assert_only_portal_called(portal)


def test_crop_feature_carries_the_session(gisk, portal):
    """Finding 4: CropFeature objects were created without a session."""
    manager = gisk.content.crop_layers.get(2005).get(12012)

    assert manager.get()._session is gisk.session
    assert manager.all()[0]._session is gisk.session
    assert_only_portal_called(portal)


def test_get_unknown_id_raises_key_error(gisk, portal):
    """A stale crop layer or crop feature id raises KeyError naming the id,
    not a confusing AttributeError on None further down the chain."""
    crop_layers = gisk.content.crop_layers

    with pytest.raises(KeyError, match="9999"):
        crop_layers.get(9999)
    with pytest.raises(KeyError, match="10870"):
        crop_layers.get(2005).get(10870)
    assert_only_portal_called(portal)


def _crop_feature():
    from kapipy.crop_layers_manager import CropFeature

    ring = [[174, -41], [175, -41], [175, -40], [174, -41]]
    return CropFeature(id=1, name="x", url="u", geometry={"type": "Polygon", "coordinates": [ring]})


@pytest.mark.backend("geopandas")
def test_crop_feature_gdf_through_backend():
    gdf = _crop_feature().gdf
    assert list(gdf.columns) == ["id", "name", "url", "geometry"]
    assert gdf.crs.to_epsg() == 4326
    assert str(gdf["id"].dtype) == "Int64"


@pytest.mark.backend("arcgis")
def test_crop_feature_sdf_through_backend():
    sdf = _crop_feature().sdf
    assert list(sdf.columns) == ["id", "name", "url", "OBJECTID", "SHAPE"]
    assert sdf.spatial.sr["wkid"] == 4326
