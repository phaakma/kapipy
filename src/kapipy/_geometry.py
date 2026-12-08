"""
Filter and extent geometry (ADR 0002): core-owned, on shapely and pyproj.

A filter object (a GeoDataFrame, an SEDF, ...) is first read into shapely
geometries and a CRS, by the backend that recognises it (`read_filter`). Core
then does everything else here, the same whichever library the filter came
from: reprojection with pyproj (never arcpy), union, bounds, vertex count,
CRS-driven axis order, CQL/WKT, and the clockwise export extent.

Nothing here imports geopandas or arcgis.
"""

from __future__ import annotations

import json
import logging
from functools import lru_cache
from typing import Any, Iterable

import numpy as np
import shapely
from pyproj import CRS, Transformer
from shapely.geometry import MultiPolygon, Polygon, box, shape
from shapely.geometry.base import BaseGeometry
from shapely.geometry.polygon import orient

logger = logging.getLogger(__name__)

VALID_SPATIAL_RELATIONSHIPS = (
    "INTERSECTS",
    "WITHIN",
    "DISJOINT",
    "CONTAINS",
    "TOUCHES",
    "CROSSES",
    "OVERLAPS",
    "EQUALS",
)

WGS84 = 4326

EXPORT_EXTENT_MAX_VERTICES = 1000


# --- recognition -------------------------------------------------------------


def unsupported_geometry_error(name: str, obj: Any, supported: str) -> TypeError:
    """The TypeError raised when a spatial filter argument is not recognised."""
    return TypeError(f"Unsupported {name} type: {type(obj).__name__}. Expected {supported}.")


def is_geojson_geometry(obj: Any) -> bool:
    """Whether obj is a GeoJSON geometry dictionary."""
    return (
        isinstance(obj, dict)
        and isinstance(obj.get("type"), str)
        and ("coordinates" in obj or "geometries" in obj)
    )


def read_filter(
    obj: Any, name: str, supported: str, *, geojson_crs: int | None = None
) -> tuple[list[BaseGeometry], Any]:
    """
    Reads a filter object into (shapely geometries, CRS input or ``None``).

    Recognition order: registered backends with an inbound side, in priority
    order; then core-native types; then `TypeError`. The only core-native
    type for now is a GeoJSON geometry dictionary, and only where the caller
    passes ``geojson_crs`` (the export path, in WGS84).

    Raises:
        TypeError: If nothing recognises obj.
    """
    from .backends._registry import inbound_backends

    for backend in inbound_backends():
        if backend.is_native(obj):
            geoms, crs = backend.read_filter_geometry(obj)
            return [g for g in geoms if g is not None], crs
    if geojson_crs is not None and is_geojson_geometry(obj):
        return [shape(obj)], geojson_crs
    raise unsupported_geometry_error(name, obj, supported)


# --- CRS and reprojection ----------------------------------------------------


def to_crs(crs: Any) -> CRS:
    """A pyproj CRS from anything `pyproj.CRS.from_user_input` accepts."""
    return crs if isinstance(crs, CRS) else CRS.from_user_input(crs)


@lru_cache(maxsize=64)
def _transformer(source: CRS, target: CRS) -> Transformer:
    """
    The pyproj transformer between two CRSs, x/y in east, north order.

    PROJ network access is turned off while the transformer is chosen, so the
    choice depends only on the grids installed locally, and the CQL a filter
    gives is the same on every run (ADR 0001). The setting is restored after.
    """
    from pyproj import network

    was_enabled = network.is_network_enabled()
    network.set_network_enabled(False)
    try:
        transformer = Transformer.from_crs(source, target, always_xy=True)
    finally:
        network.set_network_enabled(was_enabled)
    logger.debug(
        f"Reprojecting {source.to_string()} to {target.to_string()} with: "
        f"{transformer.description}"
    )
    return transformer


def reproject(geoms: Iterable[BaseGeometry], source: Any, target: Any) -> list[BaseGeometry]:
    """
    Reprojects shapely geometries from one CRS to another, with pyproj.

    Returns the input geometries unchanged when the CRSs are equal.
    """
    source, target = to_crs(source), to_crs(target)
    geoms = list(geoms)
    if source == target:
        return geoms
    transformer = _transformer(source, target)

    def transform(geom):
        # include_z follows the geometry: a NaN z would make pyproj return NaN x/y.
        return shapely.transform(
            geom,
            lambda coords: np.column_stack(transformer.transform(*coords.T)),
            include_z=geom.has_z,
        )

    return [transform(g) for g in geoms]


def union(geoms: Iterable[BaseGeometry]) -> BaseGeometry:
    """The union of the geometries; empty if there are none."""
    return shapely.union_all(list(geoms))


def count_vertices(geom: BaseGeometry) -> int:
    """The number of coordinates in a shapely geometry, closing vertices included."""
    return int(shapely.count_coordinates(geom))


# --- CQL ---------------------------------------------------------------------


@lru_cache(maxsize=None)
def crs_is_north_first(srid: int) -> bool:
    """
    Whether a CRS lists north (or latitude) as its first axis, from its EPSG
    definition. EPSG:4326 and EPSG:2193 are north first; EPSG:3857 and the
    UTM zones are east first.
    """
    first_axis = CRS.from_epsg(srid).axis_info[0]
    return first_axis.direction.lower() in ("north", "south")


