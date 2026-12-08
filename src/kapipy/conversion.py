import pandas as pd
import json
from functools import lru_cache
from dateutil.parser import parse as date_parse
from dataclasses import asdict
from shapely.geometry import shape, box, mapping
from shapely.ops import unary_union
from typing import Any, TYPE_CHECKING, Union
import logging
from .gis import has_geopandas, has_arcpy, arcgis_available, require_arcgis

if TYPE_CHECKING:
    import geopandas as gpd
    import arcgis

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


def map_field_type(field_type: str) -> str:
    field_types = {
        "integer": "esriFieldTypeInteger",
        "float": "esriFieldTypeDouble",
        "numeric": "esriFieldTypeDouble",
        "string": "esriFieldTypeString",
        "date": "esriFieldTypeDate",
        "boolean": "esriFieldTypeSmallInteger",  # or esriFieldTypeInteger if needed
        "objectid": "esriFieldTypeOID",
        "guid": "esriFieldTypeGUID",
    }
    return field_types.get(field_type.lower(), "esriFieldTypeString")  # default fallback


def map_geometry_type(geom_type: str) -> str:
    geometry_types = {
        "Point": "esriGeometryPoint",
        "MultiPoint": "esriGeometryMultipoint",
        "LineString": "esriGeometryPolyline",
        "Polygon": "esriGeometryPolygon",
    }
    return geometry_types.get(geom_type, None)


def is_valid_date(val):
    """
    Checks if the provided value is a valid date or can be parsed as a date.

    Parameters:
        val: The value to check (can be None, int, float, or str).

    Returns:
        bool: True if the value is None, an epoch number, or can be parsed as a date string; False otherwise.
    """

    if val is None:
        return True  # Accept nulls
    try:
        # Accept int/float as epoch
        if isinstance(val, (int, float)):
            return True
        # Try parsing as date string
        date_parse(str(val))
        return True
    except Exception:
        return False


def geojson_to_featureset(
    geojson: dict | list, geometry_type: str, fields: list["FieldDef"], out_sr: int = 4326
) -> "arcgis.features.FeatureSet":
    """
    Converts a GeoJSON FeatureCollection or list of features into an ArcGIS FeatureSet.

    Args:
        geojson (dict or list): A GeoJSON FeatureCollection (dict with 'features') or a list of GeoJSON features.
        fields (list): A list of field definitions like [{'name': 'id', 'type': 'integer'}, ...].
        out_sr (int): The well-known ID of the spatial reference system (e.g., 2193 for NZTM).

    Returns:
        arcgis.features.FeatureSet: An ArcGIS-compatible FeatureSet.
    """

    require_arcgis()

    from arcgis.features import FeatureSet, Feature
    from arcgis.geometry import Geometry, SpatialReference
    import pandas as pd

    # Normalize input to a list of features
    if isinstance(geojson, dict) and "features" in geojson:
        features = geojson["features"]
    elif isinstance(geojson, list):
        features = geojson
    else:
        raise ValueError("geojson must be a FeatureCollection or list of features.")

    # Validate that any date fields can be parsed. If any value is not
    # parseable, treat the field as a string. The override is local: the
    # caller's FieldDefs (the item's own metadata) are never changed.
    field_types = {}
    for field in fields:
        field_type = field.type
        if field_type.lower() == "date":
            for feature in features:
                val = feature.get("properties", {}).get(field.name)
                if not is_valid_date(val):
                    logger.debug(
                        f"Data for date field '{field.name}' was unable to be parsed. Overriding field type to string."
                    )
                    field_type = "string"
                    break  # No need to check further for this field
        field_types[field.name] = field_type

    arcgis_fields = [
        {**asdict(f), "type": map_field_type(field_types[f.name])}
        for f in fields
        if f.type.lower() != "geometry"  # exclude geometry from field list
    ]

    # Convert features
    arcgis_features = []
    for feature in features:
        geometry = feature.get("geometry")
        attributes = feature.get("properties", {})

        # ArcGIS expects the geometry dict to include spatial reference
        if geometry is not None:
            arcgis_geometry = Geometry({"spatialReference": {"wkid": out_sr}, **geometry})
        else:
            logger.warning(f"Feature with no geometry: {attributes}")
            arcgis_geometry = None            

        arcgis_feature = Feature(geometry=arcgis_geometry, attributes=attributes)
        arcgis_features.append(arcgis_feature)

    # Construct FeatureSet
    return FeatureSet(
        features=arcgis_features,
        fields=arcgis_fields,
        geometry_type=geometry_type,
        spatial_reference=SpatialReference(out_sr),
    )


