"""The feature table: the neutral form every backend converts from (ADR 0002)."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Any, Iterable, Mapping, Sequence

import numpy as np
from shapely.geometry.base import BaseGeometry

logger = logging.getLogger(__name__)

LOGICAL_TYPES = frozenset({"integer", "float", "string", "boolean", "date", "datetime"})
"""The logical field types a feature table column can have."""

_INT64_MIN = -(2**63)
_INT64_MAX = 2**63 - 1


@dataclass(frozen=True)
class Column:
    """
    One attribute column of a feature table.

    Attributes:
        logical_type (str): One of ``LOGICAL_TYPES``.
        values (tuple): The values, one per row. ``None`` is a null.
    """

    logical_type: str
    values: tuple

    def __len__(self) -> int:
        return len(self.values)


class FeatureTable:
    """
    The neutral form of a query result that every backend converts from.

    !!! warning "Provisional"
        `FeatureTable` is provisional until kapipy 1.0. It may change in a 0.x
        minor release, with a changelog note.

    A feature table holds typed attribute columns, an optional array of
    shapely geometries (absent for a table item) and the CRS as an EPSG code.
    The constructor validates and normalises its input, so any producer can
    build one, not only kapipy's WFS parser.

    Column values must match the column's logical type. ``None`` is a null
    in every type.

    | Logical type | Python values |
    |---|---|
    | `integer` | `int` in the signed 64-bit range (not `bool`) |
    | `float` | `float` or `int` (stored as `float`) |
    | `string` | `str` |
    | `boolean` | `bool` |
    | `date` | `datetime.date` (not `datetime.datetime`) |
    | `datetime` | `datetime.datetime` |

    Datetimes are typed per column. If any value in a `datetime` column has
    an offset, the column is timezone-aware UTC: aware values are converted
    to UTC, and naive values are taken to be UTC, with one WARNING log for the
    column. A column with only naive values stays naive.

    The input is never changed; the feature table keeps its own copies.

    Args:
        columns: Attribute columns by name, in order. Each value is a
            `Column`, or a `(logical_type, values)` pair.
        geometry: shapely geometries (or `None` for a feature with no
            geometry), one per row; `None` when the result has no geometry
            column, as for a table item.
        epsg: The EPSG code of the geometry's CRS. Required when there is
            geometry.

    Raises:
        ValueError: On an unknown logical type, columns or geometry of
            different lengths, an integer out of the 64-bit range, or
            geometry without an EPSG code.
        TypeError: On a value that does not match its column's logical type,
            a geometry that is not a shapely geometry, or an EPSG code that is
            not an `int`.
    """

    __slots__ = ("_columns", "_geometry", "_epsg", "_num_rows")

    def __init__(
        self,
        columns: Mapping[str, Column | tuple[str, Iterable[Any]]],
        geometry: Sequence[BaseGeometry | None] | None = None,
        epsg: int | None = None,
    ):
        normalised = {}
        for name, column in columns.items():
            if not isinstance(name, str):
                raise TypeError(f"Column names must be strings, got {name!r}.")
            if isinstance(column, Column):
                logical_type, values = column.logical_type, column.values
            else:
                logical_type, values = column
            normalised[name] = _normalise_column(name, logical_type, values)

        geometry_array = None
        if geometry is not None:
            geometry_array = np.empty(len(geometry), dtype=object)
            for row, geom in enumerate(geometry):
                if geom is not None and not isinstance(geom, BaseGeometry):
                    raise TypeError(
                        f"Geometry at row {row} is {type(geom).__name__}, "
                        "not a shapely geometry or None."
                    )
                geometry_array[row] = geom
            geometry_array.flags.writeable = False

        if epsg is not None and (isinstance(epsg, bool) or not isinstance(epsg, int)):
            raise TypeError(f"epsg must be an int, got {type(epsg).__name__}.")
        if geometry_array is not None and epsg is None:
            raise ValueError("A feature table with geometry needs an EPSG code.")

        lengths = {name: len(column) for name, column in normalised.items()}
        if geometry_array is not None:
            lengths["geometry"] = len(geometry_array)
        if len(set(lengths.values())) > 1:
            raise ValueError(f"Columns have different lengths: {lengths}.")

        self._columns = normalised
        self._geometry = geometry_array
        self._epsg = epsg
        self._num_rows = next(iter(lengths.values()), 0)

    @property
    def columns(self) -> Mapping[str, Column]:
        """The attribute columns by name, in order (a read-only copy)."""
        return dict(self._columns)

    @property
    def geometry(self) -> np.ndarray | None:
        """A read-only object array of shapely geometries, or `None` if the
        result has no geometry column."""
        return self._geometry

    @property
    def epsg(self) -> int | None:
        """The EPSG code of the geometry's CRS."""
        return self._epsg

    def __len__(self) -> int:
        return self._num_rows

    def __repr__(self) -> str:
        cols = ", ".join(f"{n}: {c.logical_type}" for n, c in self._columns.items())
        geom = "none" if self._geometry is None else f"EPSG:{self._epsg}"
        return f"FeatureTable(rows={self._num_rows}, geometry={geom}, columns={{{cols}}})"


