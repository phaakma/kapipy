# Backends

A backend is the library kapipy converts a query result into. kapipy parses each response once; you pick the output when you read it.

| Backend | Shortcut | Object | Install |
|---|---|---|---|
| `"pandas"` | `.df` | `pandas.DataFrame`, attributes only | included |
| `"geopandas"` | `.gdf` | `GeoDataFrame` | `kapipy[geopandas]` |
| `"arcgis"` | `.sdf` | spatially enabled DataFrame | `kapipy[arcgis]` or a Pro clone |

See [Installation](installation.md) for installing them and for `kapipy.backends.available()`.

!!! warning "Provisional"
    The backends package and its contract are provisional until kapipy 1.0 and may change in a 0.x release.

## Choosing an output with `to()`

`.df`, `.gdf` and `.sdf` are permanent shortcuts for `to("pandas")`, `to("geopandas")` and `to("arcgis")`.

```python
response = itm.query()
gdf = response.to("geopandas")   # same as response.gdf
```

`to()` also accepts the name of any backend added with `kapipy.backends.register`. An unknown name raises `ValueError` listing the registered names. A backend whose library is missing raises `BackendUnavailable`. Results are cached per name.

`CropFeature` has the same `to()`, `.gdf` and `.sdf`.

## Column types

!!! note "New in 0.5"
    `.df`, `.gdf` and `.sdf` now share one set of dtypes, taken from the item's fields. Before 0.5, `.df` and `.gdf` were untyped and every `.sdf` attribute was a string.

| Field type | Column dtype |
|---|---|
| integer, bigint | `Int64` (nullable; a missing value is never 0) |
| float | `float64` |
| string | `string` |
| boolean | `boolean` (nullable) |
| date | `datetime64[us]` |
| datetime | `datetime64[us, UTC]` if the values carry an offset, otherwise `datetime64[us]` |

A field whose values cannot be read as its type becomes a `string` column and a warning is logged. Columns follow the item's field order, and a column with no values is still present. A changeset's `__change__` column is a string.

`.sdf` also has an `OBJECTID` column (numbered from 1) and a final `SHAPE` column.

## Tables have no geometry

A table has no geometry, so `.gdf` and `.sdf` on a table return a plain `pandas.DataFrame` with the same columns as `.df`. They do not raise.

## Memory

A response holds its raw GeoJSON payload, plus each format you read from it. Reading `.df`, `.gdf` and `.sdf` from one large response keeps all three in memory. Read only what you need, and drop the response when you are done.

## Spatial filters

`query()` and `export()` take `bbox_geometry` and `filter_geometry`. Both accept:

- a GeoDataFrame or GeoSeries
- a spatially enabled DataFrame or an ArcGIS geometry
- a shapely geometry, or any object with `__geo_interface__`
- a GeoJSON geometry dictionary (EPSG:4326)
- a `CropFeature` (EPSG:4326)

The last three need no geopandas or arcgis. kapipy reprojects the filter to the layer's CRS with pyproj, never arcpy.

### `filter_crs=`

`filter_crs` states the CRS of the filter geometry, as anything `pyproj.CRS.from_user_input` accepts, such as `2193` or `"EPSG:2193"`:

```python
from shapely.geometry import box

response = itm.query(bbox_geometry=box(1748000, 5427000, 1750000, 5429000), filter_crs=2193)
```

- A frame or ArcGIS geometry that has its own CRS keeps it. A different `filter_crs` raises `ValueError`.
- A GeoJSON dictionary is EPSG:4326, which `filter_crs` can override.
- `filter_crs` without a filter geometry raises `ValueError`.
- A geometry with no CRS and no `filter_crs` is assumed to be in the layer's CRS for `query()` and EPSG:4326 for `export()`, with a `FutureWarning`. From 1.0 this raises `ValueError`.

### Legacy coordinate systems

Reprojection uses pyproj, so a filter gives the same result with or without ArcGIS Pro. For most CRSs this matches arcpy to well under a millimetre. For a legacy CRS such as NZMG (EPSG:27200), pyproj and arcpy can choose different datum transformations and differ by a few metres, up to about 190 m. If that matters, reproject the filter yourself and pass the result.

kapipy turns off PROJ network access while it chooses a transformation, so results do not depend on downloaded grids. The transformation it chose is logged at DEBUG on `kapipy._geometry`.
