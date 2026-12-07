"""Guards for the release workflow (.github/workflows/python-publish.yml).

Each guard checks one rule that must hold before a GitHub Release is built and
sent to PyPI. If any guard fails, the script prints every failure and exits 1,
and nothing is built or published.

Usage (in CI, from the checked-out tag, with full git history):

    python scripts/release_guard.py --tag v0.4.3 --prerelease false
    python scripts/release_guard.py --tag v0.4.3 --docs-only

``--docs-only`` is for the docs redeploy (workflow_dispatch): it checks that the
tag is a final tag, matches ``pyproject.toml`` and is reachable from ``main``.

The guard functions take strings, not files, so the tests run on any Python
the suite supports (``tomllib`` is not in Python 3.10).
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

# PEP 440 public version: release segment, then optional pre, post and dev
# segments. Normalised forms only (for example 0.5.0rc1, not 0.5.0-RC.1), since
# the tag must match `uv version` output exactly.
_VERSION_RE = re.compile(
    r"^(?P<release>\d+(?:\.\d+)*)"
    r"(?P<pre>(?:a|b|rc)\d+)?"
    r"(?P<post>\.post\d+)?"
    r"(?P<dev>\.dev\d+)?$"
)

_PROJECT_VERSION_RE = re.compile(
    r'^\[project\]\s*$.*?^version\s*=\s*"([^"]+)"', re.MULTILINE | re.DOTALL
)


class GuardError(Exception):
    """A release guard failed."""


def version_from_tag(tag: str) -> str:
    """Return the version in a release tag (``v0.4.3`` -> ``0.4.3``)."""
    if not tag.startswith("v"):
        raise GuardError(f"Tag {tag!r} must start with 'v' (for example v0.4.3).")
    version = tag[1:]
    if not _VERSION_RE.match(version):
        raise GuardError(
            f"Tag {tag!r} is not 'v' followed by a normalised PEP 440 version "
            "(for example v0.4.3 or v0.5.0rc1)."
        )
    return version


def is_prerelease(version: str) -> bool:
    """Return True for a PEP 440 pre-release (a, b, rc or dev segment)."""
    match = _VERSION_RE.match(version)
    if not match:
        raise GuardError(f"{version!r} is not a normalised PEP 440 version.")
    return bool(match.group("pre") or match.group("dev"))


def project_version(pyproject_text: str) -> str:
    """Return ``[project] version`` from the text of ``pyproject.toml``."""
    match = _PROJECT_VERSION_RE.search(pyproject_text)
    if not match:
        raise GuardError("pyproject.toml has no [project] version.")
    return match.group(1)


def check_tag_matches_version(tag: str, pyproject_text: str) -> None:
    """The tag, without its 'v', equals the version in ``pyproject.toml``."""
    tag_version = version_from_tag(tag)
    file_version = project_version(pyproject_text)
    if tag_version != file_version:
        raise GuardError(
            f"Tag {tag} does not match pyproject.toml version {file_version}. "
            "Bump the version with `uv version` or fix the tag."
        )


def check_prerelease_flag(tag: str, release_prerelease: bool) -> None:
    """The GitHub Release's pre-release flag matches PEP 440."""
    expected = is_prerelease(version_from_tag(tag))
    if release_prerelease != expected:
        if expected:
            raise GuardError(
                f"{tag} is a PEP 440 pre-release, but the GitHub Release is not "
                "marked 'Set as a pre-release'."
            )
        raise GuardError(
            f"{tag} is a final version, but the GitHub Release is marked "
            "'Set as a pre-release'."
        )


def check_changelog_section(tag: str, changelog_text: str) -> None:
    """``CHANGELOG.md`` has a ``## [X.Y.Z]`` heading for this version."""
    version = version_from_tag(tag)
    heading = re.compile(rf"^## \[{re.escape(version)}\](?:\s|$)", re.MULTILINE)
    if not heading.search(changelog_text):
        raise GuardError(
            f"CHANGELOG.md has no '## [{version}]' section. Move '## Unreleased' "
            "under the new version heading in the release PR."
        )


def is_ancestor(commit: str, branch_ref: str, repo: Path | str = ".") -> bool:
    """Return True if ``commit`` is reachable from ``branch_ref``."""
    result = subprocess.run(
        ["git", "merge-base", "--is-ancestor", commit, branch_ref],
        cwd=repo,
        capture_output=True,
        text=True,
    )
    if result.returncode == 0:
        return True
    if result.returncode == 1:
        return False
    raise GuardError(
        f"git could not compare {commit} with {branch_ref}: {result.stderr.strip()}"
    )


def check_final_reachable_from_main(
    tag: str, main_ref: str = "origin/main", repo: Path | str = "."
) -> None:
    """A final tag's commit is reachable from ``main``. Pre-releases are exempt."""
    if is_prerelease(version_from_tag(tag)):
        return
    if not is_ancestor(f"{tag}^{{commit}}", main_ref, repo):
        raise GuardError(
            f"{tag} is a final tag, but its commit is not reachable from "
            f"{main_ref}. Final Releases must target main."
        )


def run_guards(
    tag: str,
    *,
    prerelease: bool | None,
    pyproject_text: str,
    changelog_text: str,
    main_ref: str = "origin/main",
    repo: Path | str = ".",
    docs_only: bool = False,
) -> list[str]:
    """Run every guard and return the failure messages (empty when all pass)."""
    checks = [lambda: check_tag_matches_version(tag, pyproject_text)]
    if docs_only:

        def check_final() -> None:
            if is_prerelease(version_from_tag(tag)):
                raise GuardError(f"{tag} is a pre-release; docs deploy only from final tags.")

        checks.append(check_final)
    else:
        if prerelease is None:
            raise ValueError("prerelease is required unless docs_only is set")
        checks.append(lambda: check_prerelease_flag(tag, prerelease))
        checks.append(lambda: check_changelog_section(tag, changelog_text))
    checks.append(lambda: check_final_reachable_from_main(tag, main_ref, repo))

    failures = []
    for check in checks:
        try:
            check()
        except GuardError as exc:
            # A malformed tag fails every check with the same message: list it once.
            if str(exc) not in failures:
                failures.append(str(exc))
    return failures


def _parse_bool(value: str) -> bool:
    if value.lower() in {"true", "1"}:
        return True
    if value.lower() in {"false", "0"}:
        return False
    raise argparse.ArgumentTypeError(f"expected true or false, got {value!r}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--tag", required=True, help="Release tag, for example v0.4.3")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument(
        "--prerelease",
        type=_parse_bool,
        help="The GitHub Release's pre-release flag (true or false)",
    )
    group.add_argument(
        "--docs-only",
        action="store_true",
        help="Docs redeploy: the tag must be final and reachable from main",
    )
    parser.add_argument("--main-ref", default="origin/main")
    parser.add_argument("--root", default=".", help="Repository root")
    args = parser.parse_args(argv)

    root = Path(args.root)
    failures = run_guards(
        args.tag,
        prerelease=args.prerelease,
        pyproject_text=(root / "pyproject.toml").read_text(encoding="utf-8"),
        changelog_text=(root / "CHANGELOG.md").read_text(encoding="utf-8"),
        main_ref=args.main_ref,
        repo=root,
        docs_only=args.docs_only,
    )
    for failure in failures:
        print(f"::error::{failure}")
    if failures:
        print(f"{len(failures)} release guard(s) failed for {args.tag}.")
        return 1
    print(f"All release guards passed for {args.tag}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
