# Kapipy

A Python client for Koordinates-hosted geospatial data portals (LINZ, Stats NZ, LRIS and others). It queries layers and tables over WFS and requests file exports.

## Language

### Portals and items

**Portal**:
One Koordinates-hosted site, with its own domain and API keys (for example the LINZ Data Service).
_Avoid_: Site, server, host

**Crop layer**:
A portal's set of predefined areas (crop features) that an export can be clipped to. Each portal has its own crop layers.
_Avoid_: Crop area, boundary layer

### Spatial reference

**Native CRS**:
The coordinate reference system a layer is stored in on the portal. Filter coordinates must be given in it, whatever output CRS is requested.
_Avoid_: Source CRS, layer SRID

**Axis order**:
The order of a CRS's coordinate axes as defined in the EPSG register: north/latitude first, or east/longitude first.
_Avoid_: x/y order, lat/long order

### Filtering and exports

**Filter geometry**:
A user-supplied geometry that limits a WFS query or an export to an area.
_Avoid_: Spatial filter, mask

**Export extent**:
The WGS84 polygon or multipolygon that clips an export. Its rings must be clockwise; an anticlockwise ring is read as crossing the antimeridian.
_Avoid_: Export bbox, crop polygon

**Changeset window**:
The time span of a changeset query, from inclusive to exclusive, in UTC.
_Avoid_: Time range, delta period

**Baseline**:
An earlier successful, uncapped WFS fetch of an item, which a later `AUDIT_MANAGER` changeset continues from. It must have the same filter signature. Exports and capped queries are never baselines.
_Avoid_: Last sync, checkpoint

**Filter signature**:
A hash of the base type name, final CQL filter and bbox of a WFS request. It identifies which feature set a fetch covered, so that a baseline is matched only by the same filter.
_Avoid_: Query hash, filter key

**Window end**:
The UTC instant up to which a fetch covered changes: the `to` of a changeset, or the moment before a full query's first page. The next changeset window starts here.
_Avoid_: Last request time, sync time

### Dataframe output

**Backend**:
A pluggable converter between Kapipy's neutral query results and one dataframe library's own objects (for example geopandas, the ArcGIS Spatially Enabled DataFrame, or plain pandas). It may also read a filter geometry out of that library's objects. arcgis with and without arcpy is one backend.
_Avoid_: Engine, driver, output format

**Feature table**:
The neutral form of a query result that every backend converts from: typed attribute columns, an optional geometry column, and the CRS. A table item's result is a feature table without geometry.
_Avoid_: FeatureSet, result set, staged result

**Logical field type**:
The small set of field types Kapipy uses between a portal's field types and a backend's dtypes: integer, float, string, boolean, date and datetime. A datetime column is timezone-aware UTC if any of its values has an offset; the type is decided per column, never per value.
_Avoid_: dtype, Esri field type

### Testing

**Characterisation test**:
A test that pins Kapipy's current public behaviour (dataframe output, CQL, export payload, changeset parameters, audit records) against recorded portal responses, so a refactor that changes it shows up as a failing test. A deliberate change updates the pinned value in the same change.
_Avoid_: Snapshot test, regression test

**Contract test**:
One test suite that every backend must pass, run once per available backend against the same feature table.
_Avoid_: Backend test, interface test

**Live test**:
A test that calls a real portal with a real API key. It is skipped unless explicitly requested.
_Avoid_: Integration test, online test

### API

**Public surface**:
The API Kapipy protects with deprecation warnings until 1.0: what the API reference documents, anything reachable from a `GISK` object, and `kapipy.helpers.apply_changes`. Other modules are internal. See ADR 0003.
_Avoid_: Public API (when you mean anything importable), exported names

**Core-native filter**:
A filter geometry that core reads without a backend: a shapely geometry, an object with `__geo_interface__`, a GeoJSON dict (taken as WGS84), or a `CropFeature`. Its CRS comes from `filter_crs=`, or from the object where it has one.
_Avoid_: Raw geometry, plain geometry

### Releasing

**Release PR**:
The pull request from `develop` (or a `hotfix/*` branch) into `main` that cuts a final release. It bumps the version, moves the changelog's `## Unreleased` section under the new version heading, and carries the release checklist, including the arcpy gate output.
_Avoid_: Merge PR, version PR

**Final tag**:
A `vX.Y.Z` tag with no PEP 440 pre-release suffix, created by publishing a GitHub Release that targets `main`. It is the only kind of tag that deploys the docs. Pre-release tags (`vX.Y.ZrcN`) come from pre-release GitHub Releases that target `develop`.
_Avoid_: Release tag (when you mean any tag), stable tag

**Publishing a Release**:
The maintainer publishing a GitHub Release by hand. It is the single, deliberate step that sends a version to PyPI: `python-publish.yml` runs on the `published` event. Drafting a Release does not publish anything.
_Avoid_: Cutting a tag (when you mean publishing), deploying

**arcpy gate**:
The local run of the test suite (excluding live tests) in the ArcGIS Pro clone env, which has arcpy. CI cannot install arcpy, so it must pass before each release and its output is pasted into the release PR.
_Avoid_: Manual test, Pro test
