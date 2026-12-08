"""The built-in arcgis backend: ``.sdf`` (a Spatially Enabled DataFrame).

It never imports arcpy: it works the same with or without it (ADR 0002).
"""

from __future__ import annotations

import sys
from typing import Any

import numpy as np

from ._feature_table import FeatureTable
from ._pandas import DTYPES, attribute_frame

GEOMETRY_COLUMN = "SHAPE"
OBJECTID_COLUMN = "OBJECTID"
CURVE_KEYS = ("curveRings", "curvePaths")

NOT_INSTALLED_HINT = (
    "Install it with `pip install kapipy[arcgis]`. In an ArcGIS Pro conda "
    "environment (or a clone of it), arcgis is already installed."
)


class ArcgisBackend:
    """
    Builds a Spatially Enabled DataFrame: the attribute columns, with the
    same dtypes as ``.df``, an ``OBJECTID`` (int64, from 1), then a ``SHAPE``
    geometry column, with
    ``spatial.sr`` set to the feature table's EPSG code. A feature table with
    no geometry (a table item) gives a plain pandas ``DataFrame``.

    Each geometry is converted with ``Geometry.from_shapely``, not through a
    FeatureSet, so ``bigint`` and ``datetime`` fields keep their types
    (finding 47).
    """

    name = "arcgis"
    dtypes = DTYPES

    # Availability is the same check as `kapipy.gis.arcgis_available()`: it
    # imports `arcgis.features.GeoAccessor`, because arcgis can be installed
    # but unusable with a too-new pandas (finding 44).
    def _check(self) -> tuple[str, BaseException | None]:
        from ..gis import _check_arcgis

        return _check_arcgis()

    @property
    def error(self) -> BaseException | None:
        return self._check()[1]

    @property
    def install_hint(self) -> str:
        status, cause = self._check()
        if status == "broken":
            from ..gis import ARCGIS_BROKEN_MESSAGE

            return ARCGIS_BROKEN_MESSAGE.format(cause=f"{type(cause).__name__}: {cause}")
        return NOT_INSTALLED_HINT

    def status(self) -> str:
        status, cause = self._check()
        if status == "broken":
            return f"broken: {type(cause).__name__}: {cause}"
        return status

    def is_available(self) -> bool:
        return self._check()[0] == "available"

    def from_feature_table(self, ft: FeatureTable) -> Any:
        frame = attribute_frame(ft, self.dtypes)
        if ft.geometry is None:
            return frame
        from arcgis.features import GeoAccessor  # noqa: F401  (registers .spatial)
        from arcgis.geometry import Geometry, SpatialReference

        # An SEDF from arcgis's own readers (FeatureSet.sdf, as in 0.4) has an
        # OBJECTID numbered from 1, which arcgis tools rely on. Keep a field
        # of that name if the item already has one.
        if OBJECTID_COLUMN not in frame.columns:
            frame[OBJECTID_COLUMN] = np.arange(1, len(frame) + 1, dtype="int64")
        sr = {"wkid": ft.epsg}
        frame[GEOMETRY_COLUMN] = [
            None if g is None else Geometry.from_shapely(g, spatial_reference=sr)
            for g in ft.geometry
        ]
        frame.spatial.set_geometry(GEOMETRY_COLUMN)
        frame.spatial.sr = SpatialReference(ft.epsg)
        return frame

    # --- inbound ---------------------------------------------------------

    def is_native(self, obj: Any) -> bool:
        """Whether obj is a Spatially Enabled DataFrame (a DataFrame whose
        ``spatial.name`` names a geometry column; a plain DataFrame is not)
        or an ``arcgis.geometry.Geometry``. Never imports arcgis."""
        geometry_module = sys.modules.get("arcgis.geometry")
        if geometry_module is not None and isinstance(obj, geometry_module.Geometry):
            return True
        if "arcgis.features" not in sys.modules:
            return False
        pd = sys.modules.get("pandas")
        if pd is None or not isinstance(obj, pd.DataFrame):
            return False
        try:
            return obj.spatial.name is not None
        except Exception:
            return False

    def read_filter_geometry(self, obj: Any) -> tuple[list, Any]:
        """
        The geometries (shapely) and the CRS of an SEDF or an arcgis Geometry.

        Each geometry is read through its ``__geo_interface__``, never
        ``as_shapely``, which repairs geometry and drops curves. The CRS is
        the ``latestWkid``, else the ``wkid``, else the WKT, of the spatial
        reference, or ``None`` if there is none. The caller's object is not
        changed.

        Raises:
            ValueError: If a geometry has true curves, which GeoJSON cannot
                hold.
        """
        from arcgis.geometry import Geometry

        if isinstance(obj, Geometry):
            geoms, sr = [obj], obj.spatial_reference
        else:
            geoms, sr = list(obj[obj.spatial.name]), obj.spatial.sr
        return [_to_shapely(g) for g in geoms if g is not None], _crs_input(sr)


def _to_shapely(geom: Any) -> Any:
    from shapely.geometry import shape

    if any(key in geom for key in CURVE_KEYS):
        raise ValueError(
            "A filter geometry has true curves (arcs or Bezier curves), which "
            "kapipy cannot read. Densify it first, for example with "
            "the Densify geoprocessing tool."
        )
    return shape(geom.__geo_interface__)


def _crs_input(sr: Any) -> Any:
    """The CRS of an arcgis spatial reference, for pyproj.CRS.from_user_input."""
    if not sr:
        return None
    get = sr.get if hasattr(sr, "get") else lambda k: getattr(sr, k, None)
    return get("latestWkid") or get("wkid") or get("wkt") or None