def geojson_to_gdf(
    geojson: dict[str, Any] | list[dict[str, Any]],
    out_sr: int,
    fields: list[dict[str, str]] | None = None,
) -> "gpd.GeoDataFrame":
    """
    Convert GeoJSON features to a GeoDataFrame with enforced data types.

    Parameters:
        geojson (dict or list): A GeoJSON FeatureCollection (dict) or a list of GeoJSON feature dicts.
        out_sr (int): The EPSG code for the coordinate reference system (e.g., 4326).
        fields (list[dict], optional): A list of dictionaries specifying field names and their desired data types.

    Returns:
        gpd.GeoDataFrame: A GeoDataFrame with the specified CRS and column types.

    Raises:
        ImportError: If geopandas is not installed.
        ValueError: If the geojson input is invalid.
    """

    logger.debug("Converting GeoJSON to GeoDataFrame...")
    if not has_geopandas:
        raise ImportError("geopandas is not installed.")
    import geopandas as gpd

    # if the geosjon is None, return an empty GeoDataFrame
    if geojson is None:
        logger.warning("Received None as geojson input, returning empty GeoDataFrame.")
        return gpd.GeoDataFrame(columns=[], geometry=[])

    # Extract features from a FeatureCollection if needed
    if isinstance(geojson, dict) and geojson.get("type") == "FeatureCollection":
        features = geojson.get("features", [])
    elif isinstance(geojson, list):
        features = geojson
    else:
        logger.debug(geojson)
        raise ValueError(
            "Invalid geojson input. Expected a FeatureCollection or list of features."
        )

    # Flatten properties and extract geometry
    records = []
    geometries = []
    for feature in features:
        props = feature.get("properties", {})
        geom = feature.get("geometry")
        records.append(props)
        geometries.append(shape(geom) if geom else None)

    # Create GeoDataFrame
    crs = f"EPSG:{out_sr}"
    df = pd.DataFrame(records)
    gdf = gpd.GeoDataFrame(df, geometry=geometries, crs=crs)

    # Apply data type mapping
    if fields and False:
        for field in fields:
            col = field.get("name")
            dtype = field.get("type").lower()
            if dtype == "geometry":
                continue  # Skip geometry fields as they are already handled
            if col in gdf.columns:
                try:
                    if dtype in ["int", "bigint", "integer", "int32", "int64"]:
                        gdf[col] = (
                            pd.to_numeric(gdf[col], errors="coerce")
                            .fillna(0)
                            .astype("int32")
                        )
                    elif dtype in ["float", "double"]:
                        gdf[col] = pd.to_numeric(gdf[col], errors="coerce")
                    elif dtype in ["str", "string"]:
                        gdf[col] = gdf[col].astype(str)
                    elif dtype == "bool":
                        gdf[col] = gdf[col].astype(bool)
                    else:
                        logger.warning(
                            f"Unsupported data type '{dtype}' for column '{col}'. Skipping conversion."
                        )
                except Exception as e:
                    raise ValueError(
                        f"Failed to convert column '{col}' to {dtype}: {e}"
                    )
    return gdf


def geojson_to_sdf(
    geojson: dict[str, Any] | list[dict[str, Any]],
    out_sr: int,
    geometry_type: str,
    fields: list["FieldDef"] | None = None,
) -> "arcgis.features.GeoAccessor":
    """
    Convert GeoJSON features to a Spatially Enabled DataFrame (SEDF) with enforced data types.

    Parameters:
        geojson (dict or list): A GeoJSON FeatureCollection (dict) or a list of GeoJSON feature dicts.
        out_sr (int): The EPSG code for the coordinate reference system (e.g., 4326).
        fields (list[FieldDef], optional): A list of dictionaries specifying field names and their desired data types.

    Returns:
        arcgis.features.GeoAccessor: A Spatially Enabled DataFrame with the specified CRS and column types.

    Raises:
        ImportError: If arcgis is not installed, or is installed but cannot be
            imported (for example, pandas is too new for arcgis).
        ValueError: If the geojson input is invalid.
    """

    require_arcgis()

    import pandas as pd
    from arcgis.features import GeoAccessor, GeoSeriesAccessor
    from arcgis.geometry import SpatialReference
    from .data_classes import FieldDef

    # if the geojson is None, return an empty SEDF
    if geojson is None:
        logger.warning("Received None as geojson input, returning empty SEDF.")
        return GeoAccessor(pd.DataFrame())

    # If fields is None, infer fields from geojson properties
    if fields is None:
        # Normalize input to a list of features
        if isinstance(geojson, dict) and "features" in geojson:
            features = geojson["features"]
        elif isinstance(geojson, list):
            features = geojson
        else:
            raise ValueError("geojson must be a FeatureCollection or list of features.")
        # Collect all property keys and infer types as string (or improve as needed)
        if features:
            sample_props = features[0].get("properties", {})
            fields = [FieldDef(name=k, type="string") for k in sample_props.keys()]
        else:
            fields = []

    logger.debug(f"{out_sr=}")
    feature_set = geojson_to_featureset(
        geojson=geojson, geometry_type=geometry_type, fields=fields, out_sr=out_sr
    )
    sdf = feature_set.sdf

    return sdf


