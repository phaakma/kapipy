"""The committed LINZ fixtures must not contain an API key."""

import os
import re

import pytest

from linz_fixtures import FIXTURE_DIR, ITEMS, fixture_path, load_cassette

FIXTURES = sorted(FIXTURE_DIR.glob("*.json"))

# LINZ's metadata has URL templates such as "key=[api_token]"; a real key is
# a long run of letters and digits.
KEY_IN_URL = re.compile(r"key=[A-Za-z0-9]{16,}")


def test_every_item_has_a_fixture():
    assert sorted(FIXTURES) == sorted(fixture_path(item_id) for item_id in ITEMS)


@pytest.mark.parametrize("path", FIXTURES, ids=lambda p: p.name)
def test_fixture_has_no_key(path):
    text = path.read_text(encoding="utf-8")
    assert "Authorization" not in text
    assert not KEY_IN_URL.search(text)
    api_key = os.getenv("LINZ_API_KEY")  # set locally from .env; not in CI
    if api_key:
        assert api_key not in text


@pytest.mark.parametrize("item_id", list(ITEMS))
def test_fixture_is_trimmed(item_id):
    posts = [x for x in load_cassette(item_id)["exchanges"] if x["method"] == "POST"]
    assert [len(x["json"]["features"]) for x in posts] == [5]
