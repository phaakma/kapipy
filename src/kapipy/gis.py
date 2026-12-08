# gis.py
"""
GISK module for connecting to and interacting with Koordinates-based GIS portals.

Provides the GISK client class, portal details, and utility constants for API access.
"""

import logging
from typing import TYPE_CHECKING
import importlib.util
import httpx
from ._deprecation import warn_deprecated
from .session_manager import SessionManager

if TYPE_CHECKING:
    from .audit_manager import AuditManager
    from .content_manager import ContentManager

logger = logging.getLogger(__name__)

PORTAL_DETAILS = {
    "linz": {
        "name": "LINZ",
        "url": "https://data.linz.govt.nz/",
    },
    "statsnz": {"name": "Stats NZ", "url": "https://datafinder.stats.govt.nz/"},
    "lris": {
        "name": "LRIS",
        "url": "https://lris.scinfo.org.nz/",
    },
}
DEFAULT_API_VERSION = "v1.x"
SERVICES_PATH = "services/"
API_PATH = "api/"
WFS_PATH = "wfs/"



def _has_geopandas() -> bool:
    """Whether geopandas is installed (internal; checks without importing it)."""

    return importlib.util.find_spec("geopandas") is not None

# arcgis can be installed but unusable: pandas 3.1 removed a function that
# arcgis 2.4.x imports, so `arcgis.features.GeoAccessor` fails to import
# (review finding 44). Checking that the package exists is not enough, so the
# check imports GeoAccessor. That import takes seconds, so it runs on first
# use rather than at `import kapipy`, and the result is cached.
ARCGIS_BROKEN_MESSAGE = (
    "The arcgis package is installed but cannot be used: importing "
    "arcgis.features.GeoAccessor failed ({cause}). This usually means pandas "
    "is too new for arcgis; arcgis 2.4.x needs pandas<3.1. In a pip "
    "environment, run `pip install kapipy[arcgis]`, which pins a compatible "
    "pandas. In an ArcGIS Pro conda environment (or a clone of it), do not "
    "install the kapipy[arcgis] extra: install plain `kapipy` and keep the "
    "pandas that ships with ArcGIS Pro."
)

_arcgis_status: "tuple[str, BaseException | None] | None" = None


def _check_arcgis() -> "tuple[str, BaseException | None]":
    """
    Report whether the arcgis package can be used, caching the result.

    Returns:
        tuple: ``("available", None)``, ``("not installed", None)`` or
        ``("broken", cause)``, where ``cause`` is the exception raised while
        importing ``arcgis.features.GeoAccessor``.
    """

    global _arcgis_status
    if _arcgis_status is None:
        if importlib.util.find_spec("arcgis") is None:
            _arcgis_status = ("not installed", None)
        else:
            try:
                from arcgis.features import GeoAccessor  # noqa: F401
            except Exception as e:
                _arcgis_status = ("broken", e)
            else:
                _arcgis_status = ("available", None)
        logger.debug(f"arcgis status: {_arcgis_status[0]}")
    return _arcgis_status


def arcgis_available() -> bool:
    """Return True if arcgis is installed and its GeoAccessor imports."""

    return _check_arcgis()[0] == "available"


def require_arcgis(
    not_installed_error: type = ImportError,
    not_installed_message: str = "arcgis is not installed.",
) -> None:
    """
    Raise an error unless arcgis is installed and usable.

    Parameters:
        not_installed_error: The exception class to raise when arcgis is not
            installed. Call sites keep the class they raised before.
        not_installed_message: The message for that exception.

    Raises:
        not_installed_error: If arcgis is not installed.
        ImportError: If arcgis is installed but GeoAccessor fails to import.
            The message explains the pandas<3.1 requirement and how to fix it.
    """

    status, cause = _check_arcgis()
    if status == "not installed":
        raise not_installed_error(not_installed_message)
    if status == "broken":
        raise ImportError(
            ARCGIS_BROKEN_MESSAGE.format(cause=f"{type(cause).__name__}: {cause}")
        ) from cause


def __getattr__(name: str):
    # The old availability flags, deprecated in favour of
    # `kapipy.backends.available()` (ticket 008). `has_arcgis` is computed on
    # access so that `import kapipy` does not import arcgis; it is True only
    # when GeoAccessor imports.
    if name == "has_arcgis":
        warn_deprecated("has-arcgis")
        return arcgis_available()
    if name == "has_arcpy":
        warn_deprecated("has-arcpy")
        return importlib.util.find_spec("arcpy") is not None
    if name == "has_geopandas":
        warn_deprecated("has-geopandas")
        return _has_geopandas()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


