"""Tests for query correctness (findings 5, 6, 18).

The WFS endpoint is faked with respx on a non-LINZ portal.
"""

import json
from urllib.parse import parse_qs

import httpx
import pytest
import respx
from dacite import from_dict

from kapipy.gis import GISK
from kapipy.table_item import TableItem
from kapipy.vector_item import VectorItem
from kapipy.wfs_utils import download_wfs_data
from sample_api_data import LAYER_JSON, TABLE_JSON

PORTAL = "https://example.test/"
WFS_URL = f"{PORTAL}services;key=dummy-key/wfs/"


def feature(i):
    return {"type": "Feature", "id": i, "geometry": None, "properties": {"id": i}}


def page(features):
    return {
        "type": "FeatureCollection",
        "features": features,
        "totalFeatures": 99,
        "numberMatched": 99,
        "numberReturned": len(features),
    }


class RecordingAudit:
    enabled = True

    def __init__(self):
        self.records = []

    def add_request_record(self, **kwargs):
        self.records.append(kwargs)


def make_item(data_class, data):
    item = from_dict(data_class=data_class, data=data)
    gisk = GISK(url=PORTAL, api_key="dummy-key")
    item.attach_resources(session=gisk.session, audit=RecordingAudit(), content=None)
    item._supports_wfs = True
    item._supports_changesets = True
    return item


def form(request):
    return {k: v[0] for k, v in parse_qs(request.content.decode()).items()}


@pytest.fixture
def wfs():
    with respx.mock(assert_all_called=False) as router:
        router.wfs = router.post(url__startswith=PORTAL).mock(
            return_value=httpx.Response(200, json=page([feature(1)]))
        )
        yield router


@pytest.mark.parametrize("data_class, data", [(VectorItem, LAYER_JSON), (TableItem, TABLE_JSON)])
def test_viewparams_sent_when_to_time_given(wfs, data_class, data):
    """Finding 5: an explicit to_time still sends viewparams with both bounds."""
    item = make_item(data_class, data)

    item.query(from_time="2026-01-01T00:00:00", to_time="2026-02-01T00:00:00")

    params = form(wfs.wfs.calls.last.request)
    assert params["typeNames"].endswith("-changeset")
    assert params["viewparams"] == "from:2026-01-01T00:00:00;to:2026-02-01T00:00:00"


@pytest.mark.parametrize("data_class, data", [(VectorItem, LAYER_JSON), (TableItem, TABLE_JSON)])
def test_audit_records_total_features(wfs, data_class, data):
    """Finding 6: the audit record carries the downloaded feature count."""
    item = make_item(data_class, data)

    item.query()

    assert item._audit.records[-1]["total_features"] == 1


@pytest.mark.parametrize("cache_mode", ["MEMORY", "DISK"])
def test_last_page_trimmed_to_result_record_count(cache_mode, tmp_path):
    """Finding 18: a full last page never pushes the result past result_record_count."""
    with respx.mock() as router:
        router.post(WFS_URL).mock(
            side_effect=[
                httpx.Response(200, json=page([feature(1), feature(2)])),
                httpx.Response(200, json=page([feature(3), feature(4)])),
            ]
        )
        result = download_wfs_data(
            url=WFS_URL,
            typeNames="layer-1",
            session=GISK(url=PORTAL, api_key="dummy-key").session,
            result_record_count=3,
            page_count=2,
            cache_mode=cache_mode,
            temp_file_path=str(tmp_path / "out.geojson"),
        )

    response = result["response"]
    if cache_mode == "DISK":
        with open(response["file_path"], encoding="utf-8") as f:
            features = json.load(f)["features"]
    else:
        features = response["geojson"]["features"]
    assert [f["id"] for f in features] == [1, 2, 3]
    assert response["totalFeatures"] == 3
