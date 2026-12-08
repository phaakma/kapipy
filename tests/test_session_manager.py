"""Tests for kapipy.session_manager.SessionManager error handling."""

import httpx
import pytest
import respx

from kapipy.custom_errors import BadRequest, ServerError
from kapipy.session_manager import SessionManager

URL = "https://example.test/services/api/v1.x/data/"


@pytest.fixture
def session():
    return SessionManager(
        api_key="dummy-key",
        api_url="https://example.test/services/api/v1.x/",
        service_url="https://example.test/services/",
        wfs_url="https://example.test/services/wfs/",
    )


@pytest.mark.parametrize("method", ["get", "post"])
@respx.mock
def test_400_raises_bad_request(session, method):
    """Finding 1: a 400 response raises BadRequest, not NameError."""
    getattr(respx, method)(URL).mock(return_value=httpx.Response(400, text="bad filter"))

    with pytest.raises(BadRequest, match="bad filter"):
        getattr(session, method)(URL)


@pytest.mark.parametrize("method", ["get", "post"])
@respx.mock
def test_network_error_raises_server_error(session, method):
    """Finding 1: a network error raises ServerError, not NameError."""
    getattr(respx, method)(URL).mock(side_effect=httpx.ConnectError)

    with pytest.raises(ServerError):
        getattr(session, method)(URL)
