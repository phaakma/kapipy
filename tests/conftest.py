"""Shared pytest configuration for kapipy.

Live tests (marked ``live``) call the real Koordinates API. They are skipped
unless ``--run-live`` is passed; once opted in, a missing API key fails them.
"""

import os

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


def pytest_collection_modifyitems(config, items):
    if config.getoption("--run-live"):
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
