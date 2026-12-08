"""B28 (seam S5): the public facade.

`to(name)` and its shortcuts, `filter_crs=` and core-native filters, the
no-CRS `FutureWarning`, `CropFeature.to()`, the top-level `kapipy` exports,
and the API reference's public paths (013 D3).
"""

import importlib
import re
import sys
import warnings
from pathlib import Path

import pytest
from dacite import from_dict
from shapely.geometry import box, mapping

import kapipy
from kapipy.crop_layers_manager import CropFeature
from kapipy.gis import GISK
from kapipy.vector_item import VectorItem
from kapipy.wfs_response import WFSResponse
from sample_api_data import LAYER_JSON

NATIVE = 4167  # the sample layer's CRS
WGS_BOX = box(174.0, -41.0, 175.0, -40.0)
NZTM_BOX = box(1700000, 5400000, 1800000, 5500000)


class _StubAudit:
    enabled = True

    def add_request_record(self, **kwargs):
        pass


class _StubContent:
    def __init__(self):
        self.jobs = []


class _Captured(Exception):
    pass


def make_layer():
    item = from_dict(data_class=VectorItem, data=LAYER_JSON)
    gisk = GISK(url="https://example.test/", api_key="dummy-key")
    item.attach_resources(session=gisk.session, audit=_StubAudit(), content=_StubContent())
    item._supports_wfs = True
    return item


def query_cql(**kwargs):
    """The CQL filter query() would send, without sending it."""
    layer = make_layer()
    sent = {}
    layer._run_wfs_query = lambda **kw: sent.update(kw)
    layer.query(**kwargs)
    return sent["cql_filter"]


def export_extent(**kwargs):
    """The extent export() would send, without sending it."""
    layer = make_layer()
    sent = {}

    def capture(export_format, **kw):
        sent.update(kw)
        raise _Captured

    layer._resolve_export_format = lambda f: f
    layer._validate_export_request = capture
    with pytest.raises(_Captured):
        layer.export("geopackage", **kwargs)
    return sent["filter_geometry"]


class GeoInterface:
    def __init__(self, geom):
        self.__geo_interface__ = mapping(geom)


def response(features=None):
    layer = make_layer()
    geojson = {"type": "FeatureCollection", "features": features or []}
    return WFSResponse(geojson, None, item=layer, out_sr=NATIVE)


# --- to() --------------------------------------------------------------------


def test_to_unknown_name_lists_registered_backends():
    with pytest.raises(ValueError, match=r"unknown backend 'polars'; registered: pandas, geopandas, arcgis"):
        response().to("polars")


def test_to_does_not_take_aliases():
    with pytest.raises(ValueError, match="unknown backend 'gdf'"):
        response().to("gdf")


def test_df_shortcut_is_to_pandas_and_cached():
    resp = response()
    assert resp.df is resp.to("pandas")
    assert resp.to("pandas") is resp.to("pandas")


@pytest.mark.backend("geopandas")
def test_gdf_shortcut_is_to_geopandas():
    resp = response()
    assert resp.gdf is resp.to("geopandas")


@pytest.mark.backend("arcgis")
def test_sdf_shortcut_is_to_arcgis():
    resp = response()
    assert resp.sdf is resp.to("arcgis")


def _crop_feature():
    return CropFeature(id=7, name="Wellington", url="https://example.test/crop/7/", geometry=mapping(WGS_BOX))


def test_crop_feature_to_pandas():
    df = _crop_feature().to("pandas")
    assert list(df.columns) == ["id", "name", "url"]
    assert df["name"].tolist() == ["Wellington"]


@pytest.mark.backend("geopandas")
def test_crop_feature_gdf_is_to_geopandas_in_wgs84():
    feature = _crop_feature()
    assert feature.gdf is feature.to("geopandas")
    assert feature.gdf.crs.to_epsg() == 4326


def test_crop_feature_to_unknown_name():
    with pytest.raises(ValueError, match="unknown backend"):
        _crop_feature().to("nope")


# --- filter_crs and core-native filters --------------------------------------


@pytest.mark.parametrize("argument", ["bbox_geometry", "filter_geometry"])
def test_shapely_without_crs_warns_naming_the_native_crs(argument):
    with pytest.warns(FutureWarning, match=rf"{argument} has no CRS; assuming EPSG:{NATIVE} \(the layer's native CRS\)") as record:
        query_cql(**{argument: WGS_BOX})
    assert Path(record[0].filename).name == "test_public_facade.py"
    assert "#filter-no-crs" in str(record[0].message)


def test_export_without_crs_warns_naming_wgs84():
    with pytest.warns(FutureWarning, match=r"filter_geometry has no CRS; assuming EPSG:4326 \(WGS84\)"):
        export_extent(filter_geometry=WGS_BOX)


def test_export_warning_points_at_the_caller():
    with pytest.warns(FutureWarning) as record:
        export_extent(bbox_geometry=WGS_BOX)
    assert Path(record[0].filename).name == "test_public_facade.py"


def test_filter_crs_silences_the_warning_and_reprojects():
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        explicit = query_cql(filter_geometry=NZTM_BOX, filter_crs=2193)
    with pytest.warns(FutureWarning):
        assumed = query_cql(filter_geometry=NZTM_BOX)
    assert explicit != assumed  # NZTM metres were reprojected, not read as degrees


def test_geo_interface_object_is_core_native():
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        a = query_cql(filter_geometry=GeoInterface(WGS_BOX), filter_crs=4326)
        b = query_cql(filter_geometry=WGS_BOX, filter_crs="EPSG:4326")
    assert a == b


