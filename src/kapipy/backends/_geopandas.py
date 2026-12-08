"""The built-in geopandas backend: ``.gdf``."""

from __future__ import annotations

import sys
from typing import Any

from ._feature_table import FeatureTable
from ._pandas import DTYPES, _Status, attribute_frame

GEOMETRY_COLUMN = "geometry"


class GeopandasBackend:
    """
    Builds a ``GeoDataFrame``: the attribute columns, then a ``geometry``
    column in the feature table's CRS. A feature table with no geometry (a
    table item) gives a plain pandas ``DataFrame`` with the same dtypes.
    """

    name = "geopandas"
    dtypes = DTYPES
    install_hint = (
        "Install it with `pip install kapipy[geopandas]` "
        "(or `conda install geopandas` in a conda environment)."
    )

    def __init__(self):
        self._status = _Status("geopandas")

    @property
    def error(self) -> BaseException | None:
        return self._status.error

    def status(self) -> str:
        return self._status()

    def is_available(self) -> bool:
        return self.status() == "available"

    def from_feature_table(self, ft: FeatureTable) -> Any:
        frame = attribute_frame(ft, self.dtypes)
        if ft.geometry is None:
            return frame
        import geopandas as gpd

        geometry = gpd.GeoSeries(list(ft.geometry), index=frame.index, crs=f"EPSG:{ft.epsg}")
        return gpd.GeoDataFrame(frame, geometry=geometry.rename(GEOMETRY_COLUMN))

    # --- inbound ---------------------------------------------------------

    def is_native(self, obj: Any) -> bool:
        gpd = sys.modules.get("geopandas")
        if gpd is None:
            return False
        return isinstance(obj, (gpd.GeoDataFrame, gpd.GeoSeries))

    def read_filter_geometry(self, obj: Any) -> tuple[list, Any]:
        """The geometries (shapely) and the CRS of a GeoDataFrame or GeoSeries."""
        geoms = obj.geometry if hasattr(obj, "geometry") else obj
        return [g for g in geoms if g is not None], obj.crs
