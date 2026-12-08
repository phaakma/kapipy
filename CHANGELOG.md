# Changelog

All notable changes to kapipy are recorded in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).
Changes to internal modules are listed under **Changed** and tagged "(internal)".

## Unreleased

### Added

- `GISK.close()` and context-manager support (`with GISK(...) as gis:`), which close the GISK's HTTP client.
- `GISK(timeout=...)` sets the HTTP timeout. The default is `httpx.Timeout(connect=15, read=90, write=30, pool=10)`. `GISK(transport=...)` (keyword-only) passes an `httpx` transport to the client, for example `httpx.MockTransport` in tests.
- `KapipyError`, the base class of every exception kapipy raises on purpose: `HTTPError` and its subclasses, `ExportError` and `UnknownItemTypeError`.
- `RateLimited` (HTTP 429, with a `retry_after` attribute) and `TransportError` (a network error or timeout, with no response). `TransportError` is a subclass of `ServerError`, so `except ServerError` still catches it; `RateLimited` is a direct subclass of `HTTPError`.
- Every `HTTPError` carries `status`, `url` (which never contains the API key) and `body`, the first 500 characters of the response.
- Built-in retries for idempotent reads (GETs and WFS GetFeature POSTs) on network errors, timeouts and 429, 502, 503 and 504 responses, with exponential backoff and jitter. `GISK(max_retries=3)` sets the number of retries; `0` turns them off. A `Retry-After` header, in seconds or as an HTTP date, is honoured up to 60 s; a longer one stops retrying at once and raises `RateLimited` (for a 429) or `ServerError` (for a 502, 503 or 504), with `retry_after` set. Export requests are never retried, so a retry cannot create a duplicate job.
- A Deprecations page in the documentation. Each deprecation warning links to its row.
- `query(..., overlap=timedelta(...))` on layers and tables starts an `AUDIT_MANAGER` changeset this much earlier, to allow for ingestion lag (LINZ advises a day). It is off by default, and some changes are then returned twice. It raises `ValueError` unless `from_time="AUDIT_MANAGER"`.
- The audit table has two new columns: `window_end` (the UTC instant up to which a fetch covered changes, as timezone-aware ISO text with microseconds) and `filter_signature` (a SHA-256 of the base type name, final CQL filter and bbox; NULL for exports and capped queries). The schema version is kept in `PRAGMA user_version` (now 1), and there is an index on `(item_id, filter_signature, window_end)`.
- `kapipy.backends` (provisional until 1.0; ADR 0002) with `FeatureTable`, its `Column` type and `LOGICAL_TYPES`. A `FeatureTable` is the neutral form of a query result that backends will convert from. It holds typed attribute columns (logical types `integer`, `float`, `string`, `boolean`, `date`, `datetime`), an optional array of shapely geometries and an EPSG code. The constructor checks column lengths, logical types and values, and normalises datetimes per column: if any value has an offset, the column becomes UTC, and naive values in it are taken to be UTC with a WARNING. `WFSResponse.df` and `.gdf` are built from it (B25).
- A backend registry in `kapipy.backends` (provisional until 1.0; ticket 008): `register(backend, *, priority=None, replace=False)`, `unregister(name)`, `available()` and the `Backend` protocol. `available()` reports each backend as `"available"`, `"not installed"` or `"broken: <reason>"`; it imports each installed library, so it can take seconds with arcgis installed. The built-in backends are `"pandas"`, `"geopandas"` and `"arcgis"` (B26). Nothing is imported or checked at `import kapipy`; each backend is checked on first use and the answer cached.
- `BackendUnavailable` (in `kapipy.custom_errors`, re-exported from `kapipy.backends`), raised when `.gdf` or `.sdf` is asked for and geopandas or arcgis is not installed or fails to import. It names the backend, the reason (the import error is chained) and the fix. It subclasses `KapipyError`, `ImportError` and `ValueError`, so existing `except ValueError` handlers keep working; `ValueError` is dropped from its bases in 1.0.

### Changed

