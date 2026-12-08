import logging
import json

from typing import TYPE_CHECKING, Any

from ._wfs_geojson import feature_table_from_wfs_geojson
from .backends._registry import output_backend

if TYPE_CHECKING:
    import geopandas as gpd
    import pandas as pd

    from .backends import FeatureTable
    from .data_classes import BaseItem

logger = logging.getLogger(__name__)

class WFSResponse:
    """
    Represents a response from a WFS (Web Feature Service) request.

    Holds the raw GeoJSON (`json`) and converts it with a backend: `to(name)`,
    or the shortcuts `df` (pandas), `gdf` (geopandas) and `sdf` (arcgis).

    Attributes:
        item (BaseItem, optional): The associated item metadata.
        out_sr (Any, optional): The output spatial reference.
        total_features (int): The number of features in the GeoJSON.
        is_changeset (bool): Whether the features are a changeset.
    """

    def __init__(self, geojson: dict | None, data_file_path: str | None, item: "BaseItem" = None, out_sr=None, is_changeset: bool = False):
        """
        Initialize a WFSResponse instance.

        Args:
            geojson (dict): The raw GeoJSON data.
            item (BaseItem, optional): The associated item metadata.
            out_sr (Any, optional): The output spatial reference.
        """

        self._json = geojson
        self._data_file_path = data_file_path
        self.item = item
        self.out_sr = out_sr
        self._outputs: dict = {}
        if geojson:
            self.total_features = len(geojson["features"])
        else:
            self.total_features = None
        self.is_changeset = is_changeset

    @property
    def json(self) -> dict:
        """
        Get the raw GeoJSON data.

        Returns:
            dict: The raw GeoJSON data.
        """
        if self._json is None and self._data_file_path:
            with open(self._data_file_path, "r", encoding="utf-8") as f:
                self._json = json.load(f)
        return self._json

    def _feature_table(self) -> "FeatureTable":
        """Parse the response into a feature table (built per call, not kept)."""
        epsg = None
        if self.out_sr is not None:
            try:
                epsg = int(self.out_sr)
            except (TypeError, ValueError):
                epsg = None  # fall back to the response's own crs member
        features = self.json if self.json is not None else []
        return feature_table_from_wfs_geojson(features, self.item.data.fields, epsg=epsg)

    def to(self, name: str) -> Any:
        """
        The features converted by the named backend.

        The built-in backends are ``"pandas"``, ``"geopandas"`` and
        ``"arcgis"``; `df`, `gdf` and `sdf` are shortcuts for them. Any backend
        registered with `kapipy.backends.register` can be named. The result is
        cached per name.

        Args:
            name (str): A registered backend's name.

        Returns:
            The backend's object, for example a GeoDataFrame for
            ``"geopandas"``.

        Raises:
            ValueError: If no backend has that name. The message lists the
                registered names.
            BackendUnavailable: If the backend's library is not installed or
                cannot be imported.
        """
        if name not in self._outputs:
            self._outputs[name] = output_backend(name).from_feature_table(self._feature_table())
        return self._outputs[name]

    @property
    def df(self) -> "pd.DataFrame":
        """
        The features' attributes as a pandas DataFrame (no geometry column).

        Columns follow the item's fields and are typed from them: integers
        are nullable `Int64`, floats `float64`, strings `string`, booleans
        nullable `boolean`, dates `datetime64[us]` (midnight, no time zone)
        and datetimes `datetime64[us, UTC]` when the values have an offset
        (`datetime64[us]` when none do). A field whose values cannot be read
        as its type is a `string` column, logged at WARNING. Properties the
        fields do not list, such as a changeset's `__change__`, are strings.

        Same as `to("pandas")`, and cached with it.

        Returns:
            pd.DataFrame: The features as a pandas DataFrame.

        Raises:
            BackendUnavailable: If pandas cannot be imported.
        """
        return self.to("pandas")

    @property
    def sdf(self) -> "pd.DataFrame":
        """
        The features as an ArcGIS Spatially Enabled DataFrame (SEDF).

        Requires the arcgis package (`pip install kapipy[arcgis]`, or an
        ArcGIS Pro conda environment). arcpy is not needed.

        The attribute columns have the same dtypes as `df`, followed by a
        `SHAPE` geometry column; `spatial.sr` is the response's CRS
        (`out_sr`). For a table item, which has no geometry, this is a plain
        pandas `DataFrame` with the same columns as `df`.

        Same as `to("arcgis")`, and cached with it.

        Returns:
            pd.DataFrame: A Spatially Enabled DataFrame, or a plain DataFrame
            for a table.

        Raises:
            BackendUnavailable: If arcgis is not installed, or is installed
                but cannot be imported (for example, pandas is too new for
                arcgis). It is also a `ValueError` and an `ImportError`.
        """
        return self.to("arcgis")

    @property
    def gdf(self) -> "gpd.GeoDataFrame | pd.DataFrame":
        """
        The features as a GeoPandas GeoDataFrame.

        Requires geopandas (`pip install kapipy[geopandas]`).

        The attribute columns have the same dtypes as `df`, followed by a
        `geometry` column in the response's CRS (`out_sr`). For a table item,
        which has no geometry, this is a plain pandas `DataFrame` with the
        same columns as `df`.

        Same as `to("geopandas")`, and cached with it.

        Returns:
            gpd.GeoDataFrame | pd.DataFrame: A GeoDataFrame, or a DataFrame
            for a table.

        Raises:
            BackendUnavailable: If geopandas is not installed or cannot be
                imported. It is also a `ValueError` and an `ImportError`.
        """
        return self.to("geopandas")

    def __str__(self) -> str:
        """
        Return a user-friendly string representation of the WFSResponse.

        Returns:
            str: A string describing the WFSResponse.
        """
        item_id = getattr(self.item, "id", None)
        return f"WFSResponse for item id: {item_id}, total feature count: {self.total_features}"

    def __repr__(self) -> str:
        """
        Return an unambiguous string representation of the WFSResponse.

        Returns:
            str: A detailed string representation of the WFSResponse.
        """
        item_id = getattr(self.item, "id", None)
        return (
            f"WFSResponse(item_id={item_id!r}, total_features={self.total_features}, "
            f"out_sr={self.out_sr!r})"
        )