def _normalise_column(name: str, logical_type: str, values: Iterable[Any]) -> Column:
    if logical_type not in LOGICAL_TYPES:
        raise ValueError(
            f"Column {name!r} has unknown logical type {logical_type!r}; "
            f"expected one of {sorted(LOGICAL_TYPES)}."
        )
    values = list(values)
    check = _CHECKS[logical_type]
    out = []
    for row, value in enumerate(values):
        if value is None:
            out.append(None)
            continue
        ok, converted = check(value)
        if not ok:
            raise TypeError(
                f"Column {name!r} ({logical_type}) has a {type(value).__name__} "
                f"at row {row}: {value!r}."
            )
        out.append(converted)
    if logical_type == "integer":
        for row, value in enumerate(out):
            if value is not None and not _INT64_MIN <= value <= _INT64_MAX:
                raise ValueError(
                    f"Column {name!r} (integer) has a value outside the 64-bit range "
                    f"at row {row}: {value!r}."
                )
    if logical_type == "datetime":
        out = _normalise_datetimes(name, out)
    return Column(logical_type, tuple(out))


def _normalise_datetimes(name: str, values: list) -> list:
    """Per-column rule: any aware value makes the whole column UTC-aware."""
    if not any(v is not None and v.utcoffset() is not None for v in values):
        return values
    naive = sum(1 for v in values if v is not None and v.utcoffset() is None)
    if naive:
        logger.warning(
            "Datetime column %r mixes values with and without an offset; "
            "%d value(s) without an offset were taken to be UTC.",
            name,
            naive,
        )
    return [
        None
        if v is None
        else v.astimezone(timezone.utc)
        if v.utcoffset() is not None
        else v.replace(tzinfo=timezone.utc)
        for v in values
    ]


def _check_integer(v):
    if isinstance(v, (bool, np.bool_)) or not isinstance(v, (int, np.integer)):
        return False, v
    return True, int(v)


def _check_float(v):
    if isinstance(v, (bool, np.bool_)):
        return False, v
    if isinstance(v, (int, float, np.integer, np.floating)):
        return True, float(v)
    return False, v


def _check_string(v):
    return isinstance(v, str), v


def _check_boolean(v):
    if not isinstance(v, (bool, np.bool_)):
        return False, v
    return True, bool(v)


def _check_date(v):
    return isinstance(v, date) and not isinstance(v, datetime), v


def _check_datetime(v):
    return isinstance(v, datetime), v


_CHECKS = {
    "integer": _check_integer,
    "float": _check_float,
    "string": _check_string,
    "boolean": _check_boolean,
    "date": _check_date,
    "datetime": _check_datetime,
}
