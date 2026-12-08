from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any
from dacite import from_dict
import logging

from .gis import _has_geopandas, require_arcgis

if TYPE_CHECKING:
    import geopandas as gpd
    import pandas as pd

    from .session_manager import SessionManager

logger = logging.getLogger(__name__)

@dataclass
class CropFeature:
    """
    Represents a single crop feature.
    
    Attributes:
        id (int): The feature's unique identifier.
        name (str): The feature's name.
        geometry (dict): The feature's geometry in GeoJSON format.
        url (str): The API URL for this crop feature.
    """

    id: int
    name: str
    url: str
    geometry: dict
    _session: Any = field(default=None, repr=False, compare=False, init=False)

    def __post_init__(self):
        self._sdf = None
        self._gdf = None

    @property
    def geojson(self):
        """
        Returns the GeoJSON representation of the crop feature.

        Returns:
            dict: The GeoJSON object with properties and geometry.
        """
        return {
            "properties": {
                "id": self.id,
                "name": self.name,
                "url": self.url
            },
            "geometry": self.geometry
        }
        
    @property
    def sdf(self) -> "pd.DataFrame":
        """
        Convert the GeoJSON to a Spatially Enabled DataFrame (ArcGIS SEDF).

        Requires the arcgis package to be installed.

        Returns:
            SpatialDataFrame: The features as a Spatially Enabled DataFrame.

        Raises:
            ValueError: If the arcgis package is not installed.
            ImportError: If arcgis is installed but cannot be imported
                (for example, pandas is too new for arcgis).
            Exception: If conversion fails.
        """

        require_arcgis(ValueError, "Arcgis is not installed")

        logger.debug(self.geometry)

        if self._sdf is None:
            from .backends._registry import get_backend

            self._sdf = get_backend("arcgis").from_feature_table(self._feature_table())
        return self._sdf

    @property
    def gdf(self) -> "gpd.GeoDataFrame":
        """
        Convert the GeoJSON to a GeoPandas DataFrame.

        Requires the geopandas package to be installed.

        Returns:
            gpd.GeoDataFrame: The features as a GeoPandas DataFrame.

        Raises:
            ValueError: If the geopandas package is not installed.
            Exception: If conversion fails.
        """

        if not _has_geopandas():
            raise ValueError("Geopandas is not installed")

        logger.debug(self.geometry)

        if self._gdf is None:
            from .backends._registry import get_backend

            self._gdf = get_backend("geopandas").from_feature_table(self._feature_table())
        return self._gdf

    def _feature_table(self):
        """This feature as a one-row feature table in WGS84."""
        from shapely.geometry import shape

        from .backends import FeatureTable

        return FeatureTable(
            {
                "id": ("integer", [self.id]),
                "name": ("string", [self.name]),
                "url": ("string", [self.url]),
            },
            geometry=[shape(self.geometry) if self.geometry else None],
            epsg=4326,
        )

    def __repr__(self):
        return f"<CropFeature id={self.id} name={self.name} url={self.url}>"

    def __str__(self):
        return f"CropFeature: {self.name} (id={self.id})"

@dataclass
class CropFeaturesManager:
    """
    Manages crop features for a specific crop layer.
    """
    id: int
    name: str
    url: str
    _session: Any = field(default=None, repr=False, compare=False, init=False)

    def __post_init__(self):
        self._features = None    

    def _fetch_feature(self) -> CropFeature:
        """
        Fetches this crop feature, with its geometry, from the API.
        """
        data = self._session.get(self.url)
        feature = from_dict(data_class=CropFeature, data=data)
        feature._session = self._session
        return feature

    def _fetch_features(self):
        self._features = [self._fetch_feature()]

    def all(self):
        """
        Returns a list of all crop features.
        """
        if self._features is None:
            self._fetch_features()
        return self._features

    def get(self):
        """
        Get a crop feature by id from the API.

        Returns:
            CropFeature: The crop feature instance.
        """
        return self._fetch_feature()

    def find_item(self, name):
        """
        Find a crop feature by name (case-insensitive, exact match).

        Args:
            name (str): The name to search for.

        Returns:
            CropFeature or None: The matching feature, or None if not found.
        """
        name = name.lower()
        for feat in self.all():
            if feat.name.lower() == name:
                return feat
        return None

    def __getitem__(self, key):
        """
        Access a crop feature by ID (int) or name (str).
        """
        if isinstance(key, int):
            for feat in self.all():
                if feat.id == key:
                    return feat
        elif isinstance(key, str):
            return self.find_item(key)
        raise KeyError(f"Crop feature not found: {key}")

    def refresh(self):
        """
        Refresh the crop features from the API.
        """
        self._features = None
        self._fetch_features()

    def __iter__(self):
        """
        Returns an iterator over all crop features.

        Returns:
            Iterator[CropFeature]: An iterator over crop features.
        """
        return iter(self.all())

    def __repr__(self):
        return f"<CropFeaturesManager id={self.id} name={self.name} url={self.url}>"

    def __str__(self):
        return f"CropFeaturesManager for {self.name} (id={self.id})"