- **`from_time="AUDIT_MANAGER"` now continues from the latest baseline** (B23, finding 19; ADR 0001): the last successful, uncapped WFS query of the same item with the same filter signature. It starts at that query's window end (for a changeset, the `to` it sent; for a full query, the moment before its first page), so consecutive changesets have no gap and no overlap. Before, it started at the `request_time` of the item's latest audit record of any kind, including exports, capped queries and queries with another filter, so a changeset could silently miss changes. With no baseline, a full query runs, logged at INFO, and `response.is_changeset` is `False`.
- **After upgrading, the first `AUDIT_MANAGER` query of each item runs a full query once.** `enable_auditing` migrates an existing audit database in place: it adds the new columns, backfills `window_end` from `request_time`, and leaves `filter_signature` NULL on old rows, because they do not record whether a query was capped. From then on the chain is exact. Going back to 0.4.x is not supported: 0.4.x still runs on a migrated database, but its rows have no signature, so after returning to 0.5 the chain restarts from the last 0.5 baseline and fetches those changes again.
- Audit records are written only after a successful request. A failed WFS download writes no row.
- `GISK.reset()` rebuilds the audit manager with the same settings (`enabled`, `folder`, `retain_data`) and leaves the audit database alone (finding 26).
- The `from` that `AUDIT_MANAGER` sends, and the default `to_time`, are naive UTC ISO text that always has microseconds (`2026-01-01T00:00:00.000000`). Before, the `from` had whole seconds. Times you pass are still sent unchanged.
- (internal) Characterisation pins updated for B23: the audit rows gain `window_end` and `filter_signature`, and the `AUDIT_MANAGER` `from` has microseconds. New tests cover baseline chaining, overlap, records that are never baselines, the migration of a 0.4.3 database, and `reset()`.
- HTTP errors now raise kapipy exceptions mapped from the status: 400 → `BadRequest`, 401 and 403 → `Unauthorized`, 404 → `NotFound`, 429 → `RateLimited`, other errors → `ServerError`, no response → `TransportError`. A raw `httpx.HTTPStatusError` or `httpx.RequestError` no longer reaches callers. Code that caught those should catch `kapipy.custom_errors.HTTPError` (or a subclass) instead. A WFS query that fails with 401, 403 or 404 now raises `Unauthorized` or `NotFound` instead of `BadRequest`. An export validation that fails with 5xx raises `ServerError`. Validation 4xx failures still raise `ValueError`, and failed export requests still raise `ExportError`, now chained to the HTTP error.
- kapipy no longer sets the `httpx` logger to WARNING when it is imported. It logs its own requests at DEBUG on `kapipy.session_manager`, without the key. To quieten httpx's INFO request lines, add `logging.getLogger("httpx").setLevel(logging.WARNING)` to your script.
- `JobResult.download` writes to `<name>.zip.part` and renames the file when the download completes, so a failed download no longer leaves a truncated `.zip`. The SHA-256 is computed while streaming, and a dropped connection restarts the download once (finding 23).
- `ContentManager.download` carries on past a job that fails, stores the exception on the job's new `download_error` attribute, and after the last job raises one `ExportError` listing the failed jobs. Before, the first failure stopped the batch. It no longer sleeps after the last job (finding 24).
- `tenacity` is no longer a dependency.
- Requests send the User-Agent `kapipy/<version> httpx/<version>`.
- (internal) One HTTP path (B20, findings 25 and 1). `SessionManager` holds one lazily created `httpx.Client` per `GISK`. `wfs_utils`, `export` and `JobResult` take the session instead of the API key, and the module-level client in `wfs_utils` is gone. An origin-scoped `httpx.Auth` adds the key only to requests for the portal's own scheme, host and port, so a download redirected to file storage, or a URL on another host, never receives it. A job download is now one streamed GET through the session, where before it fetched the file once and then streamed it again.
- (internal) The `GISK.get` deprecation test compares file paths case-insensitively on Windows, where the drive letter can be `c:` or `C:`.
- (internal) One query path (B22, finding 29). `VectorItem.query` and `TableItem.query` call the template method `BaseItem._run_wfs_query`, which resolves the changeset window, chooses the type name, downloads, writes the audit record and returns the `WFSResponse`. Its steps are pure helpers in `kapipy._query` (`resolve_changeset_window`, `type_name_for`, `build_audit_record` and the `AuditRecord` dataclass). Query and audit behaviour is unchanged. `download_wfs_data` now returns only `{"geojson" or "file_path", "totalFeatures"}`; the request metadata for the audit record is built by the query layer, and `wfs_request_params` gives the parameters a download sends. The dead `or` after the `srsName` argument is gone (finding 28).
- (internal) Retry is a private loop in `SessionManager` (B21), with an injectable `sleep` for tests. The stale `download_async` docstring is gone.
- (internal) A deprecation helper with one message template, and a test that every anchor it uses exists on the Deprecations page.
- (internal) The test workflow also runs `mkdocs build --strict` on Linux.
- (internal) CI rework (B17). `ci.yml` replaces `test-develop.yml`: it builds the sdist and wheel once, and each test job installs `kapipy[<extra>]` from the wheel with the locked dependencies (`uv sync --extra`, no more `uv add`): core and geopandas on Python 3.10 and 3.13, arcgis (no arcpy) on 3.11 and 3.13 on Ubuntu and 3.13 on Windows. It also runs `ruff check` and the docs build, on pushes and PRs to `develop` and `main`. The release workflow runs this matrix on the wheel it publishes, through `workflow_call`.
- (internal) The lock file pins arcgis 2.4.4 (and so pandas 3.0) on Python 3.11+, through a `[tool.uv]` constraint. arcgis 2.4.3 cannot import `GeoAccessor` on Python 3.12+ (it imports `distutils`). Python 3.10 keeps pandas 2.3. Package metadata is unchanged.
- (internal) A nightly live-test workflow and a weekly canary against the latest unpinned arcgis and pandas. Neither blocks a merge; a failure opens or updates an issue.
- (internal) `ruff` is pinned in the dev dependencies, with a `[tool.ruff]` config that selects ruff's classic default rules (`E4`, `E7`, `E9`, `F`). The existing errors are fixed, apart from unused imports and forward references in the modules the 0.5 refactor rewrites, which have per-file ignores.
- (internal) Tests: kapipy's own `DeprecationWarning` and `FutureWarning` are errors, replacing the blanket ignore of every `DeprecationWarning`. `pytest-socket` blocks the network in every test except live ones. `pytest-cov` reports coverage in CI, with no threshold.
- (internal) Characterisation tests (B18) pin what `query()` returns as `.df`, `.gdf` and `.sdf` (columns, logical dtypes, CRS and row count) and the CQL sent for `bbox_geometry=` and `filter_geometry=`, against recorded LINZ responses: rail stations (EPSG:2193), a table, and a layer in EPSG:4326. The fixtures are in `tests/fixtures/linz/`, and a live test with `--record-fixtures` re-records them.
- (internal) Characterisation tests (B19) pin the JSON body `export()` sends (items, formats, CRS and the clockwise WGS84 extent), the changeset request `query()` sends (`-changeset` type name, `viewparams` window, default `to_time`, `from_time="AUDIT_MANAGER"`), and every column of the audit record for queries, changesets and exports. Export and changeset requests get canned answers; the item metadata is replayed from the recorded LINZ fixtures.
- `numpy` is declared as a dependency. kapipy imports it directly; pandas and shapely already installed it.
- (internal) A WFS GeoJSON parser (`kapipy._wfs_geojson`) builds a `FeatureTable` from a response and the item's field definitions (B24). Portal types map to logical types (`bigint` → integer, `numeric` → float; an unknown type → string, with a WARNING). A value that cannot be read as its field's type turns the whole field into string, with a WARNING. Properties the field definitions do not list, such as a changeset's `__change__`, are kept as strings. It is not wired in yet.
- (internal) GitHub Actions moved to versions that run on Node.js 24: `actions/checkout@v5`, `actions/setup-python@v6`, `actions/upload-artifact@v6`, `actions/download-artifact@v7` and `astral-sh/setup-uv@v7`.
- **`.df` and `.gdf` columns are now typed from the item's fields** (finding 30; ADR 0002). Before, every type mapping was switched off. Integers (`integer` and `bigint`) are nullable `Int64`, floats `float64`, strings `string`, booleans nullable `boolean`, dates `datetime64[us]` and datetimes `datetime64[us, UTC]` when they carry an offset (`datetime64[us]` otherwise). A missing integer stays missing; it never becomes 0. A field whose values cannot be read as its type stays a `string` column, logged at WARNING. Columns follow the item's field order; a column with no values in the response is still present, as a typed column of nulls.
- `.df` and `.gdf` are built through the pandas and geopandas backends from a `FeatureTable`, not from the GeoJSON directly. `.gdf` without geopandas raises `BackendUnavailable` (a `ValueError`, as before).
- (internal) Characterisation pins updated for B25: the basepoints layer's empty string columns are `string` in `.df` and `.gdf` (they were untyped, all-null columns), and `.gdf` on a table is pinned as a `DataFrame`. New tests: the backend contract suite (`tests/backends/test_contract.py`, pandas and geopandas), the registry with a fake backend, the deprecated-flag warnings, and a check that `import kapipy` imports neither geopandas nor arcgis. Tests skip by backend with a `backend(name)` marker and fixture instead of the `has_*` flags.
- **`.sdf` is built by the new arcgis backend** (B26; ADR 0002), from a `FeatureTable`, with `Geometry.from_shapely` per row and `spatial.sr` set explicitly. It no longer goes through an ArcGIS `FeatureSet`. Its attribute columns now have the same dtypes as `.df`: before, every attribute was a string, including `integer`, `bigint` and `datetime` fields (finding 47). It keeps the `OBJECTID` column (int64, numbered from 1) that the FeatureSet route added, before the `SHAPE` geometry column, which is still last; a field already named `OBJECTID` is kept as it is. arcpy is not used. Written to a feature class with `spatial.to_featureclass`, integers become `BigInteger` fields and booleans `Integer` fields.
- `.sdf` without a usable arcgis raises `BackendUnavailable`. It is still a `ValueError` when arcgis is not installed, and an `ImportError` with the pandas<3.1 advice when arcgis is installed but fails to import (R7); the not-installed message changes from "Arcgis is not installed" to name the backend and the fix.
- `helpers.apply_changes` accepts date fields as ISO 8601 strings, datetimes or pandas `Timestamp`s (ticket 010), so a changeset from the typed `.sdf` can be applied. Before, an update to a date field expected the text `YYYY-MM-DDTHH:MM:SSZ`. Aware values are written as naive UTC.
- (internal) Characterisation pins updated for B26: `.sdf` columns have `.df`'s logical types and `OBJECTID` is pinned as 1..n, and `.sdf` on a table is pinned as a `DataFrame`. The contract suite runs for arcgis. New tests for the date values `apply_changes` accepts (every CI job) and an arcpy-gate test applying a typed `.sdf` update. pytest ignores the pytest-socket warning raised when urllib3 probes for IPv6 at import.