def json_to_df(
    json: dict[str, Any] | list[dict[str, Any]],
    fields: list[dict[str, str]] | None = None,
) -> pd.DataFrame:
    """
    Convert JSON features to a DataFrame with enforced data types.

    Paramters:
        json (dict or list): A JSON FeatureCollection (dict) or a list of JSON feature dicts.
        fields (list[dict], optional): A list of dictionaries specifying field names and their desired data types.

    Returns:
        pd.DataFrame: A DataFrame with the specified column types.

    Raises:
        ValueError: If the json input is invalid.
    """

    logger.debug("Converting JSON to DataFrame...")

    # Extract features from a FeatureCollection if needed
    if isinstance(json, dict) and json.get("type") == "FeatureCollection":
        features = json.get("features", [])
    elif isinstance(json, list):
        features = json
    else:
        raise ValueError(
            "Invalid json input. Expected a FeatureCollection or list of features."
        )

    # Flatten properties and extract geometry
    records = []
    for feature in features:
        props = feature.get("properties", {})
        records.append(props)
    df = pd.DataFrame(records)

    # Apply data type mapping
    if fields and False:
        for field in fields:
            col = field.get("name")
            dtype = field.get("type").lower()
            if col in df.columns:
                try:
                    if dtype in ["int", "bigint", "integer", "int32", "int64"]:
                        df[col] = (
                            pd.to_numeric(df[col], errors="coerce")
                            .fillna(0)
                            .astype("int32")
                        )
                    elif dtype in ["float", "double"]:
                        df[col] = pd.to_numeric(df[col], errors="coerce")
                    elif dtype in ["str", "string"]:
                        df[col] = df[col].astype(str)
                    elif dtype == "bool":
                        df[col] = df[col].astype(bool)
                    else:
                        logger.warning(
                            f"Unsupported data type '{dtype}' for column '{col}'. Skipping conversion."
                        )
                except Exception as e:
                    raise ValueError(
                        f"Failed to convert column '{col}' to {dtype}: {e}"
                    )

    return df

def sdf_to_single_polygon_geojson(
    sdf: "pd.DataFrame"
) -> dict[str, Any] | None:
    """
    Converts a spatially enabled dataframe (SDF) to a single polygon GeoJSON geometry.

    Parameters:
        sdf (pd.DataFrame): The spatially enabled dataframe.

    Returns:
        dict or None: The GeoJSON geometry dictionary, or None if conversion fails.

    Raises:
        ValueError: If the SDF is empty or contains no geometry.
    """

    if sdf.empty:
        raise ValueError("sdf must contain at least one geometry.")

    if sdf.spatial.sr.wkid != 4326:  
        sdf = project_sdf(sdf, target_wkid=4326)      

    geom = sdf_to_single_geometry(sdf)
    return esri_json_to_geojson(geom.JSON, geom.geometry_type)

