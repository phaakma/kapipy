"""Tests for kapipy.session_manager: the one HTTP client, errors, auth and lifecycle (B20)."""

import logging

import httpx
import pytest
import respx

from kapipy import custom_errors as ce
from kapipy.gis import GISK
from kapipy.session_manager import USER_AGENT, SessionManager

PORTAL = "https://example.test/"
API_URL = f"{PORTAL}services/api/v1.x/"
URL = f"{API_URL}data/"
S3_URL = "https://bucket.s3.amazonaws.example/export.zip?X-Amz-Signature=abc"


def make_session(handler=None, **kwargs) -> SessionManager:
    transport = httpx.MockTransport(handler) if handler else None
    # These tests check error mapping; retries are covered in test_retry_downloads.
    kwargs.setdefault("max_retries", 0)
    return SessionManager(
        api_key="dummy-key",
        api_url=API_URL,
        service_url=f"{PORTAL}services/",
        wfs_url=f"{PORTAL}services/wfs/",
        transport=transport,
        **kwargs,
    )


def recording(handler):
    seen = []

    def wrapped(request):
        seen.append(request)
        return handler(request)

    wrapped.seen = seen
    return wrapped


# --- errors ------------------------------------------------------------------


@pytest.mark.parametrize("method", ["get", "post"])
@respx.mock
def test_400_raises_bad_request(method):
    """Finding 1: a 400 response raises BadRequest, not NameError (respx still works)."""
    getattr(respx, method)(URL).mock(return_value=httpx.Response(400, text="bad filter"))

    with pytest.raises(ce.BadRequest, match="bad filter"):
        getattr(make_session(), method)(URL)


@pytest.mark.parametrize("method", ["get", "post"])
@respx.mock
def test_network_error_raises_server_error(method):
    """Finding 1: a network error raises ServerError (now its TransportError subclass)."""
    getattr(respx, method)(URL).mock(side_effect=httpx.ConnectError)

    with pytest.raises(ce.TransportError) as excinfo:
        getattr(make_session(), method)(URL)
    assert isinstance(excinfo.value, ce.ServerError)
    assert excinfo.value.status is None


@pytest.mark.parametrize(
    "status, error",
    [
        (400, ce.BadRequest),
        (401, ce.Unauthorized),
        (403, ce.Unauthorized),
        (404, ce.NotFound),
        (429, ce.RateLimited),
        (500, ce.ServerError),
        (502, ce.ServerError),
        (503, ce.ServerError),
        (418, ce.ServerError),
    ],
)
def test_status_mapping(status, error):
    session = make_session(lambda r: httpx.Response(status, text="x" * 2000))

    with pytest.raises(error) as excinfo:
        session.get(URL, params={"q": "1"})

    exc = excinfo.value
    assert type(exc) is error
    assert isinstance(exc, ce.HTTPError) and isinstance(exc, ce.KapipyError)
    assert exc.status == status
    assert exc.url == f"{URL}?q=1"
    assert exc.body == "x" * ce._BODY_EXCERPT_LENGTH
    assert "dummy-key" not in str(exc)


def test_timeout_raises_transport_error():
    def handler(request):
        raise httpx.ReadTimeout("slow", request=request)

    with pytest.raises(ce.TransportError, match="ReadTimeout"):
        make_session(handler).get(URL)


def test_rate_limited_carries_retry_after():
    session = make_session(lambda r: httpx.Response(429, headers={"Retry-After": "7"}))

    with pytest.raises(ce.RateLimited) as excinfo:
        session.get(URL)
    assert excinfo.value.retry_after == 7.0


def test_no_raw_httpx_error_escapes():
    session = make_session(lambda r: httpx.Response(500))

    with pytest.raises(ce.ServerError) as excinfo:
        session.get(URL)
    assert not isinstance(excinfo.value, httpx.HTTPError)


def test_kapipy_error_family():
    assert issubclass(ce.ExportError, ce.KapipyError)
    assert issubclass(ce.UnknownItemTypeError, ce.KapipyError)
    assert issubclass(ce.HTTPError, ce.KapipyError)
    assert issubclass(ce.TransportError, ce.ServerError)
    assert issubclass(ce.RateLimited, ce.HTTPError)
    assert not issubclass(ce.RateLimited, ce.ServerError)
    # Message-only construction, as existing call sites use it, still works.
    assert str(ce.BadRequest("plain")) == "plain"


# --- auth ----------------------------------------------------------------------


def test_key_and_user_agent_sent_to_portal():
    handler = recording(lambda r: httpx.Response(200, json={}))
    make_session(handler).get(URL)

    (request,) = handler.seen
    assert request.headers["Authorization"] == "key dummy-key"
    assert request.headers["User-Agent"] == USER_AGENT
    assert USER_AGENT.startswith("kapipy/") and " httpx/" in USER_AGENT