### Removed

- `kapipy.conversion.get_default_output_format`, which nothing used (finding 40). kapipy never picks an output library for you: you choose it with `.df`, `.gdf` or `.sdf`.

### Deprecated

- `kapipy.gis.has_arcgis` and `kapipy.gis.has_geopandas` emit a `DeprecationWarning` and will be removed in 1.0.0. Use `kapipy.backends.available()` instead.
- `GISK.get` emits a `DeprecationWarning` and will be removed in 1.0.0. Use `GISK.content` and the item methods instead.

### Fixed

- `.gdf` on a table no longer raises `CRSError` (finding 50). It returns a plain pandas `DataFrame` with the same columns and dtypes as `.df`, as geopandas does for data with no geometry. The `.gdf` type hint is `GeoDataFrame | DataFrame`.
- `.sdf` on a table no longer raises `AttributeError` (finding 51). It returns a plain pandas `DataFrame` with the same columns and dtypes as `.df`.
- (internal) `mkdocs.yml` watches `src/kapipy` instead of the Windows-only `src\kapipy`, which stopped the 0.4.3 release workflow's docs deploy on Linux. The 0.4.3 docs were deployed by hand from the tag.
- No more `DeprecationWarning` from `datetime.utcnow()` (Python 3.12+) when querying or exporting, or from `shapely.ops.transform()` (shapely 2.2+) when reprojecting a spatially enabled DataFrame filter without arcpy. The results are unchanged.

