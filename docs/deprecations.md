# Deprecations

Deprecated APIs keep working until their removal release and emit a warning that links to their row on this page. The warning names the replacement.

| API | Kind | Deprecated in | Removal | Replacement | Notes |
|---|---|---|---|---|---|
| <a id="gisk-get"></a>`GISK.get` | method | 0.5.0 | 1.0.0 | `GISK.content` and the item methods | Raw requests go through the GISK's own HTTP client, which is internal. Errors raise the `kapipy.custom_errors` exceptions. Emits `DeprecationWarning`. |