def test_geojson_dict_is_wgs84_without_warning():
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        a = query_cql(filter_geometry=mapping(WGS_BOX))
        b = query_cql(filter_geometry=WGS_BOX, filter_crs=4326)
    assert a == b


def test_filter_crs_overrides_a_geojson_dict():
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        a = query_cql(filter_geometry=mapping(NZTM_BOX), filter_crs=2193)
        b = query_cql(filter_geometry=NZTM_BOX, filter_crs=2193)
    assert a == b


def test_crop_feature_is_a_filter_in_wgs84():
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        a = query_cql(filter_geometry=_crop_feature())
        b = query_cql(filter_geometry=WGS_BOX, filter_crs=4326)
        extent = export_extent(filter_geometry=_crop_feature())
    assert a == b
    assert extent["type"] == "Polygon"


def test_crop_feature_conflicting_filter_crs_raises():
    with pytest.raises(ValueError, match="conflicts"):
        query_cql(filter_geometry=_crop_feature(), filter_crs=2193)


@pytest.mark.parametrize("call", [query_cql, export_extent])
def test_filter_crs_without_a_filter_raises(call):
    with pytest.raises((ValueError, _Captured), match="filter_crs needs"):
        call(filter_crs=2193)


@pytest.mark.backend("geopandas")
def test_frame_crs_conflict_raises():
    import geopandas as gpd

    gdf = gpd.GeoDataFrame(geometry=[NZTM_BOX], crs=2193)
    with pytest.raises(ValueError, match="conflicts with the CRS of filter_geometry"):
        query_cql(filter_geometry=gdf, filter_crs=4326)


@pytest.mark.backend("geopandas")
def test_frame_crs_matching_filter_crs_is_accepted():
    import geopandas as gpd

    gdf = gpd.GeoDataFrame(geometry=[NZTM_BOX], crs=2193)
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        assert query_cql(filter_geometry=gdf, filter_crs="EPSG:2193") == query_cql(filter_geometry=gdf)


@pytest.mark.backend("geopandas")
def test_frame_without_crs_uses_filter_crs():
    import geopandas as gpd

    gdf = gpd.GeoDataFrame(geometry=[NZTM_BOX])
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        a = query_cql(filter_geometry=gdf, filter_crs=2193)
    assert a == query_cql(filter_geometry=gpd.GeoDataFrame(geometry=[NZTM_BOX], crs=2193))


# --- top-level exports -------------------------------------------------------


def test_top_level_exports():
    from kapipy import custom_errors

    assert kapipy.GISK is GISK
    assert kapipy.AUDIT_MANAGER == "AUDIT_MANAGER"
    assert set(kapipy.__all__) >= {"GISK", "AUDIT_MANAGER", "KapipyError", "__version__"}
    for name in kapipy.__all__:
        assert hasattr(kapipy, name), name
    # Every KapipyError subclass in custom_errors is exported.
    family = {
        name
        for name, obj in vars(custom_errors).items()
        if isinstance(obj, type) and issubclass(obj, custom_errors.KapipyError)
    }
    assert family <= set(kapipy.__all__)


def test_import_kapipy_loads_no_backend_library(run_python):
    code = (
        "import sys, kapipy; "
        "print(sorted(m for m in ('geopandas', 'arcgis', 'arcpy') if m in sys.modules))"
    )
    out = run_python(code, capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "[]"


def test_gis_import_path_is_warning_free(run_python):
    out = run_python(
        "import warnings; warnings.simplefilter('error'); from kapipy.gis import GISK; from kapipy import GISK as G2; assert G2 is GISK",
        capture_output=True,
        text=True,
    )
    assert out.returncode == 0, out.stderr


# --- API reference: public paths only (013 D3) --------------------------------

REFERENCE = Path(__file__).parents[1] / "docs" / "reference.md"

# Public import paths (ADR 0003).
PUBLIC_MODULES = ("kapipy", "kapipy.gis", "kapipy.helpers", "kapipy.custom_errors", "kapipy.backends")

# Public objects that are reached through a GISK and have no public import
# path. The reference documents them under "Reached through GISK"; their
# submodule paths stay internal.
REACHED_THROUGH_GISK = {
    "kapipy.content_manager.ContentManager",
    "kapipy.audit_manager.AuditManager",
    "kapipy.data_classes.BaseItem",
    "kapipy.vector_item.VectorItem",
    "kapipy.table_item.TableItem",
    "kapipy.data_classes.ItemData",
    "kapipy.data_classes.VectorItemData",
    "kapipy.wfs_response.WFSResponse",
    "kapipy.data_classes.ExportFormat",
    "kapipy.job_result.JobResult",
    "kapipy.crop_layers_manager.CropFeature",
}


def reference_targets():
    return re.findall(r"^::: ([\w.]+)", REFERENCE.read_text(encoding="utf-8"), flags=re.M)


def _resolve(target):
    parts = target.split(".")
    for i in range(len(parts), 0, -1):
        try:
            obj = importlib.import_module(".".join(parts[:i]))
        except ImportError:
            continue
        for attr in parts[i:]:
            obj = getattr(obj, attr)
        return ".".join(parts[:i]), obj
    raise ImportError(target)


@pytest.mark.parametrize("target", reference_targets())
def test_reference_target_imports_from_a_public_path(target):
    module, obj = _resolve(target)
    assert obj is not None
    assert module in PUBLIC_MODULES or target in REACHED_THROUGH_GISK, (
        f"{target} is documented at an internal path"
    )
