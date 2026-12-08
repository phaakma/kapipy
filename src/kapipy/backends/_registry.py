"""The backend registry (ticket 008): one per process, built-ins first."""

from __future__ import annotations

import itertools
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable

from ..custom_errors import BackendUnavailable
from ._feature_table import FeatureTable

DEFAULT_PRIORITY = 100
"""The inbound priority of a backend registered without ``priority=``. The
built-ins use lower numbers, so they are tried first."""

_REQUIRED = ("name", "is_available", "from_feature_table", "dtypes")


@runtime_checkable
class Backend(Protocol):
    """
    What a backend must provide.

    !!! warning "Provisional"
        The backend contract is provisional until kapipy 1.0. It may change in
        a 0.x minor release, with a changelog note.

    A backend converts a `FeatureTable` into its library's native object. It
    never sees raw GeoJSON (ADR 0002).

    Required members:

    - ``name`` (str): the name callers use, such as ``"geopandas"``.
    - ``is_available()`` -> bool: whether the library can be used. It may
      import the library, so it runs only when the backend is first used,
      never at ``import kapipy``. Built-ins cache the answer per process.
    - ``from_feature_table(ft)``: the native object for a feature table. When
      the feature table has no geometry (a table item), a spatial backend
      returns a plain pandas ``DataFrame`` built with its own dtype table, not
      an empty spatial object.
    - ``dtypes`` (Mapping[str, Any]): the native dtype for each logical field
      type in `LOGICAL_TYPES`.

    Optional members:

    - ``status()`` -> str: ``"available"``, ``"not installed"`` or
      ``"broken: <reason>"``, for `available()` and for error messages.
      Without it, the status is derived from ``is_available()``.
    - ``install_hint`` (str): how to fix an unavailable backend, added to the
      `BackendUnavailable` message.
    - ``is_native(obj)`` -> bool and ``read_filter_geometry(obj)`` ->
      (shapely geometries, CRS input): the inbound side, used to recognise
      filter geometry. ``is_native`` must not import the library: it checks
      ``sys.modules`` first. An output-only backend leaves both out.
    """

    name: str
    dtypes: Mapping[str, Any]

    def is_available(self) -> bool: ...

    def from_feature_table(self, ft: FeatureTable) -> Any: ...


@dataclass
class _Entry:
    backend: Any
    priority: int
    order: int


_registry: dict[str, _Entry] = {}
_counter = itertools.count()


def register(backend: Any, *, priority: int | None = None, replace: bool = False) -> None:
    """
    Register a backend.

    Args:
        backend: An object with the members `Backend` lists.
        priority: Where the backend comes when kapipy recognises filter
            geometry: lower numbers are tried first, and equal numbers in the
            order they were registered. Defaults to `DEFAULT_PRIORITY`, after
            the built-ins.
        replace: Allow replacing a backend already registered under the same
            name, including a built-in.

    Raises:
        TypeError: If a required member is missing.
        ValueError: If the name is taken and ``replace`` is false.
    """
    missing = [m for m in _REQUIRED if not hasattr(backend, m)]
    if missing:
        raise TypeError(f"{backend!r} is not a backend: it has no {', '.join(missing)}.")
    name = backend.name
    if not isinstance(name, str) or not name:
        raise TypeError(f"A backend's name must be a non-empty string, got {name!r}.")
    for member in ("is_available", "from_feature_table"):
        if not callable(getattr(backend, member)):
            raise TypeError(f"Backend {name!r}: {member} must be callable.")
    if not isinstance(backend.dtypes, Mapping):
        raise TypeError(f"Backend {name!r}: dtypes must be a mapping of logical type to dtype.")
    if name in _registry and not replace:
        raise ValueError(
            f"A backend named {name!r} is already registered; pass replace=True to replace it."
        )
    _registry[name] = _Entry(
        backend, DEFAULT_PRIORITY if priority is None else priority, next(_counter)
    )


def unregister(name: str) -> None:
    """
    Remove a backend from the registry.

    Raises:
        KeyError: If no backend has that name.
    """
    try:
        del _registry[name]
    except KeyError:
        raise KeyError(f"No backend named {name!r} is registered.") from None


def status_of(backend: Any) -> str:
    """The backend's status: ``available``, ``not installed`` or ``broken: ...``."""
    status = getattr(backend, "status", None)
    if callable(status):
        return status()
    return "available" if backend.is_available() else "not installed"


def available() -> dict[str, str]:
    """
    The status of every registered backend.

    Returns:
        A dict of name to ``"available"``, ``"not installed"`` or
        ``"broken: <reason>"``, for example
        ``{"pandas": "available", "geopandas": "not installed"}``.

    It checks every backend, which imports each installed library. With
    arcgis installed this can take several seconds.
    """
    return {name: status_of(entry.backend) for name, entry in _registry.items()}


def get_backend(name: str) -> Any:
    """
    The registered backend with this name, checked to be usable (internal).

    Raises:
        KeyError: If no backend has that name.
        BackendUnavailable: If the backend cannot be used.
    """
    try:
        backend = _registry[name].backend
    except KeyError:
        raise KeyError(
            f"No backend named {name!r} is registered; registered: {sorted(_registry)}."
        ) from None
    if not backend.is_available():
        raise BackendUnavailable(
            name, status_of(backend), getattr(backend, "install_hint", None)
        ) from getattr(backend, "error", None)
    return backend


def output_backend(name: str) -> Any:
    """
    The backend ``to(name)`` converts with, checked to be usable (internal).

    Raises:
        ValueError: If no backend has that name. The message lists the
            registered names, in the order they were registered.
        BackendUnavailable: If the backend cannot be used.
    """
    if name not in _registry:
        registered = ", ".join(sorted(_registry, key=lambda n: _registry[n].order))
        raise ValueError(f"unknown backend {name!r}; registered: {registered}")
    return get_backend(name)


def inbound_backends() -> list[Any]:
    """Backends with an inbound side, in the order they are tried (internal)."""
    entries = sorted(_registry.values(), key=lambda e: (e.priority, e.order))
    return [
        e.backend
        for e in entries
        if callable(getattr(e.backend, "is_native", None))
        and callable(getattr(e.backend, "read_filter_geometry", None))
    ]
