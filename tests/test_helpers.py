"""Tests for kapipy.helpers.apply_changes. These need arcpy, so they run in the arcpy gate."""

from datetime import datetime

import pytest

arcpy = pytest.importorskip("arcpy")
pd = pytest.importorskip("pandas")
GeoAccessor = pytest.importorskip("arcgis.features").GeoAccessor

from kapipy.data_classes import ApplyChangesResult  # noqa: E402  (after the importorskip calls)
from kapipy.helpers import apply_changes  # noqa: E402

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

    assert apply_changes(changes, target_fc, "id") == ApplyChangesResult(updated=1)

    with arcpy.da.SearchCursor(target_fc, ["id", "updated", "name"]) as cursor:
        rows = list(cursor)
    assert rows == [(1, datetime(2024, 5, 6, 7, 8, 9), "new")]


def _point_changes(rows):
    """A spatially enabled DataFrame of changes, from dicts with x and y keys."""
    df = pd.DataFrame(rows)
    return GeoAccessor.from_xy(df, "x", "y", sr=2193).drop(columns=["x", "y"])


@pytest.fixture
def keyed_fc(tmp_path):
    """A point feature class keyed on `feature_key`, with no field named `id`."""
    gdb = arcpy.management.CreateFileGDB(str(tmp_path), "keyed.gdb")[0]
    fc = arcpy.management.CreateFeatureclass(
        gdb, "keyed", "POINT", spatial_reference=arcpy.SpatialReference(2193)
    )[0]
    arcpy.management.AddField(fc, "feature_key", "LONG")
    with arcpy.da.InsertCursor(fc, ["SHAPE@XY", "feature_key"]) as cursor:
        for key in (1, 2, 3):
            cursor.insertRow(((1750000.0 + key, 5900000.0), key))
    return fc


def test_delete_uses_id_field(keyed_fc):
    """Finding 17: the delete clause uses id_field, not a hardcoded `id`."""
    changes = _point_changes(
        [
            {"feature_key": 1, "__change__": "DELETE", "x": 1750001.0, "y": 5900000.0},
            {"feature_key": 3, "__change__": "DELETE", "x": 1750003.0, "y": 5900000.0},
        ]
    )

    assert apply_changes(changes, keyed_fc, "feature_key") == ApplyChangesResult(deleted=2)

    with arcpy.da.SearchCursor(keyed_fc, ["feature_key"]) as cursor:
        assert [row[0] for row in cursor] == [2]


def test_missing_target_raises(tmp_path):
    """Finding 49: a missing target feature class raises instead of logging."""
    changes = _point_changes(
        [{"id": 1, "__change__": "DELETE", "x": 1750000.0, "y": 5900000.0}]
    )
    missing = str(tmp_path / "missing.gdb" / "nothing")

    with pytest.raises(ValueError, match="does not exist"):
        apply_changes(changes, missing, "id")


def test_empty_changes_is_quiet_no_op(tmp_path):
    """Finding 49: an empty changeset is still a no-op, even for a missing target."""
    changes = _point_changes(
        [{"id": 1, "__change__": "DELETE", "x": 1750000.0, "y": 5900000.0}]
    ).iloc[0:0]

    assert apply_changes(changes, str(tmp_path / "missing.gdb" / "nothing"), "id") == ApplyChangesResult()


def test_update_with_typed_dates(target_fc):
    """010: a 0.5 `.sdf` types date fields, and apply_changes accepts them.

    The changeset is built by the arcgis backend, as `.sdf` builds it, so the
    `updated` column is `datetime64[us, UTC]`, not text.
    """
    from datetime import timezone

    from shapely.geometry import Point

    from kapipy.backends import FeatureTable
    from kapipy.backends._registry import get_backend

    ft = FeatureTable(
        {
            "id": ("integer", [1]),
            "updated": ("datetime", [datetime(2024, 5, 6, 7, 8, 9, tzinfo=timezone.utc)]),
            "name": ("string", ["new"]),
            "__change__": ("string", ["UPDATE"]),
        },
        geometry=[Point(1750000.0, 5900000.0)],
        epsg=2193,
    )
    changes = get_backend("arcgis").from_feature_table(ft)
    assert str(changes["updated"].dtype) == "datetime64[us, UTC]"

    apply_changes(changes, target_fc, "id")

    with arcpy.da.SearchCursor(target_fc, ["id", "updated", "name"]) as cursor:
        rows = list(cursor)
    assert rows == [(1, datetime(2024, 5, 6, 7, 8, 9), "new")]


def test_insert_update_delete_counts(keyed_fc):
    """B29: one changeset with every kind returns the counts."""
    changes = _point_changes(
        [
            {"feature_key": 4, "__change__": "INSERT", "x": 1750004.0, "y": 5900000.0},
            {"feature_key": 2, "__change__": "UPDATE", "x": 1750020.0, "y": 5900000.0},
            {"feature_key": 9, "__change__": "UPDATE", "x": 1750090.0, "y": 5900000.0},
            {"feature_key": 1, "__change__": "DELETE", "x": 1750001.0, "y": 5900000.0},
        ]
    )

    result = apply_changes(changes, keyed_fc, "feature_key")

    # id 9 matches no target row, so only one update lands.
    assert result == ApplyChangesResult(inserted=1, updated=1, deleted=1)
    with arcpy.da.SearchCursor(keyed_fc, ["feature_key"]) as cursor:
        assert sorted(row[0] for row in cursor) == [2, 3, 4]


@pytest.fixture
def text_keyed_fc(tmp_path):
    """A point feature class keyed on a TEXT field."""
    gdb = arcpy.management.CreateFileGDB(str(tmp_path), "text.gdb")[0]
    fc = arcpy.management.CreateFeatureclass(
        gdb, "text", "POINT", spatial_reference=arcpy.SpatialReference(2193)
    )[0]
    arcpy.management.AddField(fc, "code", "TEXT")
    with arcpy.da.InsertCursor(fc, ["SHAPE@XY", "code"]) as cursor:
        for i, code in enumerate(("a", "b", "o'c")):
            cursor.insertRow(((1750000.0 + i, 5900000.0), code))
    return fc


def test_delete_with_string_ids(text_keyed_fc):
    """010: string ids are quoted in the delete clause (a latent bug before)."""
    changes = _point_changes(
        [
            {"code": "a", "__change__": "DELETE", "x": 1750000.0, "y": 5900000.0},
            {"code": "o'c", "__change__": "DELETE", "x": 1750002.0, "y": 5900000.0},
        ]
    )

    assert apply_changes(changes, text_keyed_fc, "code") == ApplyChangesResult(deleted=2)
    with arcpy.da.SearchCursor(text_keyed_fc, ["code"]) as cursor:
        assert [row[0] for row in cursor] == ["b"]