@dataclass
class CropLayer:
    """
    Represents a single crop layer.
    """
    id: int
    name: str
    url: str
    features: str
    extent: dict
    source_layer: str
    _session: Any = field(default=None, repr=False, compare=False, init=False)

    def __post_init__(self):
        self._features = None

    def _fetch_features(self):
        """
        Fetches crop features for this crop layer from the API and caches them.
        """
        data = self._session.get(self.features)

        logger.debug(data)
        for d in data:
            d["_session"] = self._session

        self._features = [
            from_dict(data_class=CropFeaturesManager, data=_data)
            for _data in data
        ]


    def all(self):
        """
        Returns a list of all crop features.
        """
        if self._features is None:
            self._fetch_features()
        return self._features

    def get(self, id):
        """
        Get a crop feature manager by id.

        Raises:
            KeyError: If this crop layer has no crop feature with that id.
        """
        for layer in self.all():
            if layer.id == id:
                return layer
        raise KeyError(f"Crop feature not found in crop layer {self.id}: {id}")

    def find(self, name):
        """
        Find a feature manager by name (case-insensitive, exact match).

        Args:
            name (str): The name to search for.

        Returns:
            CropFeatureManager or None: The matching layer, or None if not found.
        """
        name = name.lower()
        for layer in self.all():
            if layer.name.lower() == name:
                return layer
        return None

    def filter_items(self, search: str) -> list[dict]:
        """
        Filter the list of feature managers by name (case-insensitive).
        """
        return [item for item in self.all() if search.lower() in item.name.lower()]

    def __getitem__(self, key):
        """
        Access a crop layer by ID (int) or name (str).
        """
        if isinstance(key, int):
            for layer in self.all():
                if layer.id == key:
                    return layer
        elif isinstance(key, str):
            return self.find(key)
        raise KeyError(f"Crop layer not found: {key}")

    def refresh(self):
        """
        Refresh the crop layers from the API.
        """
        self._features = None
        self._fetch_features()

    def __iter__(self):
        """
        Returns an iterator over all crop features for this crop layer.

        Returns:
            Iterator[CropFeaturesManager]: An iterator over crop feature managers.
        """
        return iter(self.all())

    def __repr__(self):
        return f"<CropLayer id={self.id} name={self.name} url={self.url}>"

    def __str__(self):
        return f"CropLayer: {self.name} (id={self.id})"

class CropLayersManager:
    """
    Manages all crop layers of the session's portal.

    Crop layers are defined per Koordinates portal, at
    ``{portal}/services/api/{api_version}/exports/croplayers/``.
    A portal without crop layers returns an empty list.
    """

    def __init__(self, session: "SessionManager", base_url=None):
        """
        Args:
            session (SessionManager): The session of the portal to read crop layers from.
            base_url (str, optional): The crop layers endpoint. Defaults to the
                endpoint on the session's own portal.
        """
        self._session = session
        self.base_url = base_url or f"{session.api_url}exports/croplayers/"
        self._layers = None

    def _fetch_layers(self):
        """
        Fetches all crop layers from the API and caches them.
        """
        data = self._session.get(self.base_url)
        for d in data:
            d["_session"] = self._session

        self._layers = [
            from_dict(data_class=CropLayer, data=_data)
            for _data in data
        ]

    def all(self):
        """
        Returns a list of all crop layers.
        """
        if self._layers is None:
            self._fetch_layers()
        return self._layers

    def get(self, id):
        """
        Get a crop layer by id.

        Raises:
            KeyError: If the portal has no crop layer with that id.
        """
        for layer in self.all():
            if layer.id == id:
                return layer
        raise KeyError(f"Crop layer not found: {id}")

    def find_item(self, name):
        """
        Find a crop layer by name (case-insensitive, exact match).

        Args:
            name (str): The name to search for.

        Returns:
            CropLayer or None: The matching layer, or None if not found.
        """
        name = name.lower()
        for layer in self.all():
            if layer.name.lower() == name:
                return layer
        return None

    def __getitem__(self, key):
        """
        Access a crop layer by ID (int) or name (str).
        """
        if isinstance(key, int):
            for layer in self.all():
                if layer.id == key:
                    return layer
        elif isinstance(key, str):
            return self.find_item(key)
        raise KeyError(f"Crop layer not found: {key}")

    def refresh(self):
        """
        Refresh the crop layers from the API.
        """
        self._layers = None
        self._fetch_layers()

    def __iter__(self):
        """
        Returns an iterator over all crop layers.

        Returns:
            Iterator[CropLayer]: An iterator over crop layers.
        """
        return iter(self.all())

    def __repr__(self):
        return f"<CropLayersManager url={self.base_url!r} count={len(self.all()) if self._layers else 0}>"

    def __str__(self):
        return f"CropLayersManager with {len(self.all()) if self._layers else 0} layers"