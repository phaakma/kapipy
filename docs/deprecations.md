# Deprecations

Deprecated APIs keep working until their removal release and emit a warning that links to their row on this page. The warning names the replacement.

| API | Kind | Deprecated in | Removal | Replacement | Notes |
|---|---|---|---|---|---|
| <a id="gisk-get"></a>`GISK.get` | method | 0.5.0 | 1.0.0 | `GISK.content` and the item methods | Raw requests go through the GISK's own HTTP client, which is internal. Errors raise the `kapipy.custom_errors` exceptions. Emits `DeprecationWarning`. |
| <a id="has-arcgis"></a>`kapipy.gis.has_arcgis` | module attribute | 0.5.0 | 1.0.0 | `kapipy.backends.available()` | `available()["arcgis"] == "available"`. Like the flag, it checks that `arcgis.features.GeoAccessor` imports; a broken install reports `"broken: <reason>"`. Emits `DeprecationWarning`. |
| <a id="has-arcpy"></a>`kapipy.gis.has_arcpy` | module attribute | 0.5.0 | 1.0.0 | `importlib.util.find_spec("arcpy") is not None` | arcpy is not a backend, so `available()` does not list it. Its only use was `apply_changes`, which now imports arcpy when called and raises `ImportError` without it. Emits `DeprecationWarning`. |
| <a id="has-geopandas"></a>`kapipy.gis.has_geopandas` | module attribute | 0.5.0 | 1.0.0 | `kapipy.backends.available()` | `available()["geopandas"] == "available"`. Unlike the flag, it also checks that geopandas imports. Emits `DeprecationWarning`. |
| <a id="filter-no-crs"></a>A filter geometry with no CRS | behaviour | 0.5.0 | 1.0.0 | `filter_crs=` on `query()` and `export()` | A `bbox_geometry` or `filter_geometry` with no CRS of its own (a GeoDataFrame with no CRS, a shapely geometry, a `__geo_interface__` object), passed without `filter_crs=`. `query()` assumes the layer's native CRS and `export()` assumes EPSG:4326, as before. From 1.0 this raises `ValueError`. A GeoJSON dict and a `CropFeature` are EPSG:4326 and do not warn. Emits `FutureWarning`. |
