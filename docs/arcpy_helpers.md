# arcpy helpers

## apply_changes

`kapipy.helpers.apply_changes` applies a [changeset](changesets.md) to a feature class: it appends the `INSERT` rows, updates the `UPDATE` rows and deletes the `DELETE` rows.

```python
from kapipy.helpers import apply_changes

response = itm.query(from_time="AUDIT_MANAGER")
result = apply_changes(response.sdf, target_fc, id_field="id")
print(result.inserted, result.updated, result.deleted)
```

### Requirements

- **arcpy**, from ArcGIS Pro or ArcGIS Enterprise. Without it, `apply_changes` raises `ImportError`.
- **The arcgis backend**, which a Pro clone already has. Without it, `BackendUnavailable` is raised.
- **A spatially enabled DataFrame.** Pass `response.sdf`, not `.df` or `.gdf`. It needs a `__change__` column.
- **An existing target.** A missing `target_fc` raises `ValueError`, so a scheduled sync fails loudly instead of doing nothing. Create the feature class first, for example from a full download.

### Behaviour

- Rows match target rows on `id_field`.
- An empty changeset does nothing and returns zero counts.
- Date fields may be ISO 8601 strings, datetimes or pandas `Timestamp`s. Aware values are written as naive UTC.
- A repeated `UPDATE` or `DELETE` is harmless. A repeated `INSERT` adds the feature twice; see [Changesets & audit](changesets.md).

### Result

It returns an `ApplyChangesResult` with the counts `inserted`, `updated` and `deleted`.

See [Examples](examples.md) for a full download followed by scheduled changesets.
