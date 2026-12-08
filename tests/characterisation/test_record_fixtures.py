"""Records the LINZ fixtures the characterisation tests replay (live).

To rewrite the committed fixtures in ``tests/fixtures/linz/``::

    uv run pytest tests/characterisation/test_record_fixtures.py --run-live --record-fixtures

Without ``--record-fixtures`` the recorder writes to a temp dir, so the nightly
live job checks that recording still works without touching committed files.

A re-recorded fixture is a deliberate behaviour change for the tests that pin
it: update the pinned values in the same PR and name them in its description.
"""

import json

import httpx
import pytest

from kapipy.gis import GISK
from linz_fixtures import (
    FEATURES_PER_FIXTURE,
    FIXTURE_DIR,
    ITEMS,
    cassette_from_calls,
    fixture_path,
)

pytestmark = pytest.mark.live


@pytest.mark.parametrize("item_id", list(ITEMS))
def test_record_fixture(item_id, linz_api_key, request, tmp_path):
    directory = FIXTURE_DIR if request.config.getoption("--record-fixtures") else tmp_path
    gis = GISK(name="linz", api_key=linz_api_key)

    calls = []
    send = httpx.Client.send

    def recording_send(client, http_request, **kwargs):
        response = send(client, http_request, **kwargs)
        calls.append((http_request, response))
        return response

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(httpx.Client, "send", recording_send)
        item = gis.content.get(item_id)
        # One page of a few features, with kapipy's own request parameters.
        item.query(result_record_count=FEATURES_PER_FIXTURE, page_count=FEATURES_PER_FIXTURE)
        cassette = cassette_from_calls(item_id, calls, linz_api_key)

    posts = [x for x in cassette["exchanges"] if x["method"] == "POST"]
    assert len(posts) == 1, "expected one WFS page"
    assert len(posts[0]["json"]["features"]) == FEATURES_PER_FIXTURE

    text = json.dumps(cassette, indent=1, ensure_ascii=False) + "\n"
    assert linz_api_key not in text

    directory.mkdir(parents=True, exist_ok=True)
    fixture_path(item_id, directory).write_text(text, encoding="utf-8")