def project_arcgis_geometry(geom, source_wkid, target_wkid: int):

    if geom is None:
        logger.debug("Geometry is None, skipping reprojection.")
        return None

    if has_arcpy:            
        return geom.project_as({"wkid": target_wkid})

    try:
        from arcgis.geometry import Geometry
    except ImportError:
        raise ImportError("This function requires ArcGIS API for Python installed.")

    import numpy as np
    import shapely
    from pyproj import Transformer, CRS

    transformer = Transformer.from_crs(f"EPSG:{source_wkid}", f"EPSG:{target_wkid}", always_xy=True)

    shapely_geom = geom.as_shapely
    # shapely.transform, not the deprecated shapely.ops.transform (shapely 2.2).
    # include_z follows the geometry: a NaN z would make pyproj return NaN x/y.
    new_geom = shapely.transform(
        shapely_geom,
        lambda coords: np.column_stack(transformer.transform(*coords.T)),
        include_z=shapely_geom.has_z,
    )
    projected = Geometry.from_shapely(
        shapely_geometry=new_geom,
        spatial_reference={"wkid": target_wkid}
        )
    # from_shapely stores coordinates as tuples, which arcgis 2.4 then rejects
    # when reading .JSON; a JSON round trip turns them into lists.
    return Geometry(json.loads(json.dumps(dict(projected))))


def project_sdf(sdf, target_wkid=4326):
    """
    Reprojects a Spatially Enabled DataFrame (SDF).
    Uses arcpy if available, otherwise uses pyproj and shapely.

    Parameters
    ----------
    sdf : arcgis.features.GeoAccessor-enabled DataFrame
        The Spatially Enabled DataFrame to project.
    target_wkid : int, default=4326
        The EPSG/WKID code to project to (e.g., 4326 for WGS84).

    Returns
    -------
    sdf_projected : Spatially Enabled DataFrame
        A new SDF with geometries reprojected to the target CRS.
    """

    try:
        from arcgis.geometry import SpatialReference, Geometry
    except ImportError:
        raise ImportError("This function requires ArcGIS API for Python installed.")

    # Get source and target spatial references
    source_wkid = getattr(sdf.spatial.sr, "latestWkid", None) or getattr(sdf.spatial.sr, "wkid", None)

    if source_wkid == target_wkid:
        return sdf

    # Never change the caller's frame: both branches work on a copy.
    geometry_column = sdf.spatial.name
    sdf = sdf.copy()
    sdf.spatial.set_geometry(geometry_column)

    if has_arcpy:
        sdf.spatial.project({"wkid": target_wkid})
        return sdf

    sdf["SHAPE"] = sdf["SHAPE"].apply(project_arcgis_geometry, source_wkid=source_wkid, target_wkid=target_wkid)

    # Update spatial reference metadata
    sdf.spatial.set_geometry("SHAPE")
    sdf.spatial.sr = SpatialReference(target_wkid)

    return sdf


def arcgis_polygon_to_geojson(geom):
    """
    Converts an ArcGIS polygon geometry to a GeoJSON geometry.

    Parameters:
        geom: The ArcGIS polygon geometry object.

    Returns:
        dict: The GeoJSON geometry dictionary.
    """

    geom = project_arcgis_geometry(geom, geom.spatial_reference['wkid'], 4326)

    return esri_json_to_geojson(geom.JSON, geom.geometry_type)

def gdf_to_single_polygon_geojson(
    gdf: "gpd.GeoDataFrame",
) -> dict[str, Any] | None:
    """
    Converts a GeoDataFrame of polygons to a single GeoJSON geometry in WGS84.

    Parameters:
        gdf (gpd.GeoDataFrame): The GeoDataFrame containing only Polygon or MultiPolygon geometries.

    Returns:
        dict or None: The GeoJSON Polygon or MultiPolygon geometry dictionary.

    Raises:
        ValueError: If the GeoDataFrame is empty or contains non-polygon geometries.
        ImportError: If geopandas is not installed.
    """

    if gdf.empty:
        raise ValueError("gdf must contain at least one geometry.")

    if not all(gdf.geometry.type.isin(["Polygon", "MultiPolygon"])):
        raise ValueError("GeoDataFrame must contain only Polygon or MultiPolygon geometries.")

    # assume EPSG:4326 if no CRS is set (on a copy, not the caller's gdf)
    if gdf.crs is None:
        gdf = gdf.set_crs(epsg=4326)

    # Union all geometries into a single geometry
    single_geometry = gdf.union_all()
    if single_geometry.is_empty:
        raise ValueError("Resulting geometry is empty after union.")

    import geopandas as gpd
    gdf_single = gpd.GeoDataFrame(geometry=[single_geometry], crs=gdf.crs)
    geojson_str = gdf_single.to_json(to_wgs84=True)
    return json.loads(geojson_str)['features'][0]['geometry']


