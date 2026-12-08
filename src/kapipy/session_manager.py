"""
The single HTTP component: one lazily created `httpx.Client` per `GISK`.

Internal module (ADR 0003). Callers receive the session instead of the API key.
"""

from __future__ import annotations

import contextlib
import logging
from typing import Iterator
from urllib.parse import urlsplit

import httpx

from .__version__ import __version__
from .custom_errors import TransportError, _error_for_response

logger = logging.getLogger(__name__)

DEFAULT_TIMEOUT = httpx.Timeout(connect=15, read=90, write=30, pool=10)
USER_AGENT = f"kapipy/{__version__} httpx/{httpx.__version__}"

_DEFAULT_PORTS = {"http": 80, "https": 443}


def _origin(scheme: str, host: str, port: int | None) -> tuple[str, str, int | None]:
    scheme = scheme.lower()
    return scheme, host.lower(), port or _DEFAULT_PORTS.get(scheme)


class PortalKeyAuth(httpx.Auth):
    """
    Adds `Authorization: key …` only to requests for the portal's own origin.

    Defence in depth (finding 43): a URL on another host, such as an S3
    download or another portal, never receives the key. httpx also strips the
    header when it follows a redirect to another host.
    """

    def __init__(self, api_key: str, portal_url: str) -> None:
        self._header = f"key {api_key}"
        parts = urlsplit(portal_url)
        self._origin = _origin(parts.scheme, parts.hostname or "", parts.port)

    def auth_flow(self, request: httpx.Request):
        url = request.url
        if _origin(url.scheme, url.host, url.port) == self._origin:
            request.headers["Authorization"] = self._header
        yield request


class SessionManager:
    """
    Manages the HTTP client and authentication for requests to a Koordinates portal.

    Holds one `httpx.Client`, created on first use and closed by `close()`.
    Error responses raise the matching `kapipy.custom_errors.HTTPError`
    subclass; a raw `httpx.HTTPStatusError` never reaches callers.
    """

    def __init__(
        self,
        api_key: str,
        api_url: str,
        service_url: str,
        wfs_url: str,
        *,
        timeout: httpx.Timeout | float | None = None,
        transport: httpx.BaseTransport | None = None,
    ):
        """
        Initializes the SessionManager with API credentials and endpoint URLs.

        Parameters:
            api_key (str): The API key for authentication.
            api_url (str): The base URL for the API.
            service_url (str): The base URL for service endpoints.
            wfs_url (str): The base URL for WFS endpoints.
            timeout (httpx.Timeout | float, optional): The request timeout.
                Defaults to connect 15 s, read 90 s, write 30 s, pool 10 s.
            transport (httpx.BaseTransport, optional): A transport for the
                client, for example `httpx.MockTransport` in tests.
        """
        self.api_key = api_key
        self.api_url = api_url
        self.service_url = service_url
        self.wfs_url = wfs_url
        self.timeout = DEFAULT_TIMEOUT if timeout is None else timeout
        self._transport = transport
        self._auth = PortalKeyAuth(api_key, api_url)
        self._client: httpx.Client | None = None

    @property
    def client(self) -> httpx.Client:
        """The `httpx.Client`, created on first use (and again after `close()`)."""

        if self._client is None or self._client.is_closed:
            self._client = httpx.Client(
                auth=self._auth,
                timeout=self.timeout,
                transport=self._transport,
                headers={"User-Agent": USER_AGENT},
            )
        return self._client

    def close(self) -> None:
        """Close the HTTP client. A later request opens a new one."""

        if self._client is not None:
            self._client.close()
            self._client = None

    def request(self, method: str, url: str, **kwargs) -> httpx.Response:
        """
        Send a request and return the response.

        Parameters:
            method (str): The HTTP method.
            url (str): The URL.
            **kwargs: Passed to `httpx.Client.request`.

        Returns:
            httpx.Response: A response with a status below 400.

        Raises:
            HTTPError: The subclass matching the error status.
            TransportError: If no response was received.
        """

        logger.debug(f"{method} {url}")
        try:
            response = self.client.request(method, url, **kwargs)
        except httpx.TransportError as exc:
            raise self._transport_error(exc, url) from exc
        self._raise_for_status(response)
        return response

    @contextlib.contextmanager
    def stream(self, method: str, url: str, **kwargs) -> Iterator[httpx.Response]:
        """
        Send a request and yield the streamed response.

        Raises the same errors as `request`.
        """

        logger.debug(f"{method} {url} (streamed)")
        try:
            with self.client.stream(method, url, **kwargs) as response:
                if response.is_error:
                    response.read()
                self._raise_for_status(response)
                yield response
        except httpx.TransportError as exc:
            raise self._transport_error(exc, url) from exc

    def get(self, url: str, params: dict = None) -> dict:
        """
        Makes a GET request and returns the JSON-decoded response.

        Parameters:
            url (str): The URL to send the GET request to.
            params (dict, optional): Query parameters to include in the request.

        Returns:
            dict: The JSON-decoded response from the server.

        Raises:
            HTTPError: The subclass matching the error status.
            TransportError: If no response was received.
        """

        return self.request("GET", url, params=params).json()

    def post(self, url, data=None, json=None, **kwargs):
        """
        Makes a POST request and returns the JSON-decoded response.

        Parameters:
            url (str): The URL to send the POST request to.
            data (dict, optional): Form data to include in the request.
            json (dict, optional): JSON data to include in the request.

        Returns:
            dict: The JSON-decoded response from the server.

        Raises:
            HTTPError: The subclass matching the error status.
            TransportError: If no response was received.
        """

        return self.request("POST", url, data=data, json=json, **kwargs).json()

    @staticmethod
    def _raise_for_status(response: httpx.Response) -> None:
        if response.is_error:
            error = _error_for_response(response)
            logger.debug(f"{response.request.method} {error.url} -> {error.status}")
            raise error

    @staticmethod
    def _transport_error(exc: httpx.TransportError, url: str) -> TransportError:
        try:
            url = str(exc.request.url)
        except RuntimeError:  # the request is not set on every exception
            pass
        return TransportError(f"{type(exc).__name__} for {url}: {exc}", url=url)

    def __repr__(self):
        return (
            f"SessionManager(api_url={self.api_url!r}, service_url={self.service_url!r}, "
            f"wfs_url={self.wfs_url!r}, api_key={'***' if self.api_key else None})"
        )

    def __str__(self):
        return (
            f"SessionManager for API: {self.api_url}, Service: {self.service_url}, WFS: {self.wfs_url}"
        )
