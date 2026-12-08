# Backends convert from a core-owned feature table, and core owns all geometry work with pyproj

Kapipy used to keep paired functions for each dataframe library (`geojson_to_gdf` / `geojson_to_sdf`, `geom_gdf_into_cql_filter` / `geom_sdf_into_cql_filter`, and so on). Each pair did reprojection, union and CQL building its own way, and the SEDF copy reprojected with arcpy when arcpy was present. We decided on two things:

- **One neutral result.** Core parses the WFS GeoJSON once into a **feature table**: typed attribute columns using **logical field types**, a shapely geometry array (absent for tables), and an EPSG code. Every backend builds its native object from the feature table and never sees raw GeoJSON.
- **One geometry engine.** Core does all filter and extent geometry work with shapely and pyproj, in every environment. That covers union, reprojection, bounds, vertex counts, axis order, CQL/WKT and export-extent orientation. Backends only convert. On the inbound side, a backend hands core (shapely geometries, a CRS in any form `pyproj.CRS.from_user_input` accepts).

pyproj is used even when arcpy is installed. ADR 0001 requires the same filter to produce the same CQL string, because the filter signature hashes it. When the engine changes with the environment, the CQL changes too. For NZGD49 (EPSG:27200), arcpy with no named transformation differed from pyproj by about 190 m.

## Considered options

- **GeoJSON plus an EPSG code as the neutral form:** the least code. Rejected because building arcgis geometries from GeoJSON dicts silently reports EPSG:4326 (tested on arcgis 2.4.4 with and without arcpy), and in the arcpy environment setting the real CRS afterwards turned the coordinates into NaN. Today's SEDF path gives the right CRS only because the FeatureSet-level `spatial_reference` overrides each geometry's value.
- **A GeoArrow table as the neutral form:** this is where the ecosystem is heading, and it suits polars and DuckDB. Rejected for now because it adds pyarrow as a dependency, and arcgis loses or mislabels the CRS on its own Arrow round trip. The feature table can gain an Arrow export later without changing the geopandas or arcgis backends.
- **arcpy reprojection when available:** rejected, for the CQL determinism reason above.

## Consequences

- The arcgis backend builds geometries with `Geometry.from_shapely(..., spatial_reference=...)` and sets `df.spatial.sr` explicitly. It never relies on a `spatialReference` key inside a GeoJSON dict. Rings come back reordered to clockwise, but the geometry is unchanged.
- Filter coordinates for legacy CRSs depend on which PROJ grids are installed (about 2–3 m for NZGD49). Under ADR 0001 a changed CQL string only causes a full re-query, so this is documented, not pinned.
- Turning field typing on for `.df` and `.gdf` changes their dtypes in 0.5. It is a bug fix and goes in the changelog.
- A later DuckDB staging store would change only how the feature table is produced, not the backends.
- A stub polars-st backend and a stub DuckDB backend, built without pyarrow, both implemented the contract without any change to core. Columnar backends need one dtype per column, so time zones are decided per column: a `datetime` column is UTC-aware if any of its values has an offset. The feature table's own constructor validates and normalises its input, so producers other than the WFS parser can build one.
