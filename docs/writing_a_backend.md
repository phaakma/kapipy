# Writing a backend

!!! warning "Provisional"
    The backend contract, `FeatureTable` and the registry are provisional until kapipy 1.0. They may change in a 0.x minor release, with a changelog note. Pin kapipy's minor version if you ship a backend.

A backend converts a query result into one library's object. kapipy parses each WFS response once into a **feature table** (typed attribute columns, an optional array of shapely geometries and an EPSG code) and hands that to the backend. A backend never sees raw GeoJSON, and it does no geometry work of its own: reprojection, union and CQL building stay in core ([ADR 0002](adr/0002-feature-table-backend-seam.md)).

Once registered, a backend is reached with `response.to(name)`, like the built-ins (see [Backends](backends.md)).

## A worked example

This backend returns a GeoJSON-style `FeatureCollection` dict. It needs nothing beyond shapely, which kapipy already requires, and it has no inbound side.

```python
from datetime import date, datetime

from shapely.geometry import mapping

import kapipy.backends


class GeoJSONBackend:
    """Converts a result to a GeoJSON-style FeatureCollection dict."""

    name = "geojson"
    dtypes = {
        "integer": int, "float": float, "string": str,
        "boolean": bool, "date": str, "datetime": str,
    }

    def is_available(self):
        return True  # needs only shapely, which kapipy requires

    def from_feature_table(self, ft):
        columns = ft.columns
        features = []
        for row in range(len(ft)):
            geom = None if ft.geometry is None else ft.geometry[row]
            props = {}
            for name, column in columns.items():
                v = column.values[row]
                props[name] = v.isoformat() if isinstance(v, (date, datetime)) else v
            features.append({
                "type": "Feature",
                "geometry": mapping(geom) if geom is not None else None,
                "properties": props,
            })
        return {"type": "FeatureCollection", "epsg": ft.epsg, "features": features}


kapipy.backends.register(GeoJSONBackend())

fc = itm.query().to("geojson")
```

Points to note:

- `dtypes` maps every logical type in `LOGICAL_TYPES` to the backend's native type. `register()` checks that it is a mapping.
- Nulls arrive as `None` in every column type, so the example passes them through.
- Coordinates are in the feature table's CRS (`ft.epsg`), not necessarily WGS84. That is why the example records the EPSG code instead of claiming strict RFC 7946 GeoJSON.
- A table item has no geometry (`ft.geometry is None`). The built-in spatial backends return a plain pandas `DataFrame` then; this example returns features with a null geometry, which GeoJSON allows.
- `register()` without `priority=` places the backend after the built-ins. Pass `replace=True` to replace a backend already registered under the same name, including a built-in.

## Four rules

A prototype polars-st backend and a DuckDB backend both fitted the contract without changes to core. These rules came out of it.

1. **Bind resources when the backend is constructed.** `from_feature_table(ft)` takes no options. A backend that needs a resource, such as a database connection, takes it in its constructor, and you register that instance: `register(DuckDBBackend(con), replace=True)`. `to()` caches its result per backend name, so there is no per-call option either.
2. **Leave out the inbound side unless `is_native` can be strict.** `is_native(obj)` and `read_filter_geometry(obj)` let kapipy accept your library's objects as filter geometry. `is_native` must recognise only your library's geometry objects, and must not import the library (check `sys.modules` first). If your library has no distinct geometry type (polars-st geometry is a plain `Binary` column), omit both members and the backend is output-only.
3. **Datetimes are typed per column.** If any value in a `datetime` column has an offset, the whole column is timezone-aware UTC: the feature table has already converted aware values to UTC and taken naive values to be UTC, with a WARNING. A column with only naive values stays naive. Each column therefore maps to one native dtype.
4. **The `FeatureTable` constructor validates its input.** It checks column lengths, logical types and values, and normalises datetimes, so a backend can trust what it receives. It also means code other than kapipy's WFS parser, such as a test fake or a staging store, can build a feature table to feed your backend.

## Testing a backend

Build a `FeatureTable` by hand and call `from_feature_table` directly; no network or API key is needed:

```python
from datetime import datetime, timezone
from shapely.geometry import Point
from kapipy.backends import FeatureTable

ft = FeatureTable(
    {
        "id": ("integer", [1, None]),
        "updated": ("datetime", [datetime(2026, 1, 1, tzinfo=timezone.utc), None]),
    },
    geometry=[Point(1_570_000, 5_180_000), None],
    epsg=2193,
)
fc = GeoJSONBackend().from_feature_table(ft)
```

Cover nulls in every logical type, a table with no geometry, and an aware and a naive `datetime` column. kapipy's own contract suite for the built-ins is in `tests/backends/test_contract.py`.

## API

The API reference documents the contract, generated from its docstrings:

- [`Backend`](reference.md#kapipy.backends.Backend): the required and optional members.
- [`FeatureTable`](reference.md#kapipy.backends.FeatureTable) and [`Column`](reference.md#kapipy.backends.Column): what `from_feature_table` receives.
- [`LOGICAL_TYPES`](reference.md#kapipy.backends.LOGICAL_TYPES): the keys `dtypes` must cover.
- [`register`](reference.md#kapipy.backends.register), [`unregister`](reference.md#kapipy.backends.unregister) and [`DEFAULT_PRIORITY`](reference.md#kapipy.backends.DEFAULT_PRIORITY).
- [`available`](reference.md#kapipy.backends.available): reports your backend's status alongside the built-ins.
