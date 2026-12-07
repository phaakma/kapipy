"""Tests for kapipy.helpers.apply_changes. These need arcpy, so they run in the arcpy gate."""

from datetime import datetime

import pytest

arcpy = pytest.importorskip("arcpy")
pd = pytest.importorskip("pandas")
GeoAccessor = pytest.importorskip("arcgis.features").GeoAccessor

from kapipy.helpers import apply_changes

pytestmark = pytest.mark.arcpy


@pytest.fixture
def target_fc(tmp_path):
    """A file geodatabase point feature class with one row (id 1) and a DATE field."""
    gdb = arcpy.management.CreateFileGDB(str(tmp_path), "target.gdb")[0]
    fc = arcpy.management.CreateFeatureclass(
        gdb, "target", "POINT", spatial_reference=arcpy.SpatialReference(2193)
    )[0]
    arcpy.management.AddField(fc, "id", "LONG")
    arcpy.management.AddField(fc, "updated", "DATE")
    arcpy.management.AddField(fc, "name", "TEXT")
    with arcpy.da.InsertCursor(fc, ["SHAPE@XY", "id", "updated", "name"]) as cursor:
        cursor.insertRow(((1750000.0, 5900000.0), 1, datetime(2020, 1, 1), "old"))
    return fc


def test_update_sets_date_field(target_fc):
    """Finding 3: an update to a date field no longer raises NameError for datetime.

    Changesets carry dates as ISO 8601 strings, so the date column is text.
    """
    df = pd.DataFrame(
        {
            "id": [1],
            "updated": ["2024-05-06T07:08:09Z"],
            "name": ["new"],
            "__change__": ["UPDATE"],
            "x": [1750000.0],
            "y": [5900000.0],
        }
    )
    changes = GeoAccessor.from_xy(df, "x", "y", sr=2193).drop(columns=["x", "y"])

    apply_changes(changes, target_fc, "id")

    with arcpy.da.SearchCursor(target_fc, ["id", "updated", "name"]) as cursor:
        rows = list(cursor)
    assert rows == [(1, datetime(2024, 5, 6, 7, 8, 9), "new")]
