"""Tests for the release workflow guards (scripts/release_guard.py, B13)."""

import importlib.util
import shutil
import subprocess
from pathlib import Path

import pytest

_SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "release_guard.py"
_spec = importlib.util.spec_from_file_location("release_guard", _SCRIPT)
guard = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(guard)

PYPROJECT = """\
[build-system]
requires = ["setuptools>=64"]

[project]
name = "kapipy"
version = "{version}"
"""

CHANGELOG = """\
# Changelog

## Unreleased

## [0.4.3] - 2026-12-10

### Fixed

- Something.

## [0.4.2] - 2025-10-25
"""


# --- tag and version -------------------------------------------------------


@pytest.mark.parametrize(
    "version, expected",
    [
        ("0.4.3", False),
        ("1.0.0", False),
        ("1.0.0.post1", False),
        ("0.5.0rc1", True),
        ("0.5.0a2", True),
        ("0.5.0b1", True),
        ("0.5.0.dev3", True),
    ],
)
def test_is_prerelease(version, expected):
    assert guard.is_prerelease(version) is expected


@pytest.mark.parametrize("tag", ["0.4.3", "v0.4.3_beta", "v0.5.0-rc.1", "vfoo"])
def test_malformed_tag_is_rejected(tag):
    with pytest.raises(guard.GuardError):
        guard.version_from_tag(tag)


def test_tag_matches_pyproject_version():
    guard.check_tag_matches_version("v0.4.3", PYPROJECT.format(version="0.4.3"))


def test_tag_differs_from_pyproject_version():
    with pytest.raises(guard.GuardError, match="does not match pyproject.toml version 0.4.2"):
        guard.check_tag_matches_version("v0.4.3", PYPROJECT.format(version="0.4.2"))


def test_project_version_ignores_other_tables():
    text = '[tool.other]\nversion = "9.9.9"\n\n' + PYPROJECT.format(version="0.4.3")
    assert guard.project_version(text) == "0.4.3"


# --- pre-release flag ------------------------------------------------------


@pytest.mark.parametrize("tag, flag", [("v0.4.3", False), ("v0.5.0rc1", True)])
def test_prerelease_flag_matches(tag, flag):
    guard.check_prerelease_flag(tag, flag)


def test_final_tag_marked_prerelease_fails():
    with pytest.raises(guard.GuardError, match="final version"):
        guard.check_prerelease_flag("v0.4.3", True)


def test_rc_tag_not_marked_prerelease_fails():
    with pytest.raises(guard.GuardError, match="PEP 440 pre-release"):
        guard.check_prerelease_flag("v0.5.0rc1", False)


# --- changelog -------------------------------------------------------------


def test_changelog_has_section():
    guard.check_changelog_section("v0.4.3", CHANGELOG)


def test_changelog_missing_section_fails():
    with pytest.raises(guard.GuardError, match=r"no '## \[0.4.4\]' section"):
        guard.check_changelog_section("v0.4.4", CHANGELOG)


def test_changelog_section_is_not_a_prefix_match():
    # '## [0.4.3]' must not satisfy a tag for 0.4.
    with pytest.raises(guard.GuardError):
        guard.check_changelog_section("v0.4", CHANGELOG)


# --- reachable from main ---------------------------------------------------


def _git(repo, *args):
    subprocess.run(
        ["git", "-c", "user.name=test", "-c", "user.email=test@example.invalid", *args],
        cwd=repo,
        check=True,
        capture_output=True,
    )


@pytest.fixture
def repo(tmp_path):
    """A repo where v0.4.3 is on main and v0.4.4 / v0.5.0rc1 are only on develop."""
    if shutil.which("git") is None:
        pytest.skip("git is not installed")
    _git(tmp_path, "init", "-q", "-b", "main")
    _git(tmp_path, "commit", "-q", "--allow-empty", "-m", "first")
    _git(tmp_path, "tag", "v0.4.3")
    _git(tmp_path, "checkout", "-q", "-b", "develop")
    _git(tmp_path, "commit", "-q", "--allow-empty", "-m", "on develop")
    _git(tmp_path, "tag", "-a", "v0.4.4", "-m", "annotated")
    _git(tmp_path, "tag", "v0.5.0rc1")
    return tmp_path


def test_final_tag_on_main_passes(repo):
    guard.check_final_reachable_from_main("v0.4.3", "main", repo)


def test_final_tag_not_on_main_fails(repo):
    # Annotated tag, so this also checks that the tag is peeled to its commit.
    with pytest.raises(guard.GuardError, match="not reachable from main"):
        guard.check_final_reachable_from_main("v0.4.4", "main", repo)


def test_prerelease_tag_off_main_is_allowed(repo):
    guard.check_final_reachable_from_main("v0.5.0rc1", "main", repo)


def test_unknown_main_ref_is_an_error(repo):
    with pytest.raises(guard.GuardError, match="git could not compare"):
        guard.check_final_reachable_from_main("v0.4.3", "origin/main", repo)


# --- all guards together ---------------------------------------------------


def _run(repo, tag, prerelease, version, docs_only=False):
    return guard.run_guards(
        tag,
        prerelease=prerelease,
        pyproject_text=PYPROJECT.format(version=version),
        changelog_text=CHANGELOG,
        main_ref="main",
        repo=repo,
        docs_only=docs_only,
    )


def test_all_guards_pass(repo):
    assert _run(repo, "v0.4.3", False, "0.4.3") == []


def test_every_failure_is_reported(repo):
    failures = _run(repo, "v0.4.4", True, "0.4.2")
    assert len(failures) == 4
    assert any("does not match" in f for f in failures)
    assert any("pre-release" in f for f in failures)
    assert any("CHANGELOG.md" in f for f in failures)
    assert any("not reachable" in f for f in failures)


def test_malformed_tag_reported_once(repo):
    assert len(_run(repo, "v0.4.3_beta", False, "0.4.3")) == 1


def test_docs_only_rejects_prerelease(repo):
    failures = _run(repo, "v0.5.0rc1", None, "0.5.0rc1", docs_only=True)
    assert failures == ["v0.5.0rc1 is a pre-release; docs deploy only from final tags."]


def test_docs_only_skips_changelog_and_flag(repo):
    # A docs redeploy has no Release flag; the changelog check is not needed.
    assert _run(repo, "v0.4.3", None, "0.4.3", docs_only=True) == []


def test_main_exit_codes(repo):
    (repo / "pyproject.toml").write_text(PYPROJECT.format(version="0.4.3"), encoding="utf-8")
    (repo / "CHANGELOG.md").write_text(CHANGELOG, encoding="utf-8")
    common = ["--main-ref", "main", "--root", str(repo)]
    assert guard.main(["--tag", "v0.4.3", "--prerelease", "false", *common]) == 0
    assert guard.main(["--tag", "v0.4.3", "--prerelease", "true", *common]) == 1
