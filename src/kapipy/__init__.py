"""
kapipy: query and download data from Koordinates-based portals, such as LINZ.

``from kapipy.gis import GISK`` is the import the documentation uses;
``from kapipy import GISK`` is the same class. Importing kapipy loads no
backend library (geopandas, arcgis).
"""

from .__version__ import __version__ as __version__
from ._query import AUDIT_MANAGER
from .custom_errors import (
    BackendUnavailable,
    BadRequest,
    ExportError,
    HTTPError,
    KapipyError,
    NotFound,
    RateLimited,
    ServerError,
    TransportError,
    Unauthorized,
    UnknownItemTypeError,
)
from .gis import GISK

__all__ = [
    "AUDIT_MANAGER",
    "BackendUnavailable",
    "BadRequest",
    "ExportError",
    "GISK",
    "HTTPError",
    "KapipyError",
    "NotFound",
    "RateLimited",
    "ServerError",
    "TransportError",
    "Unauthorized",
    "UnknownItemTypeError",
    "__version__",
]
