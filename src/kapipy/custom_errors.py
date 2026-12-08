"""
custom_errors.py
Custom exceptions.

Every exception kapipy raises on purpose derives from `KapipyError`. HTTP
failures raise a subclass of `HTTPError` chosen from the response status:

| Status | Exception |
|---|---|
| 400 | `BadRequest` |
| 401, 403 | `Unauthorized` |
| 404 | `NotFound` |
| 429 | `RateLimited` |
| 5xx and other error statuses | `ServerError` |
| no response (network error, timeout) | `TransportError`, a `ServerError` |

An `HTTPError` carries the status, the URL (which never contains the API key)
and a short excerpt of the response body.
"""

from __future__ import annotations

from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

_BODY_EXCERPT_LENGTH = 500


class KapipyError(Exception):
    """Base class for every exception kapipy raises on purpose."""


class HTTPError(KapipyError):
    """
    Base exception for HTTP errors.

    Attributes:
        message (str): Description of the error.
        status (int | None): The HTTP status code, or None if no response was received.
        url (str | None): The request URL. It never contains the API key.
        body (str | None): The first 500 characters of the response body.
    """

    def __init__(
        self,
        message: str,
        *,
        status: int | None = None,
        url: str | None = None,
        body: str | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status = status
        self.url = url
        self.body = body


class BadRequest(HTTPError):
    """Exception raised for HTTP 400 Bad Request errors."""


class Unauthorized(HTTPError):
    """Exception raised for HTTP 401 Unauthorized and 403 Forbidden errors."""


class NotFound(HTTPError):
    """Exception raised for HTTP 404 Not Found errors."""


class ServerError(HTTPError):
    """Exception raised for HTTP 5xx errors and other unexpected error statuses."""


class RateLimited(HTTPError):
    """
    Exception raised for HTTP 429 Too Many Requests errors.

    Attributes:
        retry_after (float | None): Seconds the server asked the client to wait,
            if it said.
    """

    def __init__(self, message: str, *, retry_after: float | None = None, **kwargs) -> None:
        super().__init__(message, **kwargs)
        self.retry_after = retry_after


class TransportError(ServerError):
    """
    Exception raised when no response was received: a network error or a timeout.

    It is a `ServerError`, so existing `except ServerError` handlers still catch it.
    """


class ExportError(KapipyError):
    """Custom exception for errors encountered during export operations."""


class UnknownItemTypeError(KapipyError):
    """
    Exception raised when an unknown item type is encountered.

    This exception is used to signal that an item kind is not supported by the client.

    Parameters:
        message (str): Description of the error.

    Attributes:
        message (str): Description of the error.
    """

    def __init__(self, message: str):
        """
        Initializes the UnknownItemTypeError with a descriptive error message.

        Parameters:
            message (str): Description of the error.
        """
        super().__init__(message)
        self.message = message

    def __str__(self) -> str:
        """
        Returns a user-friendly string representation of the error.

        Returns:
            str: The error message.
        """
        return self.message


def _parse_retry_after(value: str | None, now: datetime | None = None) -> float | None:
    """
    Return a Retry-After header as seconds to wait, else None.

    The header may give seconds or an HTTP date; a date in the past gives 0.
    """

    if value is None:
        return None
    value = value.strip()
    try:
        return max(0.0, float(value))
    except ValueError:
        pass
    try:
        when = parsedate_to_datetime(value)
    except (TypeError, ValueError, IndexError):
        return None
    if when is None:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    now = now or datetime.now(timezone.utc)
    return max(0.0, (when - now).total_seconds())


def _error_for_response(response) -> HTTPError:
    """
    Build the `HTTPError` subclass that matches an error response.

    Parameters:
        response (httpx.Response): A response with a 4xx or 5xx status.

    Returns:
        HTTPError: The exception to raise. It is not raised here.
    """

    status = response.status_code
    url = str(response.request.url)
    try:
        body = response.text[:_BODY_EXCERPT_LENGTH]
    except Exception:  # a streamed body that was not read
        body = None
    message = f"HTTP {status} for {url}"
    if body:
        message = f"{message}: {body}"
    details = {"status": status, "url": url, "body": body}

    if status == 400:
        return BadRequest(message, **details)
    if status in (401, 403):
        return Unauthorized(message, **details)
    if status == 404:
        return NotFound(message, **details)
    if status == 429:
        retry_after = _parse_retry_after(response.headers.get("Retry-After"))
        return RateLimited(message, retry_after=retry_after, **details)
    error = ServerError(message, **details)
    if status in (502, 503, 504):
        # Read by the session's retry loop, which honours it as for a 429.
        error.retry_after = _parse_retry_after(response.headers.get("Retry-After"))
    return error


class BackendUnavailable(KapipyError, ImportError, ValueError):
    """
    Raised when an output backend (such as ``geopandas``) cannot be used.

    The message names the backend, says whether it is not installed or failed
    to import (the cause is chained), and how to fix it.

    It is also an `ImportError` and a `ValueError`, so code that caught the
    errors kapipy raised before 0.5 keeps working. `ValueError` will be dropped
    from its bases in 1.0.

    Attributes:
        backend (str): The backend's name.
        reason (str): ``"not installed"`` or ``"broken: <cause>"``.
    """

    def __init__(self, backend: str, reason: str, hint: str | None = None) -> None:
        message = f"The {backend!r} backend is unavailable ({reason})."
        if hint:
            message = f"{message} {hint}"
        super().__init__(message)
        self.backend = backend
        self.reason = reason
