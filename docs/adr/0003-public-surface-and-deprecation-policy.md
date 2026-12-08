# The public surface is defined explicitly, and only it is protected by deprecation until 1.0

Kapipy promises that nothing public is removed before 1.0. Until now, "public" was never defined: every module could be imported, and the docs imported `GISK` from `kapipy.gis`. The 0.5 refactor replaces most of `conversion.py`, `wfs_utils.py` and `export.py`. If every importable name counted as public, all of that code would have to keep working, with warnings, until 1.0. We decided:

- **Public** means what `docs/reference.md` documents, anything reachable from a `GISK` object (including `CropFeature`), and `kapipy.helpers.apply_changes` (used in the examples). Top-level `kapipy` exports `GISK`, `AUDIT_MANAGER`, `KapipyError` and its subclasses, and `__version__`, with an `__all__`.
- **Internal** means everything else, including `kapipy.conversion`, `kapipy.wfs_utils`, `kapipy.export` and `kapipy.session_manager`. Internal code can change or be deleted in any release, with a changelog note, without a deprecation cycle.
- **Deprecating public API:** a `DeprecationWarning` for API that is going away, and a `FutureWarning` for behaviour that will change. Both come from one private helper, with `stacklevel` pointing at the caller. Each deprecation is listed in the changelog and on one docs page, with its removal version.

## Considered options

- **Every importable name is public:** the safest for users who imported internals. Rejected because it would freeze about 900 lines of paired gdf/sdf conversion code that ADR 0002 replaces.
- **Underscore-prefix every internal module now:** this makes the boundary obvious in code, but renaming the modules is itself a breaking change for anyone who imported them. The documented rule gives the same freedom without the churn. Internal modules may still be renamed later.

## Consequences

- The 0.5 changelog states that `conversion`, `wfs_utils`, `export` and `session_manager` are internal, and names the public replacement for each common use: `resp.to(name)` or the `.df`/`.gdf`/`.sdf` shortcuts, and `query()`/`export()` with `filter_crs=`.
- **Permanent import paths:** `from kapipy.gis import GISK` is public and is never deprecated, including after 1.0. It deliberately mirrors `from arcgis.gis import GIS` in the ArcGIS API for Python, and it is the import the docs, README and examples teach. `from kapipy import GISK` is an equivalent alias, mentioned once. `kapipy.helpers.apply_changes` and `kapipy.custom_errors` (an alias of the `KapipyError` family, because users write `except` clauses against it) are also permanent. A characterisation test asserts that `from kapipy.gis import GISK` imports without a warning.
- Other submodule paths (for example `kapipy.audit_manager.AuditManager` or `kapipy.wfs_response.WFSResponse`) are internal. Their objects are reached through `GISK` or the top-level exports, and the reference docs show only public paths.
- Adding an entry to `docs/reference.md` makes that API public: review it as such and list it under **Added** in the changelog. A test asserts that every reference target imports from a public path.
- Deprecation warnings use one message template naming the version deprecated in, the removal version, the replacement, and an anchor on the docs Deprecations page. A test asserts that every anchor exists on that page.