def gdf_to_single_extent_geojson(
    gdf: "gpd.GeoDataFrame",
) -> dict[str, Any] | None:
    """
    Converts a GeoDataFrame to a GeoJSON geometry representing the bounding box extent.

    Parameters:
        gdf (gpd.GeoDataFrame): The GeoDataFrame to process.

    Returns:
        dict or None: The GeoJSON geometry dictionary for the bounding box, or None if conversion fails.

    Raises:
        ValueError: If the GeoDataFrame is empty or has invalid extent.
        ImportError: If geopandas is not installed.
    """

    if gdf.empty:
        raise ValueError("GeoDataFrame must contain at least one geometry.")

    # Ensure CRS is EPSG:4326
    if gdf.crs is None:
        gdf = gdf.set_crs(epsg=4326)
    elif gdf.crs.to_epsg() != 4326:
        gdf = gdf.to_crs(epsg=4326)

    # Union all geometries into a single geometry
    single_geometry = gdf.union_all()
    if single_geometry.is_empty:
        raise ValueError("Resulting geometry is empty after union.")

    # Get bounding box coordinates
    minx, miny, maxx, maxy = single_geometry.bounds

    # Check if extent is valid (non-zero area)
    if minx == maxx or miny == maxy:
        raise ValueError("Geometry does not have a valid extent (zero width or height).")

    # Create bounding box polygon
    bbox_polygon = box(minx, miny, maxx, maxy)
    
    if not has_geopandas:
        raise ImportError("geopandas is not installed.")
    import geopandas as gpd
    # Convert to GeoDataFrame
    gdf_bbox = gpd.GeoDataFrame(geometry=[bbox_polygon], crs=gdf.crs)

    # Convert to GeoJSON geometry
    geojson_str = gdf_bbox.to_json()
    return json.loads(geojson_str)['features'][0]['geometry']


def get_data_type(obj: Any) -> str:
    """
    Determines if the object is a string, a GeoDataFrame (gdf), or an ArcGIS SEDF (sdf).

    Parameters:
        obj: The object to check.

    Returns:
        str: "str" if string, "geojson" if a GeoJSON geometry dictionary, "gdf" if
        GeoDataFrame, "sdf" if ArcGIS SEDF (a DataFrame with a geometry column),
        "ARCGIS_POLYGON" if an ArcGIS Polygon, or "unknown" if none match.
    """

    # Check for string
    if isinstance(obj, str):
        return "str"

    # Check for a GeoJSON geometry dictionary
    if isinstance(obj, dict) and isinstance(obj.get("type"), str) and (
        "coordinates" in obj or "geometries" in obj
    ):
        return "geojson"

    # Check for GeoDataFrame
    if has_geopandas:
        try:
            import geopandas as gpd

            if isinstance(obj, gpd.GeoDataFrame):
                return "gdf"
        except ImportError:
            pass

    # Check for ArcGIS SEDF (Spatially Enabled DataFrame)
    if arcgis_available():
        try:
            import pandas as pd
            from arcgis.features import GeoAccessor
            from arcgis.geometry import Polygon

            # With arcgis installed every DataFrame has a .spatial accessor,
            # so an SEDF is one whose accessor finds a geometry column.
            if isinstance(obj, pd.DataFrame):
                try:
                    if obj.spatial.name is not None:
                        return "sdf"
                except Exception:
                    pass
            if isinstance(obj, Polygon):
                return "ARCGIS_POLYGON"
        except ImportError:
            pass

    return "unknown"


def unsupported_geometry_error(name: str, obj: Any, supported: str) -> TypeError:
    """
    Build the TypeError raised when a spatial filter argument is not recognised.

    Parameters:
        name (str): The argument name, such as "filter_geometry".
        obj: The value that was passed.
        supported (str): A description of the supported types.

    Returns:
        TypeError: The error to raise.
    """

    return TypeError(
        f"Unsupported {name} type: {type(obj).__name__}. Expected {supported}."
    )


def get_default_output_format() -> str:
    """
    Return a default output format based on which packages are available.

    Returns:
        str: "sdf" if arcgis is installed, "gdf" if geopandas is installed, otherwise "json".
    """

    if arcgis_available():
        return "sdf"
    if has_geopandas:
        return "gdf"
    return "json"


def sdf_to_single_geometry(sdf: "pd.DataFrame") -> Any:
    """
    Unions all geometries in a spatially enabled dataframe into a single geometry.

    Parameters:
        sdf (pd.DataFrame): The spatially enabled dataframe.

    Returns:
        Any: The resulting single geometry object.
    """

    import pandas as pd
    from arcgis.features import GeoAccessor

    geoms = sdf[sdf.spatial.name]
    union_geom = geoms.iloc[0]
    for geom in geoms.iloc[1:]:
        union_geom = union_geom.union(geom)
    return union_geom


