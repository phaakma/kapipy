"""The deprecation helper, the Deprecations page anchors (013 D4) and GISK.get (B20)."""

import os
import re
from pathlib import Path

import httpx
import pytest

from kapipy._deprecation import DEPRECATIONS, DOCS_URL, MESSAGE_TEMPLATE
from kapipy.gis import GISK

DEPRECATIONS_PAGE = Path(__file__).parents[1] / "docs" / "deprecations.md"


def page_anchors() -> set[str]:
    return set(re.findall(r'id="([^"]+)"', DEPRECATIONS_PAGE.read_text(encoding="utf-8")))


@pytest.mark.parametrize("anchor", sorted(DEPRECATIONS))
def test_every_helper_anchor_is_on_the_deprecations_page(anchor):
    assert anchor in page_anchors()


def test_registry_keys_match_anchors():
    assert all(key == d.anchor for key, d in DEPRECATIONS.items())


def test_message_template():
    message = DEPRECATIONS["gisk-get"].message
    assert message == (
        "`GISK.get` is deprecated since 0.5.0 and will be removed in 1.0.0; "
        f"use `GISK.content` instead. See {DOCS_URL}/deprecations/#gisk-get"
    )
    assert "{" in MESSAGE_TEMPLATE  # one template, filled by the helper


def test_gisk_get_warns_and_delegates_to_the_session():
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={"ok": True})

    gis = GISK(url="https://example.test/", api_key="dummy-key", transport=httpx.MockTransport(handler))
    url = "https://example.test/services/api/v1.x/data/"

    with pytest.warns(DeprecationWarning, match=r"`GISK.get` is deprecated.*#gisk-get") as record:
        assert gis.get(url, params={"id": "1"}) == {"ok": True}

    # normcase: the drive letter can differ in case on Windows (c: vs C:).
    assert os.path.normcase(record[0].filename) == os.path.normcase(__file__)  # attributed to the caller
    (request,) = seen
    assert request.headers["Authorization"] == "key dummy-key"
    assert request.url.params["id"] == "1"


def test_no_internal_code_calls_gisk_get():
    src = Path(__file__).parents[1] / "src" / "kapipy"
    offenders = [
        p.name
        for p in src.glob("*.py")
        if re.search(r"\b(gis|gisk|self\._gis)\.get\(", p.read_text(encoding="utf-8"))
    ]
    assert offenders == []


@pytest.mark.parametrize("flag", ["has_arcgis", "has_geopandas"])
def test_old_availability_flags_warn(flag):
    import kapipy.gis as gis

    with pytest.warns(DeprecationWarning, match=rf"`kapipy.gis.{flag}` is deprecated.*#{flag.replace('_', '-')}") as record:
        value = getattr(gis, flag)
    assert isinstance(value, bool)
    assert os.path.normcase(record[0].filename) == os.path.normcase(__file__)


def test_from_import_of_an_old_flag_warns():
    with pytest.warns(DeprecationWarning, match="has_geopandas"):
        from kapipy.gis import has_geopandas  # noqa: F401