## [0.4.3] - 2026-12-08

### Added

- This changelog, also published as the Changelog page of the documentation.
- A pull request template with a changelog checklist item.
- Optional extras: `pip install kapipy[geopandas]` installs `geopandas>=1.0`, and `pip install kapipy[arcgis]` installs `arcgis>=2.4` with `pandas<3.1` (finding 36). ArcGIS Pro users should install plain `kapipy` into a cloned Pro environment, not the `arcgis` extra, so that pip does not replace the conda-managed arcgis and pandas.
- `scripts/arcpy-gate.ps1`, the local arcpy gate: it runs the test suite (excluding live tests) in the ArcGIS Pro clone env and prints a version and result summary to paste into a PR.

### Changed

- `CropLayersManager.get()` and `CropLayer.get()` now raise `KeyError` naming the missing id instead of returning `None`. Previously a stale id surfaced later as `AttributeError: 'NoneType' object has no attribute ...`. Code that checked the result for `None` should catch `KeyError` instead.
- (internal) Tests that call the live Koordinates API are marked `live` and no longer run on every `pytest` run (finding 37). Run them with `pytest --run-live`, which fails if `LINZ_API_KEY` is not set. The `live` and `arcpy` markers are registered and `--strict-markers` is on.
- (internal) The test suite loads `.env` with `override=True`, so a stale `LINZ_API_KEY` in the shell no longer wins over the key in `.env` (finding 46).
- (internal) `respx` is added as a development dependency for faking HTTP in tests.
- (internal) The release workflow (`python-publish.yml`) runs when a GitHub Release is published. It checks the tag against the `pyproject.toml` version, the pre-release flag, the changelog section and, for a final tag, that the commit is on `main`; then it builds once, tests the built wheel, publishes to PyPI and, for final Releases, deploys the docs from the tag. Running it by hand with a tag redeploys only the docs. The procedure is in `RELEASING.md`, with a release PR template.
- (internal) The test workflow also runs on pushes and pull requests to `main`.
- (internal) `has_arcgis` is no longer imported into `kapipy.conversion`, `kapipy.wfs_response`, `kapipy.crop_layers_manager` or `kapipy.helpers`. Read it from `kapipy.gis`.
- (internal) `kapipy.conversion` builds CQL spatial filters through shapely for both GeoDataFrames and spatially enabled DataFrames, and adds `crs_is_north_first` and `swap_xy`. `count_vertices` counts shapely geometries without needing geopandas.
- (internal) `kapipy.conversion.get_data_type` returns `"geojson"` for a GeoJSON geometry dictionary, and `kapipy.conversion.unsupported_geometry_error` builds the `TypeError` for an unrecognised spatial filter.
- (internal) `kapipy.conversion.export_extent_geojson` prepares the export extent (clockwise rings, Polygon or MultiPolygon, at most `EXPORT_EXTENT_MAX_VERTICES`). `kapipy.conversion.esri_json_to_geojson` returns a MultiPolygon for a multipart Esri polygon, assigns each hole to the outer ring that contains it, and writes rings in RFC 7946 orientation. `gdf_to_single_polygon_geojson` accepts MultiPolygons.
- Documentation: the Examples page is in the navigation, with its to-do notes replaced by a changeset example. The Usage page describes the `[geopandas]` and `[arcgis]` extras, says ArcGIS Pro users install plain `kapipy` into a cloned environment, and lists the 0.4.3 changes that may affect existing code.
- The example scripts use generic configuration files (`config.example.yaml`) with placeholder values. The export example reads its crop region from the configuration file instead of hard-coding it.