@pytest.mark.parametrize(
    "url",
    [
        S3_URL,
        "https://data.linz.govt.nz/services/api/v1.x/data/",  # another portal
        "http://example.test/services/api/v1.x/data/",  # same host, other scheme
        "https://example.test:8443/services/api/v1.x/data/",  # same host, other port
        "https://example.test.evil.example/",  # host prefix
    ],
)
def test_no_key_to_another_origin(url):
    """The session's auth adds the key only for the portal's own origin."""
    handler = recording(lambda r: httpx.Response(200, json={}))
    make_session(handler).get(url)

    (request,) = handler.seen
    assert "Authorization" not in request.headers


def test_portal_origin_match_ignores_case_and_default_port():
    handler = recording(lambda r: httpx.Response(200, json={}))
    make_session(handler).get("https://EXAMPLE.test:443/services/api/v1.x/data/")

    assert handler.seen[0].headers["Authorization"] == "key dummy-key"


def test_no_key_reaches_s3_style_redirect():
    """A download redirected from the portal to S3 carries no key to S3."""

    def handler(request):
        if request.url.host == "example.test":
            return httpx.Response(302, headers={"Location": S3_URL})
        return httpx.Response(200, content=b"zip bytes")

    handler = recording(handler)
    session = make_session(handler)
    with session.stream("GET", f"{API_URL}exports/1/download/", follow_redirects=True) as r:
        assert r.read() == b"zip bytes"
        assert str(r.url) == S3_URL

    portal_request, s3_request = handler.seen
    assert portal_request.headers["Authorization"] == "key dummy-key"
    assert s3_request.url.host == "bucket.s3.amazonaws.example"
    assert "Authorization" not in s3_request.headers
    assert all("dummy-key" not in v for v in s3_request.headers.values())


def test_stream_error_maps_status():
    session = make_session(lambda r: httpx.Response(404, text="gone"))

    with pytest.raises(ce.NotFound, match="gone"):
        with session.stream("GET", URL):
            pass


# --- lifecycle and configuration -----------------------------------------------


def test_one_client_created_lazily_and_reused():
    session = make_session(lambda r: httpx.Response(200, json={}))
    assert session._client is None

    session.get(URL)
    client = session.client
    session.get(URL)
    assert session.client is client


def test_close_and_reopen():
    session = make_session(lambda r: httpx.Response(200, json={}))
    session.get(URL)
    client = session.client

    session.close()
    assert client.is_closed
    session.get(URL)
    assert session.client is not client


def test_default_and_custom_timeout():
    assert make_session().client.timeout == httpx.Timeout(connect=15, read=90, write=30, pool=10)
    assert make_session(timeout=5).client.timeout == httpx.Timeout(5)


def test_gisk_passes_timeout_and_transport():
    handler = recording(lambda r: httpx.Response(200, json={"ok": True}))
    gis = GISK(url=PORTAL, api_key="dummy-key", timeout=12, transport=httpx.MockTransport(handler))

    assert gis.session.get(URL) == {"ok": True}
    assert gis.session.client.timeout == httpx.Timeout(12)


def test_gisk_context_manager_closes_client():
    handler = recording(lambda r: httpx.Response(200, json={}))
    with GISK(url=PORTAL, api_key="dummy-key", transport=httpx.MockTransport(handler)) as gis:
        gis.session.get(URL)
        client = gis.session.client
    assert client.is_closed


def test_gisk_close():
    gis = GISK(url=PORTAL, api_key="dummy-key", transport=httpx.MockTransport(lambda r: httpx.Response(200, json={})))
    gis.session.get(URL)
    client = gis.session.client
    gis.close()
    assert client.is_closed


def test_gisk_transport_is_keyword_only():
    with pytest.raises(TypeError):
        GISK(None, PORTAL, "dummy-key", "v1.x", 5)


# --- logging -------------------------------------------------------------------


def test_httpx_logger_level_left_alone():
    """kapipy no longer sets the httpx logger level globally."""
    import subprocess
    import sys

    code = "import logging, kapipy.gis, kapipy.session_manager; print(logging.getLogger('httpx').level)"
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == str(logging.NOTSET)


def test_requests_logged_at_debug_without_key(caplog):
    session = make_session(lambda r: httpx.Response(200, json={}))
    with caplog.at_level(logging.DEBUG, logger="kapipy.session_manager"):
        session.get(URL)

    records = [r for r in caplog.records if r.name == "kapipy.session_manager"]
    assert any(r.levelno == logging.DEBUG and URL in r.getMessage() for r in records)
    assert all("dummy-key" not in r.getMessage() for r in records)
