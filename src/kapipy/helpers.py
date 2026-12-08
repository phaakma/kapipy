from datetime import date, datetime, timezone
import os
import logging

from .backends._registry import get_backend
from .data_classes import ApplyChangesResult

logger = logging.getLogger(__name__)


def _sql_literal(value):
    """Return value as an SQL literal: numbers as they are, anything else quoted."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value)
    if hasattr(value, "item"):  # numpy scalar
        return _sql_literal(value.item())
    return "'" + str(value).replace("'", "''") + "'"


def _date_value(value):
    """A date field's value as the naive datetime an arcpy cursor writes.

    Accepts a ``datetime`` (including a pandas ``Timestamp``), a ``date``, or
    an ISO 8601 string such as ``2024-01-02T03:04:05Z``. An aware value is
    converted to UTC and its offset dropped. ``None`` stays ``None``.

    Raises:
        TypeError: For any other type.
        ValueError: For a string that is not ISO 8601.
    """
    if value is None:
        return None
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    elif hasattr(value, "to_pydatetime"):  # pandas Timestamp
        value = value.to_pydatetime()
    elif isinstance(value, date) and not isinstance(value, datetime):
        value = datetime(value.year, value.month, value.day)
    if not isinstance(value, datetime):
        raise TypeError(f"A date field value must be a str or datetime, got {type(value).__name__}.")
    if value.tzinfo is not None:
        value = value.astimezone(timezone.utc).replace(tzinfo=None)
    return value

EXCLUDED_DESCRIBE_KEYS = (
    "globalIDFieldName",
    "OIDFieldName",
    "createdAtFieldName",
    "creatorFieldName",
    "editedAtFieldName",
    "editorFieldName",
)


def split_changes(changes_df):
    """Split a changeset into its INSERT, UPDATE and DELETE rows.

    Args:
        changes_df: A DataFrame with a ``__change__`` column.

    Returns:
        tuple: ``(inserts, updates, deletes)``, copies of the matching rows.
        Rows with any other ``__change__`` value are dropped.

    Raises:
        ValueError: The frame has no ``__change__`` column.
    """
    if "__change__" not in changes_df.columns:
        raise ValueError("A changeset needs a __change__ column.")
    change = changes_df["__change__"]
    return tuple(changes_df[change == kind].copy() for kind in ("INSERT", "UPDATE", "DELETE"))


def delete_clause(field, values):
    """Build ``<field> IN (...)``. Strings are quoted, numbers are not.

    Args:
        field (str): The field name, already delimited for the target
            (``arcpy.AddFieldDelimiters``).
        values: The ids to delete.
    """
    return f"{field} IN ({','.join(_sql_literal(v) for v in values)})"


def excluded_fields(*describes):
    """The lowercased GlobalID, OID and editor tracking field names to skip.

    Args:
        *describes: ``arcpy.da.Describe`` dicts. A missing or empty name is
            ignored, so a table without editor tracking is fine.
    """
    names = set()
    for desc in describes:
        for key in EXCLUDED_DESCRIBE_KEYS:
            name = desc.get(key)
            if name:
                names.add(name.lower())
    return names


def _import_arcpy():
    """Import arcpy, or raise an ImportError that says where it comes from."""
    try:
        import arcpy
    except ImportError as e:
        raise ImportError(
            "apply_changes needs arcpy, which comes with ArcGIS Pro or ArcGIS "
            "Enterprise and is not on PyPI. Run it in an ArcGIS Pro Python "
            "environment (or a clone of one)."
        ) from e
    return arcpy


def apply_changes(changes_sdf, target_fc, id_field) -> ApplyChangesResult:
    """Apply a changeset (INSERT, UPDATE and DELETE rows) to a feature class.

    Needs arcpy (ArcGIS Pro or ArcGIS Enterprise) and the arcgis package.

    Args:
        changes_sdf: A spatially enabled DataFrame with a ``__change__``
            column, such as ``response.sdf`` from a changeset query.
        target_fc (str): The feature class to change.
        id_field (str): The field that matches changeset rows to target rows.

    Rows are matched on id_field. An empty changeset does nothing.
    Date fields may hold strings (ISO 8601) or datetimes, so a changeset
    from kapipy 0.4 or 0.5 can be applied.

    Returns:
        ApplyChangesResult: How many rows were inserted, updated and deleted.

    Raises:
        ImportError: arcpy is not installed.
        BackendUnavailable: arcgis is not installed or fails to import.
        ValueError: target_fc does not exist.
    """

    arcpy = _import_arcpy()
    get_backend("arcgis")

    if changes_sdf.empty:
        logger.info("No changes were returned.")
        return ApplyChangesResult()

    if not arcpy.Exists(target_fc):
        raise ValueError(f"Target feature class does not exist: {target_fc}")

    inserts, updates, deletes = split_changes(changes_sdf)
    result = ApplyChangesResult()

    if not inserts.empty:
        logger.info(f"Processing {len(inserts)} inserts.")
        inserts_fc = inserts.spatial.to_featureclass(os.path.join("memory", "inserts"))
        arcpy.management.Append(
            inputs=inserts_fc,
            target=target_fc,
            schema_type="NO_TEST",
        )
        arcpy.management.Delete(inserts_fc)
        result.inserted = len(inserts)

    if not updates.empty:
        logger.info(f"Processing {len(updates)} updates")
        result.updated = _apply_updates(arcpy, updates, target_fc, id_field)

    if not deletes.empty:
        logger.info(f"Processing {len(deletes)} deletes")
        where_clause = delete_clause(
            arcpy.AddFieldDelimiters(target_fc, id_field), deletes[id_field]
        )
        target_layer = arcpy.management.MakeFeatureLayer(
            target_fc, "target_layer", where_clause=where_clause
        )
        result.deleted = int(arcpy.management.GetCount(target_layer)[0])
        arcpy.management.DeleteRows(target_layer)
        arcpy.management.Delete(target_layer)

    logger.info(f"Finished applying changes: {result}.")
    return result


def _apply_updates(arcpy, updates, target_fc, id_field):
    """Write the UPDATE rows onto target_fc; return how many rows changed."""
    source_fc = updates.spatial.to_featureclass(os.path.join("memory", "updates"))
    source_desc = arcpy.da.Describe(source_fc)
    target_desc = arcpy.da.Describe(target_fc)
    exclude = excluded_fields(source_desc, target_desc)

    source_fields = [f.name.lower() for f in source_desc.get("fields") if f.name.lower() not in exclude]
    target_fields = [f.name.lower() for f in target_desc.get("fields") if f.name.lower() not in exclude]
    date_fields = {f.name.lower() for f in target_desc.get("fields") if f.type == "Date"}

    # Rows to apply, keyed by record id
    updates_dict = {}
    with arcpy.da.SearchCursor(in_table=source_fc, field_names=source_fields) as cursor:
        for row in cursor:
            updates_dict[row[source_fields.index(id_field)]] = row

    updated = 0
    with arcpy.da.UpdateCursor(in_table=target_fc, field_names=target_fields) as cursor:
        for r in cursor:
            row = updates_dict.get(r[target_fields.index(id_field)])
            if row is None:
                continue
            for i, field in enumerate(target_fields):
                if field not in source_fields:
                    continue
                val = row[source_fields.index(field)]
                if val is None:
                    continue
                r[i] = _date_value(val) if field in date_fields else val
            cursor.updateRow(r)
            updated += 1
    arcpy.management.Delete(source_fc)
    return updated