### Removed

- (internal) `build.py`, the local build-and-publish script, the `toml` development dependency it used, and the TestPyPI and PyPI publish indexes in `pyproject.toml`. Releases go through the release workflow (see `RELEASING.md`).
- `pyshp` is no longer a dependency, because kapipy does not use it (finding 48). Code that relied on kapipy to install `pyshp` must now install it directly.
- `CropLayersManager.BASE_URL`, the hard-coded LINZ crop layers URL, removed with the credential-exposure fix (see **Security**). It is removed without a deprecation cycle, as an exception to the public-surface policy, because keeping it would point at the wrong portal. Pass `base_url=` to `CropLayersManager` to use a different endpoint.

### Fixed

- kapipy no longer changes the caller's data (findings 16, 21, 22). A GeoDataFrame filter with no CRS keeps `crs=None` (kapipy assumes the CRS on its own copy). A spatially enabled DataFrame filter is no longer reprojected in place when arcpy is present, and a frame already in the target CRS is no longer reprojected at all. A date field whose values cannot be parsed is still returned as a string in `.sdf`, but the item's own field metadata stays `date`, so later queries are unaffected.
- A 400 response or a network error in a Koordinates API request now raises `BadRequest` or `ServerError` as documented, instead of `NameError` (finding 1).
- `ContentManager.get` raises `UnknownItemTypeError` for an item kind kapipy does not support, instead of `NameError` (finding 2).
- `kapipy.helpers.apply_changes` no longer fails with `NameError` when an update changes a date field (finding 3).
- `kapipy.helpers.apply_changes` deletes rows by `id_field`. Before, the delete clause always used a field named `id`, so deletes failed or matched the wrong rows when the key field had another name (finding 17).
- `kapipy.helpers.apply_changes` raises `ValueError` when the target feature class does not exist, instead of logging an error and returning, so a scheduled sync no longer silently does nothing. An empty changeset is still a quiet no-op (finding 49).
- `python-dateutil` is now a declared dependency. kapipy imported it but relied on another package to install it (finding 35).
- When arcgis is installed but cannot be imported (arcgis 2.4.x with pandas 3.1 or later), `.sdf` and the other arcgis paths now raise an `ImportError` that explains the pandas<3.1 requirement and how to fix it, instead of a confusing error from deep inside arcgis. `kapipy.gis.has_arcgis` is `True` only when `arcgis.features.GeoAccessor` imports, and is checked on first use rather than at `import kapipy` (finding 44).
- The package declares its build backend (setuptools) in a `[build-system]` table instead of relying on the fallback (finding 45).
- Crop layers: fetching the crop features of a crop layer no longer fails with `AttributeError` on the undefined `features_url`. Looking up a crop layer or crop feature by name with `[...]` no longer fails with `AttributeError` on the undefined `find`. `CropFeature` objects now carry the session (finding 4).
- A changeset `query()` with both `from_time` and `to_time` now sends the `viewparams` time window. Before, the window was dropped whenever `to_time` was given (finding 5).
- `TableItem.query()` now records the downloaded feature count as `total_features` in the audit record, instead of an empty string (finding 6).
- `query()` with `result_record_count` no longer returns more features than requested when the count is not a multiple of the page size (finding 18).
- `query()` and `export()` now raise `TypeError` when `bbox_geometry` or `filter_geometry` is a type they do not recognise. Before, the filter was silently dropped and the whole layer was downloaded or exported (findings 8, 9).
- `export()` accepts a GeoJSON geometry dictionary as `filter_geometry`, as its docstring says. Before, the dictionary was silently dropped (finding 9).
- With arcgis installed, a plain pandas DataFrame with no geometry column is no longer treated as a spatially enabled DataFrame (finding 10).
- Unioning a spatially enabled DataFrame filter no longer fails or uses the wrong rows when its index is not 0, 1, 2, … (finding 15).
- A spatially enabled DataFrame `bbox_geometry` or `filter_geometry` in a CRS other than the layer's is now projected to the layer's native CRS. Before, it was projected to EPSG:4326, so the CQL filter carried degrees for a layer in metres (finding 7).
- `filter_geometry` WKT now has its x and y swapped for whole-number coordinates too. Before, a regular expression swapped only coordinates with a decimal point, so whole-metre NZTM geometries were sent in the wrong axis order (finding 11).
- CQL `bbox` and `filter_geometry` coordinates now follow the axis order of the layer's native CRS, read from its EPSG definition through pyproj. Layers in north-first CRSs (EPSG:2193, EPSG:4326) are unchanged; layers in east-first CRSs (EPSG:3857, UTM zones) are no longer sent swapped coordinates (finding 12).
- `export()` now sends the extent with clockwise outer rings, as the Koordinates export API requires. Before, a `bbox_geometry` extent was always anticlockwise, which the API reads as crossing the antimeridian, so the export either failed validation or silently covered the wrong area. GeoJSON, GeoDataFrame and spatially enabled DataFrame `filter_geometry` values are normalised the same way (finding 41).
- `export()` accepts a MultiPolygon `filter_geometry`, including GeoDataFrames of MultiPolygons, which the export API supports (finding 14).
- A multipart spatially enabled DataFrame or ArcGIS Polygon `filter_geometry` now exports as all of its parts. Before, every ring went into one Polygon, so a second part became a hole (finding 13).
- Without arcpy, exporting with a spatially enabled DataFrame or ArcGIS Polygon filter in a CRS other than EPSG:4326 no longer fails with `TypeError: 'tuple' object is not an instance of 'list'` from arcgis.
- The 1,000-vertex limit now applies where the API documents it: `export()` raises `ValueError` for an extent with more than 1,000 vertices, instead of sending it. `query()` no longer rejects a `filter_geometry` with more than 999 vertices, because no such limit is documented for CQL filters (finding 42).

### Security

- Credential-exposure fix: `gisk.content.crop_layers` always called the LINZ crop layers URL, so a `GISK` for any other portal (Stats NZ, LRIS or a custom URL) sent its API key to the LINZ host and got LINZ's crop layers. Crop layers are now read from the session's own portal, at `{portal}/services/api/{api_version}/exports/croplayers/` (findings 20, 43). A portal without crop layers returns an empty list. If you used crop layers with a non-LINZ API key, consider rotating that key.

Releases before 0.4.3: see the git history and [PyPI](https://pypi.org/project/kapipy/#history).