def esri_json_to_geojson(esri_json: dict, geom_type: str) -> dict:
    """
    Convert an Esri JSON geometry (Polygon, Polyline, Point, MultiPoint) to GeoJSON format.

    Parameters:
        esri_json (dict): The Esri JSON geometry dictionary.
        geom_type (str): The geometry type ("point", "multipoint", "polyline", "polygon")

    Returns:
        dict: The equivalent GeoJSON geometry dictionary.

    Raises:
        ValueError: If the geometry type is not supported or the input is invalid.
    """
    VALID_GEOM_TYPES = ("point", "multipoint", "polyline", "polygon")
    geom_type = geom_type.lower()

    if isinstance(esri_json, str):
        esri_json = json.loads(esri_json)

    if not isinstance(esri_json, dict) or geom_type not in VALID_GEOM_TYPES:
        raise ValueError("Invalid Esri JSON geometry.")

    if geom_type == "point":
        return {
            "type": "Point",
            "coordinates": [esri_json["x"], esri_json["y"]],
        }
    elif geom_type == "multipoint":
        return {
            "type": "MultiPoint",
            "coordinates": esri_json["points"],
        }
    elif geom_type == "polyline":
        # Esri JSON uses "paths" for polylines
        return {
            "type": "MultiLineString" if len(esri_json["paths"]) > 1 else "LineString",
            "coordinates": (
                esri_json["paths"]
                if len(esri_json["paths"]) > 1
                else esri_json["paths"][0]
            ),
        }
    elif geom_type == "polygon":
        return _esri_rings_to_geojson(esri_json["rings"])
    else:
        raise ValueError(f"Unsupported geometry type: {geom_type}")


def _esri_rings_to_geojson(rings: list) -> dict:
    """
    Converts Esri JSON polygon rings to a GeoJSON Polygon or MultiPolygon.

    Esri JSON lists every ring of a multipart polygon in one `rings` array:
    clockwise rings are outer rings and anticlockwise rings are holes. Each
    hole is assigned to the outer ring that contains it. The result follows
    RFC 7946: outer rings anticlockwise, holes clockwise.
    """
    import shapely
    from shapely.geometry import LinearRing, MultiPolygon, Polygon
    from shapely.geometry.polygon import orient

    shells, holes = [], []
    for ring in rings:
        (holes if LinearRing(ring).is_ccw else shells).append(ring)
    if not shells:
        # Not valid Esri JSON; treat every ring as an outer ring.
        shells, holes = holes, []

    shell_polygons = [Polygon(shell) for shell in shells]
    shell_holes = [[] for _ in shells]
    for hole in holes:
        point = Polygon(hole).representative_point()
        for i, shell_polygon in enumerate(shell_polygons):
            if shell_polygon.contains(point):
                shell_holes[i].append(hole)
                break
        else:
            raise ValueError("An Esri polygon hole is not inside any outer ring.")

    polygons = [
        orient(Polygon(shell, shell_holes[i]), sign=1.0)
        for i, shell in enumerate(shells)
    ]
    geom = polygons[0] if len(polygons) == 1 else MultiPolygon(polygons)
    return json.loads(shapely.to_geojson(geom))


EXPORT_EXTENT_MAX_VERTICES = 1000


def export_extent_geojson(geojson: dict) -> dict:
    """
    Prepares a GeoJSON geometry, in WGS84, for the export API `extent`.

    The Koordinates export API accepts a Polygon or MultiPolygon of no more
    than 1,000 vertices, and requires clockwise outer rings: it reads an
    anticlockwise ring as crossing the antimeridian, so the extent covers a
    different area. This is the opposite of RFC 7946.

    Parameters:
        geojson (dict): A GeoJSON Polygon or MultiPolygon geometry in WGS84.

    Returns:
        dict: The geometry with every outer ring clockwise and every hole
        anticlockwise.

    Raises:
        ValueError: If the geometry is not a Polygon or MultiPolygon, is empty,
            or has more than 1,000 vertices.
    """
    import shapely
    from shapely.geometry import MultiPolygon, Polygon, shape
    from shapely.geometry.polygon import orient

    geom = shape(geojson)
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


