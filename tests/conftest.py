"""Shared pytest configuration for kapipy.

Live tests (marked ``live``) call the real Koordinates API. They are skipped
unless ``--run-live`` is passed; once opted in, a missing API key fails them.

Every other test runs with network access blocked by pytest-socket, so a test
that forgets to fake HTTP fails instead of calling the real API. Live tests get
the network back. Envs without pytest-socket (the arcpy gate's Pro clone) run
without the block. Pass ``--force-enable-socket`` to lift it for one run.
"""

import os
import subprocess
import sys

import pytest

try:
    from dotenv import load_dotenv
except ImportError:  # python-dotenv is a dev dependency; not every env has it
    load_dotenv = None

if load_dotenv is not None:
    # override=True: a stale key in the shell must not win over the one in .env.
    load_dotenv(override=True)


def pytest_addoption(parser):
    parser.addoption(
        "--run-live",
        action="store_true",
        default=False,
        help="Run tests marked 'live', which call the real Koordinates API.",
    )
    parser.addoption(
        "--record-fixtures",
        action="store_true",
        default=False,
        help=(
            "With --run-live: rewrite the recorded LINZ fixtures in "
            "tests/fixtures/linz/. Without it, the recorder writes to a temp dir."
        ),
    )


def _has_pytest_socket(config):
    return config.pluginmanager.hasplugin("socket")


@pytest.hookimpl(tryfirst=True)
def pytest_configure(config):
    # Same as passing --disable-socket, but set here rather than in pytest.ini
    # addopts, so that envs without pytest-socket can still run the suite.
    # It must run before pytest-socket's own pytest_configure reads the option.
    if _has_pytest_socket(config):
        config.option.disable_socket = True


def pytest_collection_modifyitems(config, items):
    if config.getoption("--run-live"):
        if _has_pytest_socket(config):
            enable_socket = pytest.mark.enable_socket
            for item in items:
                if "live" in item.keywords:
                    item.add_marker(enable_socket)
        return
    skip_live = pytest.mark.skip(reason="live test: pass --run-live to run it")
    for item in items:
        if "live" in item.keywords:
            item.add_marker(skip_live)


@pytest.fixture
def linz_api_key():
    """The LINZ API key for live tests. Fails the test if it is not set."""
    api_key = os.getenv("LINZ_API_KEY")
    if not api_key:
        pytest.fail("LINZ_API_KEY must be set (in .env or the environment) to run live tests.")
    return api_key


@pytest.fixture
def run_python():
    """
    Run ``code`` in a fresh interpreter (``sys.executable -c code``).

    The child gets ``os.environ`` explicitly. Without ``env=``, Windows hands it
    the native process environment, and the first arcpy geoprocessing call
    rewrites that behind ``os.environ``: it sets PYTHONHOME and puts the env's
    site-packages ahead of PYTHONPATH. In the arcpy gate the child would then
    import the env's installed kapipy instead of this checkout's ``src``.
    """

    def run(code, **kwargs):
        return subprocess.run([sys.executable, "-c", code], env=dict(os.environ), **kwargs)

    return run


# --- backends -----------------------------------------------------------------


def _backend_available(name: str) -> bool:
    from kapipy.backends import _registry

    if name in _registry._registry:
        return _registry._registry[name].backend.is_available()
    raise ValueError(f"Unknown backend {name!r} in a test marker.")


def pytest_runtest_setup(item):
    for marker in item.iter_markers(name="backend"):
        (name,) = marker.args
        if not _backend_available(name):
            pytest.skip(f"the {name!r} backend is not available")


@pytest.fixture
def backend(request):
    """
    The named backend, or a skip if it is unavailable.

    Name it with ``@pytest.mark.parametrize("backend", [...], indirect=True)``
    or with a ``@pytest.mark.backend(name)`` marker. A marker alone is enough
    to skip a test that does not need the backend object.
    """
    name = getattr(request, "param", None)
    if name is None:
        marker = request.node.get_closest_marker("backend")
        if marker is None:
            raise ValueError("The backend fixture needs a parameter or a backend marker.")
        (name,) = marker.args
    if not _backend_available(name):
        pytest.skip(f"the {name!r} backend is not available")
    from kapipy.backends._registry import get_backend

    return get_backend(name)
