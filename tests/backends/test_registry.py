"""The backend registry with a fake backend (ticket 008)."""

import subprocess
import sys

import pytest

from kapipy import backends
from kapipy.backends import BackendUnavailable, FeatureTable, _registry
from kapipy.backends._pandas import DTYPES
from kapipy.custom_errors import KapipyError


class FakeBackend:
    def __init__(self, name="fake", ok=True, inbound=False):
        self.name = name
        self.dtypes = DTYPES
        self.ok = ok
        self.checks = 0
        if inbound:
            self.is_native = lambda obj: obj == "native"
            self.read_filter_geometry = lambda obj: ([], 4326)

    def is_available(self):
        self.checks += 1
        return self.ok

    def from_feature_table(self, ft):
        return ("fake", len(ft))


@pytest.fixture(autouse=True)
def clean_registry():
    saved = dict(_registry._registry)
    yield
    _registry._registry.clear()
    _registry._registry.update(saved)


def test_builtins_are_registered():
    assert set(backends.available()) >= {"pandas", "geopandas"}
    assert backends.available()["pandas"] == "available"


def test_register_and_use():
    backends.register(FakeBackend())
    assert _registry.get_backend("fake").from_feature_table(FeatureTable({})) == ("fake", 0)
    assert backends.available()["fake"] == "available"


def test_name_taken_raises_unless_replace():
    backends.register(FakeBackend())
    with pytest.raises(ValueError, match="already registered"):
        backends.register(FakeBackend())
    replacement = FakeBackend()
    backends.register(replacement, replace=True)
    assert _registry.get_backend("fake") is replacement


def test_a_builtin_can_be_replaced_deliberately():
    with pytest.raises(ValueError):
        backends.register(FakeBackend(name="pandas"))
    backends.register(FakeBackend(name="pandas"), replace=True)
    assert _registry.get_backend("pandas").from_feature_table(FeatureTable({})) == ("fake", 0)


@pytest.mark.parametrize("missing", ["name", "is_available", "from_feature_table", "dtypes"])
def test_missing_member_raises_type_error(missing):
    fake = FakeBackend()
    attrs = {m: getattr(fake, m) for m in ["name", "is_available", "from_feature_table", "dtypes"]}
    del attrs[missing]
    with pytest.raises(TypeError, match=missing):
        backends.register(_obj(attrs))


def _obj(attrs):
    obj = type("Partial", (), {})()
    for k, v in attrs.items():
        setattr(obj, k, v)
    return obj


def test_bad_members_raise_type_error():
    with pytest.raises(TypeError):
        backends.register(_obj({"name": "", "is_available": lambda: True, "from_feature_table": len, "dtypes": {}}))
    with pytest.raises(TypeError):
        backends.register(_obj({"name": "x", "is_available": True, "from_feature_table": len, "dtypes": {}}))
    with pytest.raises(TypeError):
        backends.register(_obj({"name": "x", "is_available": lambda: True, "from_feature_table": len, "dtypes": []}))


def test_unregister():
    backends.register(FakeBackend())
    backends.unregister("fake")
    assert "fake" not in backends.available()
    with pytest.raises(KeyError):
        backends.unregister("fake")


def test_unknown_backend():
    with pytest.raises(KeyError, match="nope"):
        _registry.get_backend("nope")


def test_unavailable_backend_raises_backend_unavailable():
    backends.register(FakeBackend(ok=False))
    assert backends.available()["fake"] == "not installed"
    with pytest.raises(BackendUnavailable, match="'fake' backend is unavailable \\(not installed\\)") as info:
        _registry.get_backend("fake")
    err = info.value
    assert isinstance(err, KapipyError)
    assert isinstance(err, ImportError)
    assert isinstance(err, ValueError)
    assert (err.backend, err.reason) == ("fake", "not installed")


def test_status_and_hint_are_used():
    fake = FakeBackend(ok=False)
    fake.status = lambda: "broken: boom"
    fake.install_hint = "Reinstall it."
    fake.error = RuntimeError("boom")
    backends.register(fake)
    assert backends.available()["fake"] == "broken: boom"
    with pytest.raises(BackendUnavailable, match="broken: boom.*Reinstall it") as info:
        _registry.get_backend("fake")
    assert info.value.__cause__ is fake.error


def test_inbound_order_builtins_first_then_priority_then_registration():
    backends.register(FakeBackend("late", inbound=True))
    backends.register(FakeBackend("later", inbound=True))
    backends.register(FakeBackend("early", inbound=True), priority=5)
    backends.register(FakeBackend("output_only"))
    names = [b.name for b in _registry.inbound_backends()]
    assert names == ["early", "geopandas", "arcgis", "late", "later"]


def test_builtin_availability_is_checked_once(monkeypatch):
    import importlib.util

    from kapipy.backends._pandas import _Status

    calls = []
    real = importlib.util.find_spec
    monkeypatch.setattr(importlib.util, "find_spec", lambda name: calls.append(name) or real(name))
    status = _Status("not_a_real_module_kapipy")
    assert status() == "not installed"
    assert status() == "not installed"
    assert calls == ["not_a_real_module_kapipy"]


def test_builtin_broken_import_is_reported(monkeypatch):
    from kapipy.backends._geopandas import GeopandasBackend

    backend = GeopandasBackend()
    monkeypatch.setattr(backend._status, "_module", "kapipy._a_broken_module_for_tests")
    monkeypatch.setattr("importlib.util.find_spec", lambda name: object())
    status = backend.status()
    assert status.startswith("broken: ModuleNotFoundError")
    assert isinstance(backend.error, ImportError)
    backends.register(backend, replace=True)
    with pytest.raises(BackendUnavailable, match="kapipy\\[geopandas\\]"):
        _registry.get_backend("geopandas")


def test_import_kapipy_checks_no_backend():
    code = (
        "import sys, kapipy, kapipy.gis, kapipy.backends, kapipy.wfs_response;"
        "print('geopandas' in sys.modules, 'arcgis' in sys.modules)"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.split() == ["False", "False"]


def test_gdf_without_geopandas_still_raises_value_error(monkeypatch):
    from kapipy.wfs_response import WFSResponse

    backend = _registry._registry["geopandas"].backend
    monkeypatch.setattr(backend._status, "_status", "not installed")
    response = WFSResponse({"type": "FeatureCollection", "features": []}, None)
    with pytest.raises(ValueError, match="'geopandas' backend is unavailable") as info:
        response.gdf
    assert isinstance(info.value, (BackendUnavailable, ImportError))
