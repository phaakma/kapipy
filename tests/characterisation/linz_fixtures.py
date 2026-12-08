"""Recorded LINZ responses and the respx harness that replays them.

Each fixture in ``tests/fixtures/linz/`` is a cassette: every HTTP exchange
kapipy made for ``gis.content.get(id).query(...)`` against the real LINZ Data
Service, trimmed to a few features. ``tests/characterisation/test_record_fixtures.py``
records them (a live test; see its docstring).

The characterisation tests replay a cassette through ``replay()``, which fakes
HTTP with respx, and then use only kapipy's public API. They must keep passing,
unchanged, through the 0.5 refactor.
"""

import json
from pathlib import Path
from urllib.parse import parse_qs

import httpx
import pytest
import respx

FIXTURE_DIR = Path(__file__).resolve().parent.parent / "fixtures" / "linz"

# Features kept per WFS response.
FEATURES_PER_FIXTURE = 5

# item id -> why it is here
ITEMS = {
    "50318": "NZ Railway Station Points: a vector layer, native EPSG:2193",
    "113761": "Suburb Locality - Population: a table",
    "50844": "24 Mile Contiguous Zone Basepoints: a vector layer, native EPSG:4326 (lat/lon axis order)",
}

REDACTED = "REDACTED"


def fixture_path(item_id: str, directory: Path = FIXTURE_DIR) -> Path:
    return directory / f"{item_id}.json"


def load_cassette(item_id: str) -> dict:
    return json.loads(fixture_path(item_id).read_text(encoding="utf-8"))


def form_of(request: httpx.Request) -> dict:
    """The form fields of a urlencoded POST, one value per field."""
    return {k: v[0] for k, v in parse_qs(request.content.decode()).items()}


def _scrub(text: str, api_key: str) -> str:
    return text.replace(api_key, REDACTED) if api_key else text


def cassette_from_calls(item_id: str, calls, api_key: str) -> dict:
    """Builds a cassette from the (request, response) pairs of a live run."""
    exchanges = []
    for request, response in calls:
        form = form_of(request) if request.method == "POST" else None
        exchanges.append(
            {
                "method": request.method,
                "url": _scrub(str(request.url), api_key),
                "form": form,
                "status": response.status_code,
                "json": response.json(),
            }
        )
    cassette = {"item_id": item_id, "description": ITEMS[item_id], "exchanges": exchanges}
    text = _scrub(json.dumps(cassette), api_key)
    return json.loads(text)


def _matches(exchange: dict, request: httpx.Request) -> bool:
    if exchange["method"] != request.method or exchange["url"] != str(request.url):
        return False
    if request.method == "POST":
        # A WFS GetFeature: the same type name gets the same recorded page,
        # whatever the filter, paging or output CRS.
        return exchange["form"]["typeNames"] == form_of(request)["typeNames"]
    return True


def replay(*item_ids: str) -> respx.MockRouter:
    """
    A respx router that answers every request from the named cassettes.

    A request no cassette recorded fails the test. Use it as a context
    manager; ``router.calls`` holds what kapipy sent.
    """
    exchanges = [x for item_id in item_ids for x in load_cassette(item_id)["exchanges"]]

    def answer(request: httpx.Request) -> httpx.Response:
        for exchange in exchanges:
            if _matches(exchange, request):
                return httpx.Response(exchange["status"], json=exchange["json"])
        raise AssertionError(f"No recorded response for {request.method} {request.url}")

    router = respx.mock(assert_all_called=False)
    router.route().mock(side_effect=answer)
    return router


def wfs_forms(router: respx.MockRouter) -> list[dict]:
    """The form of every WFS POST the router received, in order."""
    return [form_of(call.request) for call in router.calls if call.request.method == "POST"]


def _geopandas_importable():
    try:
        import geopandas  # noqa: F401
    except ImportError:
        return False
    return True


def _arcgis_importable():
    # arcgis can be installed but unusable (pandas too new): treat that as absent.
    try:
        from arcgis.features import GeoAccessor  # noqa: F401
    except ImportError:
        return False
    return True


needs_geopandas = pytest.mark.skipif(not _geopandas_importable(), reason="geopandas not installed")
needs_arcgis = pytest.mark.skipif(not _arcgis_importable(), reason="arcgis not installed or not importable")
