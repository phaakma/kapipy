"""Parses a WFS GeoJSON response into a feature table (ADR 0002).

This is one producer of `kapipy.backends.FeatureTable`. Nothing calls it yet;
the backends that use it arrive in B25 and B26.
"""

from __future__ import annotations

import json
import logging
import re
from datetime import date
from typing import Any, Iterable

from dateutil.parser import isoparse
from shapely.geometry import shape

from .backends._feature_table import FeatureTable

logger = logging.getLogger(__name__)

# Portal field type -> logical field type. "geometry" is not an attribute.
PORTAL_TO_LOGICAL = {
    "integer": "integer",
    "bigint": "integer",
    "numeric": "float",
    "float": "float",
    "string": "string",
    "boolean": "boolean",
    "date": "date",
    "datetime": "datetime",
}

GEOMETRY_TYPE = "geometry"

_DATE_ONLY = re.compile(r"^(\d{4}-\d{2}-\d{2})(Z|[+-]\d{2}(:?\d{2})?)?$")
_EPSG_IN_CRS_NAME = re.compile(r"EPSG:+(\d+)$", re.IGNORECASE)


class _Unparseable(Exception):
    pass


def logical_type_for(portal_type: str, field_name: str) -> str:
    """
    The logical field type for a portal field type.

    An unknown portal type maps to ``string``, logged at WARNING.
    """
    logical = PORTAL_TO_LOGICAL.get(portal_type.lower())
    if logical is None:
        logger.warning(
            "Field %r has unknown type %r; it is treated as string.",
            field_name,
            portal_type,
        )
        return "string"
    return logical


def feature_table_from_wfs_geojson(
    geojson: dict | list,
    fields: Iterable[Any],
    epsg: int | None = None,
) -> FeatureTable:
    """
    Build a feature table from a WFS GeoJSON response.

    Args:
        geojson: A GeoJSON FeatureCollection, or a list of its features.
        fields: The item's field definitions, in order: `FieldDef`s or
            mappings with ``name`` and ``type``. A field of type
            ``geometry`` is the geometry column, not an attribute.
        epsg: The CRS of the coordinates. When it is `None`, it is read from
            the FeatureCollection's ``crs`` member.

    Columns follow the field definitions, then any properties the field
    definitions do not list (such as a changeset's ``__change__``), as
    strings. A listed field missing from a feature is null.

    There is geometry when the field definitions include a geometry field or
    any feature has a geometry, so an empty vector result still has a
    (zero-length) geometry column. Coordinates are used as given.

    A value that cannot be read as its field's type (for example a date
    field holding ``"unknown"``) turns the whole field into string, logged
    at WARNING.

    Raises:
        ValueError: If the input is not a FeatureCollection or a list of
            features, or there is geometry but no EPSG code.
    """
    if isinstance(geojson, dict) and geojson.get("type") == "FeatureCollection":
        features = geojson.get("features") or []
    elif isinstance(geojson, list):
        features = geojson
    else:
        raise ValueError("Expected a GeoJSON FeatureCollection or a list of features.")

    has_geometry_field = False
    declared: dict[str, str] = {}
    for field in fields:
        name, portal_type = _name_and_type(field)
        if portal_type.lower() == GEOMETRY_TYPE:
            has_geometry_field = True
            continue
        declared[name] = logical_type_for(portal_type, name)

    properties = [feature.get("properties") or {} for feature in features]

    extras: dict[str, None] = {}
    for props in properties:
        for key in props:
            if key not in declared:
                extras.setdefault(key, None)
    if extras:
        logger.debug("Properties not in the field definitions, kept as string: %s", list(extras))

    columns = {}
    for name, logical in declared.items():
        raw = [props.get(name) for props in properties]
        columns[name] = _typed_column(name, logical, raw)
    for name in extras:
        raw = [props.get(name) for props in properties]
        columns[name] = ("string", [_as_string(v) for v in raw])

    raw_geometries = [feature.get("geometry") for feature in features]
    geometry = None
    if has_geometry_field or any(g is not None for g in raw_geometries):
        geometry = [shape(g) if g is not None else None for g in raw_geometries]
        if epsg is None:
            epsg = _epsg_from_crs_member(geojson)

    return FeatureTable(columns, geometry=geometry, epsg=epsg)


def _name_and_type(field: Any) -> tuple[str, str]:
    if isinstance(field, dict):
        return field["name"], field["type"]
    return field.name, field.type


def _epsg_from_crs_member(geojson: dict | list) -> int | None:
    if not isinstance(geojson, dict):
        return None
    try:
        name = geojson["crs"]["properties"]["name"]
    except (KeyError, TypeError):
        return None
    match = _EPSG_IN_CRS_NAME.search(str(name))
    return int(match.group(1)) if match else None


def _typed_column(name: str, logical: str, raw: list) -> tuple[str, list]:
    parse = _PARSERS[logical]
    try:
        return logical, [None if v is None else parse(v) for v in raw]
    except _Unparseable as exc:
        logger.warning(
            "Field %r (%s) has a value that cannot be read as %s (%s); "
            "the field is treated as string.",
            name,
            logical,
            logical,
            exc,
        )
        return "string", [_as_string(v) for v in raw]


def _as_string(value: Any) -> str | None:
    if value is None or isinstance(value, str):
        return value
    if isinstance(value, (dict, list)):
        return json.dumps(value)
    return str(value)


def _parse_integer(v):
    if isinstance(v, bool) or not isinstance(v, int):
        raise _Unparseable(repr(v))
    if not -(2**63) <= v < 2**63:
        raise _Unparseable(f"{v!r} is outside the 64-bit range")
    return v


def _parse_float(v):
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise _Unparseable(repr(v))
    return float(v)


def _parse_boolean(v):
    if not isinstance(v, bool):
        raise _Unparseable(repr(v))
    return v


def _parse_date(v):
    if not isinstance(v, str):
        raise _Unparseable(repr(v))
    match = _DATE_ONLY.match(v)
    try:
        if match:
            return date.fromisoformat(match.group(1))
        # A full timestamp: keep the calendar date as written.
        return isoparse(v).date()
    except ValueError:
        raise _Unparseable(repr(v)) from None


def _parse_datetime(v):
    if not isinstance(v, str):
        raise _Unparseable(repr(v))
    try:
        return isoparse(v)
    except (ValueError, OverflowError):
        raise _Unparseable(repr(v)) from None


_PARSERS = {
    "integer": _parse_integer,
    "float": _parse_float,
    "string": _as_string,
    "boolean": _parse_boolean,
    "date": _parse_date,
    "datetime": _parse_datetime,
}
