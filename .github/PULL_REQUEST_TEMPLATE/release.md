## Release X.Y.Z

<!-- Release PR: develop (or hotfix/X.Y.Z) into main, merged with a merge commit. See RELEASING.md. -->

## Checklist

- [ ] 1. Version bumped with `uv version`; `## Unreleased` moved under `## [X.Y.Z] - YYYY-MM-DD` in `CHANGELOG.md`.
- [ ] 2. CI is green on the release commit.
- [ ] 3. The arcpy gate passed (`scripts/arcpy-gate.ps1`); its output is pasted below.
- [ ] 4. Live tests pass (the latest nightly, or a local `pytest --run-live`).
- [ ] 5. `uv run mkdocs build --strict` passes.
- [ ] 6. Finals from 0.5 on: the Deprecations page lists every deprecation with its removal version, and the upgrade guide is present.
- [ ] 7. After the merge: draft a GitHub Release on `main` (tag `vX.Y.Z`, notes from the changelog), publish it, watch the release workflow, and check the PyPI page and the docs site. For finals, merge `main` back into `develop`.

## arcpy gate output

```text
(paste here)
```
