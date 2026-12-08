"""
The single HTTP component: one lazily created `httpx.Client` per `GISK`.

Internal module (ADR 0003). Callers receive the session instead of the API key.
"""

from __future__ import annotations

import contextlib
import logging
import random
import time
from typing import Callable, Iterator
from urllib.parse import urlsplit

import httpx

from .__version__ import __version__
from .custom_errors import (
    HTTPError,
    RateLimited,
    TransportError,
    _error_for_response,
)

logger = logging.getLogger(__name__)

DEFAULT_TIMEOUT = httpx.Timeout(connect=15, read=90, write=30, pool=10)
USER_AGENT = f"kapipy/{__version__} httpx/{httpx.__version__}"

_DEFAULT_PORTS = {"http": 80, "https": 443}

DEFAULT_MAX_RETRIES = 3
# Backoff before retry n (0-based) is min(_BACKOFF_CAP, _BACKOFF_BASE * 2**n)
# plus up to _BACKOFF_BASE seconds of random jitter.
_BACKOFF_BASE = 1.0
_BACKOFF_CAP = 30.0
# A Retry-After longer than this raises RateLimited instead of waiting.
RETRY_AFTER_CAP = 60.0
_RETRY_STATUSES = frozenset({429, 502, 503, 504})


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
        max_retries: int = DEFAULT_MAX_RETRIES,
        sleep: Callable[[float], None] = time.sleep,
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
            max_retries (int, optional): How many times an idempotent read is
                retried after a network error, a timeout, or a 429, 502, 503
                or 504 response. Defaults to 3; 0 turns retries off.
            sleep (callable, optional): The function used to wait between
                attempts. Tests pass a fake to avoid real waits.
        """
        if max_retries < 0:
            raise ValueError("max_retries must be 0 or more.")
        self.max_retries = max_retries
        self._sleep = sleep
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

    def request(
        self, method: str, url: str, *, retry: bool | None = None, **kwargs
    ) -> httpx.Response:
        """
        Send a request and return the response.

        Parameters:
            method (str): The HTTP method.
            url (str): The URL.
            retry (bool, optional): Whether the request is an idempotent read
                that may be retried. Defaults to True for GET and False for
                every other method. Pass True for a WFS GetFeature POST; never
                for a request that creates something, such as an export.
            **kwargs: Passed to `httpx.Client.request`.

        Returns:
            httpx.Response: A response with a status below 400.

        Raises:
            HTTPError: The subclass matching the error status.
            RateLimited: On a 429 whose Retry-After exceeds 60 s, at once.
            TransportError: If no response was received.
        """

        def attempt() -> httpx.Response:
            logger.debug(f"{method} {url}")
            try:
                response = self.client.request(method, url, **kwargs)
            except httpx.TransportError as exc:
                raise self._transport_error(exc, url) from exc
            self._raise_for_status(response)
            return response

        return self._with_retries(attempt, self._should_retry(method, retry))

    @contextlib.contextmanager
    def stream(
        self, method: str, url: str, *, retry: bool | None = None, **kwargs
    ) -> Iterator[httpx.Response]:
        """
        Send a request and yield the streamed response.

        Retries (as for `request`) cover only getting the response; an error
        while reading the body is raised to the caller as `TransportError`.
        Raises the same errors as `request`.
        """

        def attempt() -> contextlib.AbstractContextManager:
            logger.debug(f"{method} {url} (streamed)")
            cm = self.client.stream(method, url, **kwargs)
            try:
                response = cm.__enter__()
            except httpx.TransportError as exc:
                raise self._transport_error(exc, url) from exc
            try:
                if response.is_error:
                    response.read()
                self._raise_for_status(response)
            except BaseException as exc:
                cm.__exit__(type(exc), exc, exc.__traceback__)
                if isinstance(exc, httpx.TransportError):
                    raise self._transport_error(exc, url) from exc
                raise
            return cm, response

        cm, response = self._with_retries(attempt, self._should_retry(method, retry))
        try:
            yield response
        except httpx.TransportError as exc:
            cm.__exit__(type(exc), exc, exc.__traceback__)
            raise self._transport_error(exc, url) from exc
        except BaseException as exc:
            if not cm.__exit__(type(exc), exc, exc.__traceback__):
                raise
        else:
            cm.__exit__(None, None, None)

    @staticmethod
    def _should_retry(method: str, retry: bool | None) -> bool:
        return method.upper() == "GET" if retry is None else retry

    def _with_retries(self, attempt: Callable, retry: bool):
        """Call `attempt` until it succeeds, or until retries are used up."""

        retries = self.max_retries if retry else 0
        n = 0
        while True:
            try:
                return attempt()
            except HTTPError as exc:
                if not self._is_retryable(exc) or n >= retries:
                    raise
                delay = self._delay(n, exc)
                logger.warning(
                    f"Retrying in {delay:.1f} s (attempt {n + 2} of {retries + 1}): {exc.message}"
                )
                self._sleep(delay)
                n += 1

    @staticmethod
    def _is_retryable(exc: HTTPError) -> bool:
        return isinstance(exc, TransportError) or exc.status in _RETRY_STATUSES

    @staticmethod
    def _delay(n: int, exc: HTTPError) -> float:
        """Seconds to wait before retry `n`: Retry-After if given, else backoff."""

        retry_after = getattr(exc, "retry_after", None)
        if retry_after is not None:
            if retry_after > RETRY_AFTER_CAP:
                if isinstance(exc, RateLimited):
                    raise exc
                raise RateLimited(
                    exc.message,
                    retry_after=retry_after,
                    status=exc.status,
                    url=exc.url,
                    body=exc.body,
                ) from exc
            return max(0.0, retry_after)
        return min(_BACKOFF_CAP, _BACKOFF_BASE * 2**n) + random.uniform(0, _BACKOFF_BASE)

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
