"""
Backends: the libraries kapipy converts query results into.

!!! warning "Provisional"
    This package, the backend contract and `FeatureTable` are provisional
    until kapipy 1.0. They may change in a 0.x minor release, with a
    changelog note.

Core parses each WFS response into a `FeatureTable`; a backend converts the
feature table into its library's object (ADR 0002). The built-in backends
are ``"pandas"`` (``.df``), ``"geopandas"`` (``.gdf``) and ``"arcgis"``
(``.sdf``). Nothing is
imported, and no backend is checked, at ``import kapipy``.

- `register` and `unregister` add and remove backends.
- `available` reports which backends can be used, and why not.
- `Backend` describes the members a backend needs.
"""

from ..custom_errors import BackendUnavailable
from ._arcgis import ArcgisBackend
from ._feature_table import LOGICAL_TYPES, Column, FeatureTable
from ._geopandas import GeopandasBackend
from ._pandas import PandasBackend
from ._registry import DEFAULT_PRIORITY, Backend, available, register, unregister

# Built-ins. Lower priority numbers are tried first when recognising filter
# geometry; pandas has no inbound side.
register(PandasBackend(), priority=0)
register(GeopandasBackend(), priority=10)
register(ArcgisBackend(), priority=20)

__all__ = [
    "Backend",
    "BackendUnavailable",
    "Column",
    "DEFAULT_PRIORITY",
    "FeatureTable",
    "LOGICAL_TYPES",
    "available",
    "register",
    "unregister",
]
