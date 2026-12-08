# Changeset baselines are chained by window end and filter signature

`query(from_time="AUDIT_MANAGER")` used to start from the `request_time` of the latest audit record of *any* kind for the item. That included exports, capped queries and queries with a different filter, so a later changeset could silently miss changes. We decided that the start is the **window end** of the latest **baseline**, and a baseline is a successful, uncapped WFS fetch of the same item with the same **filter signature**.

The filter signature is a SHA-256 of the base type name, the final CQL and the bbox. Records that can never be a baseline store a NULL signature.

The window end is stored explicitly as timezone-aware UTC. For a changeset it is the `to` that was sent; for a full query it is the time before the first page. Chaining is therefore exact over the half-open `from <= t < to` window. Overlap for ingestion lag is opt-in (`overlap=`), because duplicate changes would break `apply_changes`.

## Considered options

- **Unfiltered fetches only:** safer, but it gives no way to keep syncing a region or a subset.
- **Default overlap of about a day, as LINZ advises:** this returns duplicate changes, and kapipy's apply path does not handle them.
- **Backfilling signatures on existing audit rows:** rejected. Legacy rows do not record whether a query was capped. Legacy rows get a NULL signature, so the first `AUDIT_MANAGER` query after the upgrade runs a full query.

## Consequences

- The audit table gains `window_end` and `filter_signature` columns, versioned by `PRAGMA user_version`. Reverting would need a downgrade path.
- In a filtered sync, a feature edited out of the filter does not appear as a deletion. This is documented, not solved.
- The same filter must always produce the same CQL string, so CQL generation must be deterministic and tested.