def swap_xy(geom: BaseGeometry) -> BaseGeometry:
    """A copy of a shapely geometry with each x and y swapped."""
    return shapely.transform(geom, lambda coords: coords[:, ::-1])


def normalise_spatial_rel(spatial_rel: str | None) -> str:
    if spatial_rel is None:
        spatial_rel = "INTERSECTS"
    spatial_rel = spatial_rel.upper()
    if spatial_rel not in VALID_SPATIAL_RELATIONSHIPS:
        raise ValueError(f"Invalid spatial_rel parameter supplied: {spatial_rel}")
    return spatial_rel


def combine_cql(spatial_filter: str, cql_filter: str | None) -> str:
    if cql_filter is None or cql_filter == "":
        return spatial_filter
    return f"{spatial_filter} AND {cql_filter}"


def _in_native_crs(geoms: list[BaseGeometry], crs: Any, srid: int) -> BaseGeometry:
    """The union of the geometries in the layer's native CRS. ``crs=None``
    means they are already in it."""
    if crs is not None:
        geoms = reproject(geoms, crs, srid)
    geom = union(geoms)
    if geom.is_empty:
        raise ValueError("Resulting geometry is empty after union.")
    return geom


def bbox_cql_filter(
    geoms: list[BaseGeometry],
    crs: Any,
    geometry_field: str,
    srid: int,
    cql_filter: str | None = None,
) -> str:
    """
    A CQL ``bbox`` of the geometries' bounds in the layer's native CRS
    (``srid``), in that CRS's EPSG axis order, combined with ``cql_filter``.
    Any geometry type is accepted: only its bounds are used.
    """
    min_x, min_y, max_x, max_y = (float(v) for v in _in_native_crs(geoms, crs, srid).bounds)
    if crs_is_north_first(srid):
        bbox = f"bbox({geometry_field},{min_y},{min_x},{max_y},{max_x})"
    else:
        bbox = f"bbox({geometry_field},{min_x},{min_y},{max_x},{max_y})"
    return combine_cql(bbox, cql_filter)


def geometry_cql_filter(
    geoms: list[BaseGeometry],
    crs: Any,
    geometry_field: str,
    srid: int,
    spatial_rel: str | None = None,
    cql_filter: str | None = None,
) -> str:
    """
    A CQL spatial predicate on the union of the geometries, as WKT in the
    layer's native CRS (``srid``) and that CRS's EPSG axis order, combined
    with ``cql_filter``.
    """
    spatial_rel = normalise_spatial_rel(spatial_rel)
    geom = _in_native_crs(geoms, crs, srid)
    if crs_is_north_first(srid):
        geom = swap_xy(geom)
    return combine_cql(f"{spatial_rel}({geometry_field},{geom.wkt})", cql_filter)


# --- export extent -----------------------------------------------------------


def export_extent(geoms: list[BaseGeometry], crs: Any, *, bbox: bool = False) -> dict:
    """
    The export API ``extent`` for filter geometries: their union (or, with
    ``bbox``, its bounding box) in WGS84, prepared by `export_extent_geojson`.
    ``crs=None`` means the geometries are already in WGS84.

    Raises:
        ValueError: If there is no geometry, the bounding box has no area, or
            the extent is not a valid export extent.
    """
    if crs is not None:
        geoms = reproject(geoms, crs, WGS84)
    geom = union(geoms)
    if geom.is_empty:
        raise ValueError("The filter has no geometry.")
    if bbox:
        min_x, min_y, max_x, max_y = geom.bounds
        if min_x == max_x or min_y == max_y:
            raise ValueError("Geometry does not have a valid extent (zero width or height).")
        geom = box(min_x, min_y, max_x, max_y)
    return export_extent_geojson(geom)


def export_extent_geojson(geojson: dict | BaseGeometry) -> dict:
    """
    Prepares a geometry in WGS84 (GeoJSON or shapely) for the export API
    ``extent``.

    The Koordinates export API accepts a Polygon or MultiPolygon of no more
    than 1,000 vertices, and requires clockwise outer rings: it reads an
    anticlockwise ring as crossing the antimeridian, so the extent covers a
    different area. This is the opposite of RFC 7946.

    Returns:
        dict: GeoJSON with every outer ring clockwise and every hole
        anticlockwise.

    Raises:
        ValueError: If the geometry is not a Polygon or MultiPolygon, is empty,
            or has more than 1,000 vertices.
    """
    geom = geojson if isinstance(geojson, BaseGeometry) else shape(geojson)
    if isinstance(geom, Polygon):
        geom = orient(geom, sign=-1.0)
    elif isinstance(geom, MultiPolygon):
        geom = MultiPolygon([orient(p, sign=-1.0) for p in geom.geoms])
    else:
        raise ValueError(
            f"The export extent must be a Polygon or MultiPolygon, not a {geom.geom_type}."
        )
    if geom.is_empty:
        raise ValueError("The export extent is empty.")

    number_of_vertices = count_vertices(geom)
    logger.debug(f"Vertex count of export extent: {number_of_vertices}")
    if number_of_vertices > EXPORT_EXTENT_MAX_VERTICES:
        raise ValueError(
            f"The export extent has {number_of_vertices} vertices; the export API "
            f"accepts no more than {EXPORT_EXTENT_MAX_VERTICES:,}. Simplify the "
            "geometry or use bbox_geometry."
        )
    return json.loads(shapely.to_geojson(geom))