@lru_cache(maxsize=None)
def crs_is_north_first(srid: int) -> bool:
    """
    Reports whether a CRS lists north (or latitude) as its first axis.

    The answer comes from the EPSG definition of the CRS, through pyproj.
    For example, EPSG:4326 and EPSG:2193 are north first; EPSG:3857 and the
    UTM zones are east first.

    Parameters:
        srid (int): The EPSG code of the CRS.

    Returns:
        bool: True if the first axis points north or south.
    """
    from pyproj import CRS

    first_axis = CRS.from_epsg(srid).axis_info[0]
    return first_axis.direction.lower() in ("north", "south")


def swap_xy(geom):
    """
    Returns a copy of a shapely geometry with each x and y swapped.

    Parameters:
        geom (shapely.geometry.base.BaseGeometry): The geometry.

    Returns:
        shapely.geometry.base.BaseGeometry: The geometry with swapped axes.
    """
    import shapely

    return shapely.transform(geom, lambda coords: coords[:, ::-1])


def _cql_bbox(bounds: tuple, geometry_field: str, srid: int) -> str:
    """
    Formats (min x, min y, max x, max y) bounds as a CQL bbox in the axis
    order of the layer's native CRS.
    """
    min_x, min_y, max_x, max_y = (float(v) for v in bounds)
    if crs_is_north_first(srid):
        return f"bbox({geometry_field},{min_y},{min_x},{max_y},{max_x})"
    return f"bbox({geometry_field},{min_x},{min_y},{max_x},{max_y})"


def _cql_spatial_filter(
    geom, geometry_field: str, srid: int, spatial_rel: str
) -> str:
    """
    Formats a shapely geometry, already in the layer's native CRS, as a CQL
    spatial predicate with WKT in the axis order of that CRS.
    """
    if geom.is_empty:
        raise ValueError("Resulting geometry is empty after union.")

    if crs_is_north_first(srid):
        geom = swap_xy(geom)
    return f"{spatial_rel}({geometry_field},{geom.wkt})"


def _normalise_spatial_rel(spatial_rel: str | None) -> str:
    if spatial_rel is None:
        spatial_rel = "INTERSECTS"
    spatial_rel = spatial_rel.upper()
    if spatial_rel not in VALID_SPATIAL_RELATIONSHIPS:
        raise ValueError(f"Invalid spatial_rel parameter supplied: {spatial_rel}")
    return spatial_rel


def _combine_cql(spatial_filter: str, cql_filter: str | None) -> str:
    if cql_filter is None or cql_filter == "":
        return spatial_filter
    return f"{spatial_filter} AND {cql_filter}"


def _gdf_to_native_crs(gdf: "gpd.GeoDataFrame", srid: int) -> "gpd.GeoDataFrame":
    if gdf.crs is None:
        gdf = gdf.set_crs(epsg=srid)
    elif gdf.crs.to_epsg() != srid:
        gdf = gdf.to_crs(epsg=srid)
    return gdf


def _sdf_to_native_shapely(sdf: "pd.DataFrame", srid: int):
    """
    Projects an SDF to the layer's native CRS and returns the union of its
    geometries as one shapely geometry.
    """
    import shapely

    source_wkid = getattr(sdf.spatial.sr, "latestWkid", None) or getattr(
        sdf.spatial.sr, "wkid", None
    )
    if source_wkid != srid:
        sdf = project_sdf(sdf, target_wkid=srid)
    geoms = [g.as_shapely for g in sdf[sdf.spatial.name] if g is not None]
    return shapely.union_all(geoms)


def bbox_gdf_into_cql_filter(
    gdf: "gpd.GeoDataFrame", geometry_field: str, srid: int, cql_filter: str = None
):
    """
    Constructs a CQL filter string with a bounding box from a GeoDataFrame.

    The bounding box is computed in the layer's native CRS (`srid`) and written
    in that CRS's EPSG axis order.

    Parameters:
        gdf (gpd.GeoDataFrame): The GeoDataFrame containing only Polygon or MultiPolygon geometries.
        geometry_field (str): The name of the geometry field in the target database or service.
        srid (int): The EPSG code of the layer's native CRS.
        cql_filter (str, optional): An existing CQL filter string to combine with the bbox.

    Returns:
        str: The constructed CQL filter string.

    Raises:
        ValueError: If the GeoDataFrame contains non-polygon geometries.
    """

    if not all(gdf.geometry.type.isin(["Polygon", "MultiPolygon"])):
        raise ValueError("gdf must contain only Polygon or MultiPolygon geometries.")
    gdf = _gdf_to_native_crs(gdf, srid)
    bbox = _cql_bbox(gdf.total_bounds, geometry_field, srid)
    return _combine_cql(bbox, cql_filter)


