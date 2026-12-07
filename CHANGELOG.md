# Changelog

All notable changes to kapipy are recorded in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).
Changes to internal modules are listed under **Changed** and tagged "(internal)".

## Unreleased

### Added

- This changelog, also published as the Changelog page of the documentation.
- A pull request template with a changelog checklist item.

### Changed

- (internal) Tests that call the live Koordinates API are marked `live` and no longer run on every `pytest` run (finding 37). Run them with `pytest --run-live`, which fails if `LINZ_API_KEY` is not set. The `live` and `arcpy` markers are registered and `--strict-markers` is on.
- (internal) The test suite loads `.env` with `override=True`, so a stale `LINZ_API_KEY` in the shell no longer wins over the key in `.env` (finding 46).
- (internal) `respx` is added as a development dependency for faking HTTP in tests.

Releases before 0.4.3: see the git history and [PyPI](https://pypi.org/project/kapipy/#history).
