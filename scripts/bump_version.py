#!/usr/bin/env python3
"""Bump the patch version in every tracked place and add a changelog entry.

Used by the release workflow after a Dependabot dependency update is merged.
Prints the new version on stdout.
"""

from __future__ import annotations

import argparse
import re
from datetime import date
from pathlib import Path


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--note",
        action="append",
        default=[],
        help="Changelog bullet for the new version. Repeat for multiple bullets.",
    )
    return parser.parse_args()


def bump_patch(version: str) -> str:
    match = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)", version)
    if not match:
        raise SystemExit(f"Version is not MAJOR.MINOR.PATCH: {version!r}")
    major, minor, patch = (int(part) for part in match.groups())
    return f"{major}.{minor}.{patch + 1}"


def replace_once(text: str, pattern: str, replacement: str, path: str) -> str:
    updated, count = re.subn(pattern, replacement, text, count=1, flags=re.MULTILINE)
    if count != 1:
        raise SystemExit(f"Could not find version in {path}")
    return updated


def main() -> None:
    args = parse_args()
    root = Path(__file__).resolve().parent.parent

    pyproject_path = root / "pyproject.toml"
    pyproject = pyproject_path.read_text(encoding="utf-8")
    match = re.search(r'^version = "([^"]+)"$', pyproject, re.MULTILINE)
    if not match:
        raise SystemExit("Could not find project version in pyproject.toml")
    old_version = match.group(1)
    new_version = bump_patch(old_version)

    pyproject = replace_once(
        pyproject,
        r'^version = "[^"]+"$',
        f'version = "{new_version}"',
        "pyproject.toml",
    )
    pyproject_path.write_text(pyproject, encoding="utf-8")

    constants_path = root / "src/trackfetch/config_pkg/constants.py"
    constants = constants_path.read_text(encoding="utf-8")
    constants = replace_once(
        constants,
        r'^VERSION = "[^"]+"$',
        f'VERSION = "{new_version}"',
        "src/trackfetch/config_pkg/constants.py",
    )
    constants_path.write_text(constants, encoding="utf-8")

    changelog_path = root / "CHANGELOG.md"
    changelog = changelog_path.read_text(encoding="utf-8")
    notes = args.note or ["Updated dependencies."]
    bullets = "\n".join(f"- {note.removeprefix('- ')}" for note in notes)
    section = f"## [{new_version}] - {date.today().isoformat()}\n\n### Changed\n{bullets}\n\n"
    if "## [Unreleased]\n\n" not in changelog:
        raise SystemExit("Could not find ## [Unreleased] section in CHANGELOG.md")
    changelog = changelog.replace(
        "## [Unreleased]\n\n",
        f"## [Unreleased]\n\n{section}",
        1,
    )

    unreleased_link = re.search(
        r"^\[Unreleased\]: (\S+)/compare/v\S+\.\.\.HEAD$",
        changelog,
        re.MULTILINE,
    )
    if unreleased_link:
        compare_base = unreleased_link.group(1)
        old_line = unreleased_link.group(0)
        new_lines = (
            f"[Unreleased]: {compare_base}/compare/v{new_version}...HEAD\n"
            f"[{new_version}]: {compare_base}/compare/v{old_version}...v{new_version}"
        )
        changelog = changelog.replace(old_line, new_lines, 1)
    changelog_path.write_text(changelog, encoding="utf-8")

    print(new_version)


if __name__ == "__main__":
    main()
