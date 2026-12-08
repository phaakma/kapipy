"""Tests for the arcgis usability check (review finding 44).

pandas 3.1 breaks `arcgis.features.GeoAccessor`, so arcgis can be installed
but unusable. These tests simulate the installed, broken and missing cases,
so they run the same way in every test environment.
"""

import importlib.util
import subprocess
import sys

import pytest

import kapipy.gis as gis
from kapipy.wfs_response import WFSResponse

GEOJSON = {"type": "FeatureCollection", "features": []}


@pytest.fixture(autouse=True)
def reset_arcgis_status(monkeypatch):
    """Clear the cached arcgis status before and after each test."""
    monkeypatch.setattr(gis, "_arcgis_status", None)
    yield
    gis._arcgis_status = None


@pytest.fixture
def arcgis_broken(monkeypatch):
    """Make arcgis look installed, with `arcgis.features` failing to import."""
    real_find_spec = importlib.util.find_spec

    def fake_find_spec(name, *args, **kwargs):
        if name == "arcgis":
            return object()
        return real_find_spec(name, *args, **kwargs)

    monkeypatch.setattr(gis.importlib.util, "find_spec", fake_find_spec)
    # A None entry in sys.modules makes the import raise ImportError.
    monkeypatch.setitem(sys.modules, "arcgis.features", None)


@pytest.fixture
def arcgis_missing(monkeypatch):
    """Make arcgis look not installed."""
    real_find_spec = importlib.util.find_spec

    def fake_find_spec(name, *args, **kwargs):
        if name == "arcgis":
            return None
        return real_find_spec(name, *args, **kwargs)

    monkeypatch.setattr(gis.importlib.util, "find_spec", fake_find_spec)


def test_broken_arcgis_is_not_available(arcgis_broken):
    assert gis._check_arcgis()[0] == "broken"
    assert gis.arcgis_available() is False
    with pytest.warns(DeprecationWarning, match="has_arcgis"):
        assert gis.has_arcgis is False


def test_sdf_with_broken_arcgis_raises_clear_message(arcgis_broken):
    resp = WFSResponse(GEOJSON, None)

    with pytest.raises(ImportError) as excinfo:
        resp.sdf

    message = str(excinfo.value)
    assert "pandas<3.1" in message
    assert "pip install kapipy[arcgis]" in message
    assert "ArcGIS Pro" in message
    assert "do not install the kapipy[arcgis] extra" in message
    # The original import error is kept as the cause.
    assert isinstance(excinfo.value.__cause__, ImportError)


def test_sdf_without_arcgis_still_raises_value_error(arcgis_missing):
    resp = WFSResponse(GEOJSON, None)

    # BackendUnavailable is a ValueError, as before 0.5.
    with pytest.raises(ValueError, match=r"'arcgis' backend is unavailable \(not installed\)"):
        resp.sdf


def test_missing_arcgis_is_not_available(arcgis_missing):
    assert gis._check_arcgis() == ("not installed", None)
    with pytest.warns(DeprecationWarning, match="has_arcgis"):
        assert gis.has_arcgis is False


def test_status_is_cached(arcgis_missing):
    first = gis._check_arcgis()
    assert gis._check_arcgis() is first


def test_importing_kapipy_does_not_import_arcgis():
    # The GeoAccessor check takes seconds, so it must not run at import time.
    code = (
        "import sys, kapipy, kapipy.gis, kapipy.wfs_response, kapipy.conversion;"
        "sys.exit(1 if 'arcgis' in sys.modules else 0)"
    )
    result = subprocess.run([sys.executable, "-c", code])
    assert result.returncode == 0
