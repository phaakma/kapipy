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
    # Only recognition for now: reading filter geometry from an SEDF moves
    # here in B27. Until then the backend has no `read_filter_geometry`, so
    # it takes no part in filter recognition.

    def is_native(self, obj: Any) -> bool:
        """Whether obj is a Spatially Enabled DataFrame: a DataFrame whose
        ``spatial.name`` names a geometry column. A plain DataFrame is not."""
        if "arcgis.features" not in sys.modules:
            return False
        pd = sys.modules.get("pandas")
        if pd is None or not isinstance(obj, pd.DataFrame):
            return False
        try:
            return obj.spatial.name is not None
        except Exception:
            return False