class GISK:
    """
    Client for connecting to a Koordinates server.

    Provides methods for authenticating, accessing content, and making HTTP requests to the Koordinates API.
    Used as the main entry point for interacting with Koordinates-hosted data.

    Attributes:
        name (str): The name of the Koordinates portal.  
            If this is provided, the url is ignored.  
        url (str): The base URL of the Koordinates server.
        _api_version (str): The API version to use.
        _content_manager (ContentManager or None): Cached ContentManager instance.
        _api_key (str): The API key for authenticating requests.
    """

    def __init__(
        self,
        name=None,
        url=None,
        api_key=None,
        api_version=DEFAULT_API_VERSION,
        *,
        timeout: "httpx.Timeout | float | None" = None,
        transport: "httpx.BaseTransport | None" = None,
        max_retries: int = 3,
    ) -> None:
        """
        Initializes the GISK instance with the base URL, API version, and API key.

        Parameters:
            name (str, optional): The name of the Koordinates portal (e.g., 'linz'). If provided, overrides url.
            url (str, optional): The base URL of the Koordinates server. Used if name is not provided.
            api_key (str): The API key for authenticating with the Koordinates server.
            api_version (str, optional): The API version to use. Defaults to 'v1.x'.
            timeout (httpx.Timeout | float, optional): The HTTP timeout. Defaults to
                `httpx.Timeout(connect=15, read=90, write=30, pool=10)`.
            transport (httpx.BaseTransport, optional): A transport for the HTTP
                client, for example `httpx.MockTransport` in tests.
            max_retries (int, optional): How many times an idempotent read (a
                GET or a WFS GetFeature POST) is retried after a network
                error, a timeout, or a 429, 502, 503 or 504 response. Defaults
                to 3; 0 turns retries off. Export requests are never retried.

        Raises:
            ValueError: If the portal name is not recognized or if api_key is not provided.
        """

        if name and PORTAL_DETAILS.get(name.lower(), None) is None:
            raise ValueError("Supplied portal name is not included in default list.")
        if name:
            self.name = PORTAL_DETAILS.get(name.lower()).get("name")
            self.url = PORTAL_DETAILS.get(name.lower()).get("url")
        else:
            self.name = "Custom"
            self.url = url
        self.url = (
            self.url if self.url.endswith("/") else f"{self.url}/"
        )  # ensure trailing slash
        self._api_version = api_version
        self._content_manager = None
        self._audit_manager = None
        self._api_key = api_key
        if not self._api_key:
            raise ValueError("API key must be provided.")
        self.session = SessionManager(
            api_key=self._api_key, 
            api_url=self._api_url, 
            service_url=self._service_url,
            wfs_url=self._wfs_url,
            timeout=timeout,
            transport=transport,
            max_retries=max_retries,
            )
        logger.debug(f"GISK initialized with URL: {self.url}")
        
    @property
    def _service_url(self) -> str:
        """
        Returns the service URL for the Koordinates server.

        Returns:
            str: The full service URL, ending with a slash.
        """
        url = f"{self.url}{SERVICES_PATH}"
        return url if url.endswith("/") else f"{url}/"

    @property
    def _api_url(self) -> str:
        """
        Returns the API URL for the Koordinates server.

        Returns:
            str: The full API URL, ending with a slash.
        """
        url = f"{self._service_url}{API_PATH}{self._api_version}/"
        return url if url.endswith("/") else f"{url}/"

    @property
    def _wfs_url(self) -> str:
        """
        Returns the WFS URL for the Koordinates server.

        Returns:
            str: The full WFS URL, ending with a slash.
        """

        url = f"{self._service_url}{WFS_PATH}"
        return url if url.endswith("/") else f"{url}/"

    @property
    def content(self) -> "ContentManager":
        """
        Returns the ContentManager instance for this server.

        Returns:
            ContentManager: The content manager associated with this server.
        """

        if self._content_manager is None:
            from .content_manager import ContentManager
            self._content_manager = ContentManager(self.session, self.audit)
        return self._content_manager

    @property
    def audit(self) -> "AuditManager":
        """
        Returns the AuditManager instance for this GISK.

        Returns:
            AuditManager: The audit manager associated with this GISK.
        """

        if self._audit_manager is None:
            from .audit_manager import AuditManager
            self._audit_manager = AuditManager()
        return self._audit_manager

    def get(self, url: str, params: dict = None) -> dict:
        """
        Makes a synchronous GET request to the specified URL with the provided parameters.

        !!! warning "Deprecated since 0.5.0"
            `GISK.get` will be removed in 1.0.0. Use `GISK.content` and the
            item methods instead. See [Deprecations](deprecations.md#gisk-get).

        Parameters:
            url (str): The URL to send the GET request to.
            params (dict, optional): Query parameters to include in the request. Defaults to None.

        Returns:
            dict: The JSON-decoded response from the server.

        Raises:
            HTTPError: The subclass of `kapipy.custom_errors.HTTPError` matching the error status.
        """

        warn_deprecated("gisk-get")
        return self.session.get(url, params=params)

    def close(self) -> None:
        """
        Closes the HTTP client. Using the GISK again opens a new one.

        `with GISK(...) as gis:` closes it automatically.

        Returns:
            None
        """

        self.session.close()

    def __enter__(self) -> "GISK":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def reset(self) -> None:
        """
        Resets the GISK instance.
        This is useful if the API key
        or other configurations change.

        The content manager is rebuilt. The audit manager is rebuilt with the
        same settings (enabled, folder, retain_data); the audit database is
        left alone.

        Returns:
            None
        """

        self._content_manager = None
        old_audit = self._audit_manager
        if old_audit is not None:
            # A new AuditManager with the same settings; the database is left alone.
            from .audit_manager import AuditManager

            self._audit_manager = AuditManager()
            self._audit_manager.enabled = old_audit.enabled
            self._audit_manager.folder = old_audit.folder
            self._audit_manager.retain_data = old_audit.retain_data
        logger.info("GISK instance reset.")

    def __repr__(self) -> str:
        """
        Returns an unambiguous string representation of the GISK instance.

        Returns:
            str: String representation of the GISK instance.
        """
        return (
            f"GISK(name={self.name!r}, url={self.url!r}, api_key={'***' if self._api_key else None}, "
            f"api_version={self._api_version!r})"
        )

    def __str__(self) -> str:
        """
        Returns a user-friendly string representation of the GISK instance.

        Returns:
            str: User-friendly string representation.
        """
        return f"GISK: {self.name} at {self.url} (API {self._api_version})"
