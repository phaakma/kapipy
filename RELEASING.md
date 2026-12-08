# Releasing kapipy

Publishing a GitHub Release by hand is the one step that sends a version to PyPI. The release workflow, `.github/workflows/python-publish.yml`, runs when a Release is published. Drafts do not trigger it, so you can draft a Release and check it first. The workflow never creates or edits a Release.

## Versions and tags

- The version lives only in `pyproject.toml`. Bump it with `uv version --bump patch|minor|major`, or set it with `uv version 0.5.0rc1`.
- Tags are `v` plus the PEP 440 version: `v0.4.3`, `v0.5.0rc1`, `v1.0.0`.
- **Final** Releases target `main`. **Pre-releases** (`a`, `b`, `rc`, `dev`) target `develop` and are marked *Set as a pre-release*.

## Final release

1. Open a release PR from `develop` into `main`, using the release template: `https://github.com/phaakma/kapipy/compare/main...develop?template=release.md`.
2. In the PR, bump the version with `uv version`, and move `## Unreleased` in `CHANGELOG.md` under `## [X.Y.Z] - YYYY-MM-DD`.
3. Work through the template's checklist: CI green, the arcpy gate (`scripts/arcpy-gate.ps1`, output pasted into the PR), live tests, and `uv run mkdocs build --strict`.
4. Merge with a **merge commit** (not squash).
5. Draft a GitHub Release: target `main`, new tag `vX.Y.Z`, notes pasted from the changelog section. Leave *Set as a pre-release* unticked.
6. Publish the Release, and watch the workflow:
   - **guard**: the tag equals the `pyproject.toml` version, the pre-release flag matches the version, a final tag is reachable from `main`, and `CHANGELOG.md` has a `## [X.Y.Z]` section;
   - **build**: builds the sdist and wheel once;
   - **test-wheel**: runs the CI matrix (`ci.yml`) on that wheel: every extra and Python version installs kapipy from it, plus `ruff check` and the docs build;
   - **pypi-publish**: publishes to PyPI through trusted publishing;
   - **deploy-docs**: deploys the docs site from the tag (final Releases only).
7. Check https://pypi.org/p/kapipy and https://phaakma.github.io/kapipy/.
8. Merge `main` back into `develop`.

## Pre-release

As above, but without the release PR: bump the version and add the changelog section on `develop`, run the checks, then publish a Release that targets `develop`, with tag `vX.Y.ZrcN` and *Set as a pre-release* ticked. The docs are not deployed.

## Hotfix

Only crash and silent-wrong-result fixes qualify. Branch `hotfix/X.Y.Z` from `main`, open a release PR into `main`, release as a final, then merge `main` back into `develop`.

## When a guard fails

Nothing has reached PyPI. Fix the cause, delete the Release **and its tag**, and publish again.

If a later job fails after PyPI has the version, do not reuse the version: PyPI never accepts the same file twice. Fix the cause and release the next patch.

## Redeploying the docs

To rebuild the docs site from an existing final tag, for example after a failed or interrupted deploy, run the workflow by hand (**Actions → Upload Python Package → Run workflow**) and enter the tag. This only deploys the docs; it never publishes to PyPI. Preview docs locally with `uv run mkdocs serve`.
