"""apply_changes pure logic (ticket 010, B29): runs in every CI job, no arcpy."""

import builtins
import sys

import pytest

pd = pytest.importorskip("pandas")

from kapipy import helpers  # noqa: E402
from kapipy.data_classes import ApplyChangesResult  # noqa: E402
from kapipy.helpers import delete_clause, excluded_fields, split_changes  # noqa: E402


def test_split_changes():
    df = pd.DataFrame(
        {"id": [1, 2, 3, 4, 5], "__change__": ["INSERT", "UPDATE", "DELETE", "UPDATE", "OTHER"]}
    )
    inserts, updates, deletes = split_changes(df)
    assert list(inserts["id"]) == [1]
    assert list(updates["id"]) == [2, 4]
    assert list(deletes["id"]) == [3]


def test_split_changes_needs_change_column():
    with pytest.raises(ValueError, match="__change__"):
        split_changes(pd.DataFrame({"id": [1]}))


def test_delete_clause_numbers_unquoted():
    assert delete_clause('"id"', pd.Series([1, 2])) == '"id" IN (1,2)'


def test_delete_clause_strings_quoted_and_escaped():
    # The latent bug ticket 010 names: string ids were not quoted.
    assert delete_clause("key", ["a", "o'neil"]) == "key IN ('a','o''neil')"


def test_excluded_fields_ignores_missing_names():
    source = {"OIDFieldName": "OBJECTID", "globalIDFieldName": "", "createdAtFieldName": None}
    target = {"OIDFieldName": "ObjectId", "editorFieldName": "Editor"}
    assert excluded_fields(source, target) == {"objectid", "editor"}


def test_result_defaults_to_zero():
    assert ApplyChangesResult() == ApplyChangesResult(inserted=0, updated=0, deleted=0)


def test_missing_arcpy_names_pro_and_enterprise(monkeypatch):
    monkeypatch.delitem(sys.modules, "arcpy", raising=False)
    real_import = builtins.__import__

    def no_arcpy(name, *args, **kwargs):
        if name == "arcpy":
            raise ImportError("No module named 'arcpy'")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", no_arcpy)
    with pytest.raises(ImportError, match="ArcGIS Pro or ArcGIS Enterprise"):
        helpers.apply_changes(pd.DataFrame({"__change__": []}), "fc", "id")


def test_has_arcpy_is_deprecated():
    import kapipy.gis

    with pytest.warns(DeprecationWarning, match="has_arcpy"):
        assert isinstance(kapipy.gis.has_arcpy, bool)


def test_import_helpers_loads_no_arcpy_or_arcgis(run_python):
    code = "import sys, kapipy.helpers; print('arcpy' in sys.modules, 'arcgis' in sys.modules)"
    out = run_python(code, capture_output=True, text=True, check=True)
    assert out.stdout.split() == ["False", "False"]
