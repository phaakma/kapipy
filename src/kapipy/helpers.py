from datetime import date, datetime, timezone
from .gis import has_arcpy, require_arcgis
import os
import logging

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


def _in_clause(arcpy, target_fc, id_field, values):
    """Build `<id_field> IN (...)` for target_fc, with the field name delimited."""
    field = arcpy.AddFieldDelimiters(target_fc, id_field)
    return f"{field} IN ({','.join(_sql_literal(v) for v in values)})"


def apply_changes(changes_sdf, target_fc, id_field):
    """Apply a changeset (INSERT, UPDATE and DELETE rows) to a feature class.

    Rows are matched on id_field. An empty changeset does nothing.
    Date fields may hold strings (ISO 8601) or datetimes, so a changeset
    from kapipy 0.4 or 0.5 can be applied.

    Raises:
        ValueError: target_fc does not exist.
    """

    require_arcgis(ImportError, "The arcgis package is required.")
    if not has_arcpy:
        raise ImportError("The arcpy package is required.")

    import arcpy

    if changes_sdf.empty:
        logger.info("No changes were returned.")
        return

    if not arcpy.Exists(target_fc):
        raise ValueError(f"Target feature class does not exist: {target_fc}")

    target_desc = arcpy.da.Describe(target_fc)

    inserts = changes_sdf[changes_sdf["__change__"] == "INSERT"].copy()
    updates = changes_sdf[changes_sdf["__change__"] == "UPDATE"].copy()
    deletes = changes_sdf[changes_sdf["__change__"] == "DELETE"].copy()

    if not inserts.empty:
        logger.info(f"Processing {len(inserts)} inserts.")
        inserts_fc = inserts.spatial.to_featureclass(os.path.join("memory", "inserts"))
        arcpy.management.Append(
            inputs=inserts_fc,
            target=target_fc,
            schema_type="NO_TEST",
        )
        arcpy.management.Delete(inserts_fc)

    if not updates.empty:
        logger.info(f"Processing {len(updates)} updates")
        #processUpdates(updates, target_fc, id_field)

        source_fc = updates.spatial.to_featureclass(os.path.join("memory", "updates"))

        source_desc = arcpy.da.Describe(source_fc)        

        source_fields = [field.name.lower() for field in source_desc.get("fields")]
        target_fields = [field.name.lower() for field in target_desc.get("fields")]

        # Exclude the GlobalID, OID and editor tracking fields
        exclude_fields = [
            source_desc.get("globalIDFieldName").lower(),
            source_desc.get("OIDFieldName").lower(),
            source_desc.get("createdAtFieldName").lower(),
            source_desc.get("creatorFieldName").lower(),
            source_desc.get("editedAtFieldName").lower(),
            source_desc.get("editorFieldName").lower(),
            target_desc.get("globalIDFieldName").lower(),
            target_desc.get("OIDFieldName").lower(),
            target_desc.get("createdAtFieldName").lower(),
            target_desc.get("creatorFieldName").lower(),
            target_desc.get("editedAtFieldName").lower(),
            target_desc.get("editorFieldName").lower(),
        ]
        
        source_fields = [f for f in source_fields if f.lower() not in exclude_fields]
        target_fields = [f for f in target_fields if f.lower() not in exclude_fields]

        # Identify date fields
        date_fields = [
            f.name.lower() for f in target_desc.get("fields") if f.type == "Date"
        ]

        # Store rows to be updated in a dictionary keyed by the record id
        updates_dict = {}
        with arcpy.da.SearchCursor(in_table=source_fc, field_names=source_fields) as cursor:
            for row in cursor:
                record_id = row[source_fields.index(id_field)]
                updates_dict[record_id] = row
        del cursor

        # Use a single UpdateCursor to apply updates in bulk
        with arcpy.da.UpdateCursor(
            in_table=target_fc, field_names=target_fields
        ) as updateCursor:
            for r in updateCursor:
                record_id = r[target_fields.index(id_field)]
                if record_id in updates_dict:                    
                    row = updates_dict[record_id]
                    for field in target_fields:
                        val = row[source_fields.index(field)] if field in source_fields else None 
                        if val is None:
                            continue
                        if field in date_fields:
                            r[target_fields.index(field)] = _date_value(val)
                        else:
                            r[target_fields.index(field)] = val
                    updateCursor.updateRow(r)
        del updateCursor
        arcpy.management.Delete(source_fc)

    if not deletes.empty:
        logger.info(f"Processing {len(deletes)} deletes")
        where_clause = _in_clause(arcpy, target_fc, id_field, deletes[id_field])
        target_layer = arcpy.management.MakeFeatureLayer(
            target_fc, "target_layer", where_clause=where_clause
        )

        arcpy.management.DeleteRows(target_layer)
        arcpy.Delete_management(target_layer)

    logger.info("Finished applying changes.")
