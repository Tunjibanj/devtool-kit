#!/usr/bin/env python3
"""Print where the work stands: branch, specs, last gate run, blocked tasks.

Shown at the start of every Claude Code session, so that a new session knows
the state of the work from the repository itself and not from memory.

Usage:
    python3.12 devtool_kit/status.py

Python 3.12, standard library only.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import check_spec
import run_gates

REPO_ROOT = check_spec.REPO_ROOT


def git(root: Path, *arguments: str) -> str:
    result = subprocess.run(["git", *arguments], cwd=root, capture_output=True, text=True, check=False)
    return result.stdout.strip() if result.returncode == 0 else ""


FRESH_EVENTS = ("schedule", "workflow_dispatch")
PIPELINE_FILE = "ci.yml"


def ask_github(root: Path) -> str | None:
    """The latest pipeline runs on main, as GitHub lists them; None if it cannot be asked."""
    command = ["gh", "run", "list", "--workflow", PIPELINE_FILE, "--branch", "main", "--limit", "40"]
    command += ["--json", "conclusion,status,event,headSha"]
    try:
        result = subprocess.run(command, cwd=root, capture_output=True, text=True, check=False, timeout=15)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return result.stdout if result.returncode == 0 else None


def _outcome(run: dict[str, object]) -> str:
    commit = str(run.get("headSha") or "")[:10] or "unknown"
    if run.get("status") != "completed":
        return f"still running (commit {commit})"
    passed = run.get("conclusion") == "success"
    return f"{'passed' if passed else 'FAILED'} (commit {commit})"


def pipeline_lines(answer: str | None) -> list[str]:
    """The latest run on main, and the latest run in which nothing was reused."""
    try:
        runs = json.loads(answer) if answer is not None else None
    except json.JSONDecodeError:
        runs = None
    if not isinstance(runs, list) or not all(isinstance(run, dict) for run in runs):
        return ["Pipeline on main: GitHub could not be asked, so its result is not known"]
    if not runs:
        return ["Pipeline on main: no run yet"]
    fresh = next((run for run in runs if run.get("event") in FRESH_EVENTS), None)
    return [
        f"Pipeline on main: {_outcome(runs[0])}",
        f"Last fresh pipeline run: {_outcome(fresh) if fresh else 'none among the latest runs'}",
    ]


def status(root: Path = REPO_ROOT, *, github: str | bool | None = True) -> str:
    """`github`: the answer to use in place of asking GitHub (for tests); True means ask."""
    lines = ["WHERE THE WORK STANDS"]
    branch = git(root, "rev-parse", "--abbrev-ref", "HEAD") or "(not a git repository)"
    changed = len([line for line in git(root, "status", "--porcelain").splitlines() if line])
    lines.append(f"Branch: {branch}" + (f"  ({changed} uncommitted change(s))" if changed else ""))
    last = git(root, "log", "-1", "--format=%h %s")
    if last:
        lines.append(f"Last commit: {last}")

    drafts: list[str] = []
    approved: list[str] = []
    for path in check_spec.find_specs(root / "docs" / "specs"):
        try:
            header = check_spec.read_spec(path).header
        except (check_spec.SpecFormatError, OSError, UnicodeDecodeError):
            drafts.append(f"{path.name} (cannot be read)")
            continue
        entry = f"{header.get('id')} {header.get('title')} ({header.get('size')})"
        (approved if header.get("status") == "approved" else drafts).append(entry)
    lines.append(f"Specs: {len(approved)} approved, {len(drafts)} in draft")
    lines += [f"  draft: {entry}" for entry in drafts]

    gates = root / run_gates.RESULT_FILE
    if gates.is_file():
        record = json.loads(gates.read_text(encoding="utf-8"))
        fresh = (
            "this commit" if record.get("commit") == git(root, "rev-parse", "HEAD") else "an earlier commit"
        )
        lines.append(f"Last gate run: {record.get('set')} set, {record.get('result')}, on {fresh}")
        lines += [
            f"  failed: {check['number']} {check['name']} ({check['part']})"
            for check in record.get("checks", [])
            if check.get("status") == run_gates.FAIL
        ]
    else:
        lines.append("Last gate run: none recorded")
    lines += pipeline_lines(ask_github(root) if github is True else (github or None))

    blocked = sorted((root / ".devtool_kit" / "blocked").glob("*.md"))
    if blocked:
        lines.append(f"Blocked tasks: {len(blocked)}")
        lines += [f"  {path.name}" for path in blocked]

    lessons = root / "docs" / "lessons.md"
    if lessons.is_file():
        count = sum(1 for line in lessons.read_text(encoding="utf-8").split("\n") if line.startswith("## L-"))
        lines.append(f"Open lessons: {count}")
    lines.append("Rules: no code without an approved spec; only the CTO approves specs and merges.")
    return "\n".join(lines)


if __name__ == "__main__":
    print(status())
