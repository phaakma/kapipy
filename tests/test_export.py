"""Unit tests for kapipy.export, with HTTP faked by httpx.MockTransport."""

import json
from datetime import datetime

import httpx
import pytest

from kapipy.custom_errors import ExportError, ServerError
from kapipy.export import request_export, validate_export_params
from kapipy.session_manager import SessionManager

API_URL = "https://example.com/api/"


def make_session(handler) -> SessionManager:
    return SessionManager(
        api_key="TEST_KEY",
        api_url=API_URL,
        service_url="https://example.com/",
        wfs_url="https://example.com/wfs/",
        transport=httpx.MockTransport(handler),
    )


def answer(status, **kwargs):
    """A handler that records each request and returns one fixed response."""

    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(status, **kwargs)

    handler.seen = seen
    return handler


@pytest.fixture
def args():
    return dict(id="123", data_type="layer", kind="shp", export_format="zip")


@pytest.fixture
def sample_geometry():
    return {
        "type": "Polygon",
        "coordinates": [
            [
                [175.0, -37.0],
                [176.0, -37.0],
                [176.0, -38.0],
                [175.0, -38.0],
                [175.0, -37.0],
            ]
        ],
    }


# ------------------------------------------------------------------------------
# validate_export_params
# ------------------------------------------------------------------------------


def test_validate_export_params_success(args, sample_geometry):
    """Returns True when validation succeeds, sending the key and the extent."""
    handler = answer(200, json={"items": [{"is_valid": True}]})

    result = validate_export_params(
        make_session(handler), **args, crs="EPSG:4326", filter_geometry=sample_geometry
    )

    assert result is True
    (request,) = handler.seen
    assert str(request.url) == f"{API_URL}exports/validate/"
    assert json.loads(request.content)["extent"] == sample_geometry
    assert request.headers["Authorization"] == "key TEST_KEY"


def test_validate_export_params_invalid(args):
    """Raises ValueError when the response marks an item invalid."""
    handler = answer(200, json={"items": [{"is_valid": False, "invalid_reasons": ["bad"]}]})

    with pytest.raises(ValueError, match="An error occurred"):
        validate_export_params(make_session(handler), **args)


def test_validate_export_params_json_parse_error(args):
    """Raises ValueError if the response is not JSON."""
    handler = answer(200, text="not json")

    with pytest.raises(ValueError, match="Error parsing JSON"):
        validate_export_params(make_session(handler), **args)


def test_validate_export_params_4xx_is_value_error(args):
    """A 4xx stays a ValueError (ticket 005: validation failures stay ValueError)."""
    handler = answer(400, text="Bad extent")

    with pytest.raises(ValueError, match="Bad request \\(400\\).*Bad extent"):
        validate_export_params(make_session(handler), **args)


def test_validate_export_params_5xx_is_server_error(args):
    """A 5xx raises ServerError, not a raw httpx.HTTPStatusError."""
    handler = answer(500, text="boom")

    with pytest.raises(ServerError) as excinfo:
        validate_export_params(make_session(handler), **args)
    assert excinfo.value.status == 500


def test_validate_export_params_invalid_data_type(args):
    """Raises ValueError when data_type is unsupported."""
    args["data_type"] = "raster"
    with pytest.raises(ValueError, match="Unsupported or not implemented data type"):
        validate_export_params(make_session(answer(200)), **args)


# ------------------------------------------------------------------------------
# request_export
# ------------------------------------------------------------------------------


def test_request_export_success(args):
    """Returns a well-formed dict, with no Authorization in the recorded headers."""
    handler = answer(201, json={"id": 999, "state": "processing"})

    result = request_export(make_session(handler), **args, crs="EPSG:4326")

    assert result["request_method"] == "POST"
    assert result["request_url"] == f"{API_URL}exports/"
    assert result["response"]["id"] == 999
    assert isinstance(result["request_time"], datetime)
    assert result["request_headers"] == {}
    assert len(handler.seen) == 1


def test_request_export_json_parse_error(args):
    """Raises ExportError if the response is not JSON."""
    with pytest.raises(ExportError, match="Error parsing JSON"):
        request_export(make_session(answer(200, text="invalid json")), **args)


def test_request_export_http_error(args):
    """An error status raises ExportError, chained to the ServerError."""
    with pytest.raises(ExportError, match="Failed export request.*503") as excinfo:
        request_export(make_session(answer(503)), **args)
    assert isinstance(excinfo.value.__cause__, ServerError)


def test_request_export_network_error(args):
    """A network error also raises ExportError."""

    def handler(request):
        raise httpx.ConnectError("down", request=request)

    with pytest.raises(ExportError):
        request_export(make_session(handler), **args)


def test_request_export_invalid_data_type(args):
    """Raises ValueError when data_type is unsupported."""
    args["data_type"] = "raster"
    with pytest.raises(ValueError, match="Unsupported or not implemented data type"):
        request_export(make_session(answer(201)), **args)