def geom_gdf_into_cql_filter(
    gdf: "gpd.GeoDataFrame",
    geometry_field: str,
    srid: int,
    spatial_rel: str = None,
    cql_filter: str = None,
):
    """
    Constructs a CQL filter string with a geometry filter from a GeoDataFrame.

    The geometry is projected to the layer's native CRS (`srid`) and written as
    WKT in that CRS's EPSG axis order.

    Parameters:
        gdf (gpd.GeoDataFrame): The GeoDataFrame containing only Polygon geometries.
        geometry_field (str): The name of the geometry field in the target database or service.
        srid (int): The EPSG code of the layer's native CRS.
        spatial_rel (str, optional): The spatial relationship (e.g., 'INTERSECTS', 'WITHIN'). Defaults to 'INTERSECTS'.
        cql_filter (str, optional): An existing CQL filter string to combine with the geometry filter.

    Returns:
        str: The constructed CQL filter string.

    Raises:
        ValueError: If the spatial relationship is invalid or the union is empty.
    """

    spatial_rel = _normalise_spatial_rel(spatial_rel)
    gdf = _gdf_to_native_crs(gdf, srid)
    spatial_filter = _cql_spatial_filter(
        gdf.union_all(), geometry_field, srid, spatial_rel
    )
    return _combine_cql(spatial_filter, cql_filter)


def bbox_sdf_into_cql_filter(
    sdf: "pd.DataFrame", geometry_field: str, srid: int, cql_filter: str = None
):
    """
    Constructs a CQL filter string with a bounding box from a Spatially Enabled DataFrame (SDF).

    The bounding box is computed in the layer's native CRS (`srid`) and written
    in that CRS's EPSG axis order.

    Parameters:
        sdf (pd.DataFrame): The spatially enabled dataframe.
        geometry_field (str): The name of the geometry field in the target database or service.
        srid (int): The EPSG code of the layer's native CRS.
        cql_filter (str, optional): An existing CQL filter string to combine with the bbox.

    Returns:
        str: The constructed CQL filter string.
    """

    geom = _sdf_to_native_shapely(sdf, srid)
    bbox = _cql_bbox(geom.bounds, geometry_field, srid)
    cql_filter = _combine_cql(bbox, cql_filter)
    logger.debug(f"Constructed bbox CQL filter from sdf: {cql_filter}")
    return cql_filter


def geom_sdf_into_cql_filter(
    sdf: "pd.DataFrame",
    geometry_field: str,
    srid: int,
    spatial_rel: str = None,
    cql_filter: str = None,
):
    """
    Constructs a CQL filter string with a geometry filter from a Spatially Enabled DataFrame (SDF).

    The geometry is projected to the layer's native CRS (`srid`) and written as
    WKT in that CRS's EPSG axis order.

    Parameters:
        sdf (pd.DataFrame): The spatially enabled dataframe.
        geometry_field (str): The name of the geometry field in the target database or service.
        srid (int): The EPSG code of the layer's native CRS.
        spatial_rel (str, optional): The spatial relationship (e.g., 'INTERSECTS', 'WITHIN'). Defaults to 'INTERSECTS'.
        cql_filter (str, optional): An existing CQL filter string to combine with the geometry filter.

    Returns:
        str: The constructed CQL filter string.

    Raises:
        ValueError: If the spatial relationship is invalid or the union is empty.
    """

    spatial_rel = _normalise_spatial_rel(spatial_rel)
    geom = _sdf_to_native_shapely(sdf, srid)
    spatial_filter = _cql_spatial_filter(geom, geometry_field, srid, spatial_rel)
    return _combine_cql(spatial_filter, cql_filter)


def count_vertices(geom) -> int:
    """
    Count the total number of coordinate vertices in any geometry.
    """

    logger.debug(f"Count geom, geom type is: {type(geom)}")

    from shapely import count_coordinates
    from shapely.geometry.base import BaseGeometry

    if isinstance(geom, BaseGeometry):
        return count_coordinates(geom)
    if arcgis_available():
        from arcgis.geometry import Geometry
        if isinstance(geom, Geometry):
            return geom.point_count

    raise TypeError('Unable to count vertices of unknown geometry')

