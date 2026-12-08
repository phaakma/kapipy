# Changesets & audit

A changeset is the set of features that were inserted, updated or deleted in a layer or table between two times. kapipy fetches changesets through the WFS `-changeset` type names. With the Audit Manager enabled, it can also work out where the next changeset should start, so a scheduled sync fetches each change once.

## Fetching a changeset

Pass `from_time`, and optionally `to_time`, to `query()`. Both are ISO 8601, read as UTC when they have no offset. `to_time` defaults to now.

```python
from kapipy.gis import GISK

linz = GISK(name="linz", api_key="your-api-key")
itm = linz.content.get("50772")

response = itm.query(
    from_time="2026-11-01T00:00:00Z",
    to_time="2026-12-01T00:00:00Z",
)
print(response.is_changeset)  # True
```

The window is half-open: a change is included when `from_time <= change time < to_time`. A window that starts where the previous one ended therefore neither misses nor repeats a change.

Each changeset row has a `__change__` column with the value `INSERT`, `UPDATE` or `DELETE`.

`query()` raises `ValueError` if the item does not support changesets, or if `to_time` is given without `from_time`.

## Continuing from the audit database

With the Audit Manager enabled, `from_time="AUDIT_MANAGER"` starts the changeset where the item's latest **baseline** ended. The constant `kapipy.AUDIT_MANAGER` holds the same string.

```python
from kapipy import AUDIT_MANAGER
from kapipy.gis import GISK

linz = GISK(name="linz", api_key="your-api-key")
linz.audit.enable_auditing(folder=r"c:/data/linz/audit")

itm = linz.content.get("50772")
response = itm.query(from_time=AUDIT_MANAGER)
```

`from_time="AUDIT_MANAGER"` raises `ValueError` when auditing is not enabled.

### What counts as a baseline

A baseline is an earlier WFS query of the **same item** with the **same filter** that:

- succeeded (a failed download writes no audit record), and
- was not capped: `result_record_count` was not set.

Both a full query and a changeset can be a baseline, including a changeset with an explicit `from_time` and `to_time`. Its window end is:

- for a changeset, the `to_time` it sent;
- for a full query, the moment before its first page was requested.

These are never baselines:

- an export;
- a query with `result_record_count`;
- a changeset whose `to_time` is not ISO 8601.

### The same filter

"The same filter" means the same **filter signature**: a hash of the item's type name, the final CQL filter and the bbox. `cql_filter`, `bbox`, `bbox_geometry` and `filter_geometry` all feed into it. `out_sr`, `out_fields` and other output options do not, so changing them does not break the chain.

`bbox_geometry` and `filter_geometry` are projected and written into the CQL filter or bbox. A geometry that changes even slightly, such as an extent recomputed from data that has since been edited, gives a new signature. Keep the filter geometry fixed: save it to a file, or use a [CropFeature](reference.md).

### When there is no baseline

If no baseline matches, kapipy runs a **full query** instead, logs this at INFO, and returns a response with `is_changeset` set to `False`. That full query is then the baseline for the next run.

Always check `response.is_changeset` before applying the result:

```python
response = itm.query(from_time="AUDIT_MANAGER")

if response.is_changeset:
    ...  # apply the INSERT, UPDATE and DELETE rows to your copy
else:
    ...  # this is every feature: replace your copy, do not append to it
```

A full query can arrive in a sync that has run for months: after the audit database migration (below), after a change to the filter, or after auditing is pointed at a new, empty folder. Write the `else` branch to handle a target that already exists.

## After upgrading to 0.5: one full query per item

kapipy 0.5 records two new things for each audit row: the window end and the filter signature. `enable_auditing` migrates an existing audit database in place the first time it runs. Rows written by 0.4.x get a window end but no filter signature, because they do not record whether the query was capped. They therefore never count as baselines.

So the **first `AUDIT_MANAGER` query of each item after upgrading runs a full query**, with `is_changeset` set to `False`. From then on, each changeset starts exactly where the previous baseline ended.

To avoid downloading a large layer again, run one explicit changeset instead, starting from the last time you synced (from your own records or the old audit rows) and with the same filter you use in the sync. Auditing must be enabled, with the same audit folder as the sync, or the changeset is not recorded:

```python
linz.audit.enable_auditing(folder=r"c:/data/linz/audit")  # the sync's audit folder

response = itm.query(
    from_time="2026-12-01T00:00:00Z",  # your last sync time, in UTC
    cql_filter=my_filter,              # the same filter as the scheduled sync
)
```

If it succeeds and is not capped, it is a baseline, and the next `AUDIT_MANAGER` query continues from its `to_time`.

Going back to 0.4.x after migrating is not supported. 0.4.x still runs on a migrated database, but its rows have no signature, so after returning to 0.5 the chain restarts from the last 0.5 baseline and fetches those changes again.

## Starting from an export

An export is never a baseline, so the first `AUDIT_MANAGER` query after an export is a full WFS query. To start the chain from an export instead, note the time just before you request the export, and run one explicit changeset from that time, as in the previous section. A change made while the export was being prepared may then appear in both the export and the changeset; see the INSERT note under [overlap](#ingestion-lag-and-overlap) below.

## Ingestion lag and `overlap=`

A change can become visible in the service some time after its change time. LINZ advises adding a day's buffer to a changeset request so that all changed data is fetched ([Changeset URL syntax](https://www.linz.govt.nz/guidance/data-service/linz-data-service-guide/changesets/changeset-url-syntax), LINZ Data Service guide).

kapipy does not add a buffer by default. To add one, pass `overlap=` with `from_time="AUDIT_MANAGER"`. The window then starts that much before the baseline's window end:

```python
from datetime import timedelta

response = itm.query(from_time="AUDIT_MANAGER", overlap=timedelta(days=1))
```

`overlap` must be a non-negative `datetime.timedelta`, and it raises `ValueError` with any other `from_time`.

With an overlap, **changes inside the overlap are returned again** in the next changeset. Decide how your code handles that before you turn it on:

- A repeated `UPDATE` or `DELETE` is harmless with `kapipy.helpers.apply_changes`: it writes the same values again, or deletes rows that are already gone.
- A repeated `INSERT` is **not** harmless. `apply_changes` appends INSERT rows without checking whether the id already exists, so the feature ends up in the target twice. Remove INSERT rows whose id is already in the target before you call `apply_changes`, or delete those ids from the target first.

## Filtered syncs miss features that leave the filter

A changeset with a filter returns only the changed features that match the filter. If a feature is edited so that it **no longer matches** (for example, a parcel is redefined outside your district's extent), the changeset does not return it as a deletion. Your copy keeps the old feature.

kapipy documents this rather than solving it. If it matters for your data:

- sync the whole layer, without a filter, and filter your own copy; or
- run a plain `query()` with the same filter now and then, and replace your copy with it. That query is also a new baseline, so the next `AUDIT_MANAGER` changeset continues from it.

## See also

- [Examples](examples.md): a full download, then scheduled changesets applied with `apply_changes`.
- [Errors & logging](errors.md): the exceptions a failed query raises.
- [ADR 0001](adr/0001-changeset-baseline-chaining.md): why baselines are chained by window end and filter signature.
