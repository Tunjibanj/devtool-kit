#!/usr/bin/env python3
"""Fail a change to product code that has no approved spec behind it.

The change is every file added, altered, removed or renamed since the branch
left main, with what is in the working folder and not yet committed, tracked
or not. If any of it is product code, the change must add, in a test file, a
line tagged `proves: SPEC-NNN AC-N` for a criterion an approved spec has.

Product code is every file that is not in the tooling's own folders or a
document, as routing.toml says (see SPEC-005).

The library update service (GITHUB_ACTOR is dependabot[bot]) may change the
dependency files alone without a tag.

Usage:
    python3.12 devtool_kit/check_change_has_spec.py

Exit code 0 when a spec stands behind the change, 1 otherwise, and 1 when the
change cannot be seen.

Python 3.12, standard library only.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import check_criteria
import check_spec
import route_reviewers

REPO_ROOT = check_spec.REPO_ROOT
DEPENDENCY_FILES = frozenset(
    {"pyproject.toml", "uv.lock", "package.json", "package-lock.json", "pnpm-lock.yaml", "yarn.lock"}
)
UPDATE_SERVICE = "dependabot[bot]"


class CheckError(Exception):
    """The change cannot be seen, so it cannot be passed."""


def run_git(root: Path, *args: str) -> str:
    try:
        done = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, check=False)
    except OSError as error:
        raise CheckError(f"git cannot be asked: {error}") from error
    if done.returncode != 0:
        raise CheckError(f"git {' '.join(args)} failed: {done.stderr.strip()}")
    return done.stdout


def _resolves(root: Path, ref: str) -> bool:
    try:
        run_git(root, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}")
    except CheckError:
        return False
    return True


def measuring_point(root: Path) -> str:
    """The commit where the present commit left origin/main, or main."""
    run_git(root, "rev-parse", "--git-dir")  # fails clearly when git cannot be asked at all
    for ref in ("origin/main", "main"):
        if _resolves(root, ref):
            return run_git(root, "merge-base", "HEAD", ref).strip()
    raise CheckError("neither origin/main nor main can be found, so the change cannot be measured")


def changed_files(root: Path, base: str) -> tuple[list[str], set[str]]:
    """Changed files (renames as both names), and which of them are untracked."""
    tracked = run_git(root, "diff", "--no-renames", "--name-only", base).splitlines()
    untracked = run_git(root, "ls-files", "--others", "--exclude-standard").splitlines()
    return sorted({*tracked, *untracked} - {""}), set(untracked)


def is_product(routing: route_reviewers.Routing, file: str) -> bool:
    if route_reviewers._matches(file, routing.tooling):
        return False
    return not route_reviewers._matches(file, routing.ignore)


def added_lines(root: Path, base: str, file: str, untracked: set[str]) -> list[str]:
    if file in untracked:
        try:
            return (root / file).read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeDecodeError):
            return []
    diff = run_git(root, "diff", "--no-renames", "-U0", base, "--", file)
    return [line[1:] for line in diff.splitlines() if line.startswith("+") and not line.startswith("+++")]


def has_spec_tag(root: Path, base: str, files: list[str], untracked: set[str]) -> bool:
    approved, _ = check_criteria.approved_criteria(root / "docs" / "specs")
    for file in files:
        if not check_criteria.TEST_FILE.search(file):
            continue
        for line in added_lines(root, base, file, untracked):
            for match in check_criteria.TAG.finditer(line):
                criteria = approved.get(match.group(1), [])
                if any(c in criteria for c in check_criteria.CRITERION_ID.findall(match.group(2))):
                    return True
    return False


def check(root: Path, config: Path) -> tuple[bool, list[str]]:
    """Whether the change passes, and the product files left without a spec."""
    try:
        routing = route_reviewers.load_routing(config)
    except route_reviewers.RoutingError as error:
        raise CheckError(f"the routing settings cannot be read: {error}") from error
    base = measuring_point(root)
    files, untracked = changed_files(root, base)
    product = [file for file in files if is_product(routing, file)]
    if not product:
        return True, []
    if os.environ.get("GITHUB_ACTOR") == UPDATE_SERVICE and all(
        Path(file).name in DEPENDENCY_FILES for file in product
    ):
        return True, []
    if has_spec_tag(root, base, files, untracked):
        return True, []
    return False, product


def main(argv: list[str] | None = None, *, root: Path = REPO_ROOT) -> int:
    parser = argparse.ArgumentParser(description="Fail product code that has no approved spec behind it.")
    parser.add_argument("--config", type=Path, default=route_reviewers.DEFAULT_CONFIG)
    args = parser.parse_args(argv)
    try:
        passed, product = check(root, args.config)
    except CheckError as error:
        print(f"FAIL    the change cannot be checked: {error}")
        return 1
    if passed:
        print("PASS    a spec stands behind this change, or it changes no product code.")
        return 0
    print("FAIL    product code changed with no approved spec behind it.")
    print("        Add a test tagged 'proves: SPEC-NNN AC-N' for an approved spec's criterion.")
    for file in product:
        print(f"        {file}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
