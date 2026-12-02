#!/usr/bin/env python3
"""Check that a pull request may be merged, and merge it only if it may.

On a free GitHub plan a private repository cannot be made to refuse a merge
when the pipeline has failed. This script is that refusal, done here: it asks
GitHub for the facts and merges only when every one of them holds.

    - the pull request is open, is not a draft, and targets main
    - GitHub reports no conflict with main
    - the check named "CI passed" has completed successfully on the pull
      request's latest commit
    - no other check on that commit has failed or is still running
    - the pull request's description carries the loop's report, and the report
      says READY FOR THE CTO

The merge is tied to the exact commit that was checked: if anything is pushed
between the check and the merge, GitHub refuses it.

Usage:
    python3.12 devtool_kit/merge_pr.py check 12     # report only, changes nothing
    python3.12 devtool_kit/merge_pr.py merge 12     # check, then merge if everything holds

Merging is the CTO's decision alone. "merge" is run only when the CTO says to
merge that pull request, and the repository settings make every run of this
script ask for confirmation. The pull request must be merged with this command
and not with the button on the website, which does not check anything.

Exit code 0 when the pull request may be merged (and, for "merge", was);
1 when it may not.

Python 3.12, standard library only. Needs the GitHub command-line tool, gh.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
REQUIRED_CHECK = "CI passed"
READY_LINE = "**Status: READY FOR THE CTO**"
FIELDS = "number,title,state,isDraft,baseRefName,headRefName,headRefOid,mergeable,body,statusCheckRollup"


class GitHubError(Exception):
    """GitHub could not be asked, or did not answer as expected."""


def gh(arguments: list[str], *, executable: str = "gh", root: Path = REPO_ROOT) -> str:
    try:
        result = subprocess.run(
            [executable, *arguments], cwd=root, capture_output=True, text=True, check=False, timeout=120
        )
    except FileNotFoundError as error:
        raise GitHubError("the GitHub command-line tool (gh) is not installed") from error
    except subprocess.TimeoutExpired as error:
        raise GitHubError("GitHub did not answer within 120 seconds") from error
    if result.returncode != 0:
        raise GitHubError((result.stderr or result.stdout).strip() or "gh failed")
    return result.stdout


def fetch(number: int, *, executable: str = "gh", root: Path = REPO_ROOT) -> dict[str, Any]:
    text = gh(["pr", "view", str(number), "--json", FIELDS], executable=executable, root=root)
    try:
        data = json.loads(text)
    except json.JSONDecodeError as error:
        raise GitHubError("GitHub's answer could not be read") from error
    if not isinstance(data, dict):
        raise GitHubError("GitHub's answer could not be read")
    return data


def _check_state(check: dict[str, Any]) -> tuple[str, str]:
    """A check's name and one of: passed, failed, running."""
    name = str(check.get("name") or check.get("context") or "unnamed check")
    # Two shapes: a check run (status + conclusion) or a commit status (state).
    if "state" in check and "status" not in check:
        state = str(check.get("state", "")).upper()
        if state == "SUCCESS":
            return name, "passed"
        return name, "running" if state in ("PENDING", "EXPECTED") else "failed"
    if str(check.get("status", "")).upper() != "COMPLETED":
        return name, "running"
    conclusion = str(check.get("conclusion", "")).upper()
    return name, "passed" if conclusion in ("SUCCESS", "NEUTRAL", "SKIPPED") else "failed"


def problems(pr: dict[str, Any]) -> list[str]:
    """Every reason this pull request may not be merged. Empty means it may."""
    found: list[str] = []
    if pr.get("state") != "OPEN":
        found.append(f"the pull request is {str(pr.get('state', 'unknown')).lower()}, not open")
    if pr.get("isDraft"):
        found.append("the pull request is a draft")
    if pr.get("baseRefName") != "main":
        found.append(f"it targets {pr.get('baseRefName')!r}, not main")
    mergeable = pr.get("mergeable")
    if mergeable == "CONFLICTING":
        found.append("it conflicts with main")
    elif mergeable != "MERGEABLE":
        found.append("GitHub has not yet confirmed that it can be merged without conflict; try again shortly")

    checks = [_check_state(check) for check in pr.get("statusCheckRollup") or [] if isinstance(check, dict)]
    required = [state for name, state in checks if name == REQUIRED_CHECK]
    if not required:
        found.append(f'the check "{REQUIRED_CHECK}" has not run on the latest commit')
    elif any(state == "running" for state in required):
        found.append(f'the check "{REQUIRED_CHECK}" is still running')
    elif any(state != "passed" for state in required):
        found.append(f'the check "{REQUIRED_CHECK}" failed')
    for name, state in checks:
        if name != REQUIRED_CHECK and state == "failed":
            found.append(f'the check "{name}" failed')
        elif name != REQUIRED_CHECK and state == "running":
            found.append(f'the check "{name}" is still running')

    body = str(pr.get("body") or "")
    if "**Status:" not in body:
        found.append("the description does not carry the loop's pull request report")
    elif READY_LINE not in body:
        found.append("the pull request report in the description does not say READY FOR THE CTO")
    return found


def describe(pr: dict[str, Any], found: list[str]) -> str:
    head = str(pr.get("headRefOid", ""))[:10]
    lines = [
        f"PULL REQUEST {pr.get('number')}: {pr.get('title')}",
        f"  branch {pr.get('headRefName')} at {head}",
    ]
    for check in pr.get("statusCheckRollup") or []:
        if isinstance(check, dict):
            name, state = _check_state(check)
            lines.append(f"  check  {name}: {state}")
    if found:
        lines.append("MAY NOT BE MERGED")
        lines += [f"  - {reason}" for reason in found]
    else:
        lines.append("MAY BE MERGED: every condition holds")
    return "\n".join(lines)


def main(argv: list[str] | None = None, *, root: Path = REPO_ROOT) -> int:
    parser = argparse.ArgumentParser(
        description="Check a pull request, and merge it only if it may be merged."
    )
    parser.add_argument("--gh-executable", default="gh", help=argparse.SUPPRESS)
    commands = parser.add_subparsers(dest="command", required=True)
    for name, text in (("check", "report whether it may be merged"), ("merge", "check, then merge")):
        sub = commands.add_parser(name, help=text)
        sub.add_argument("number", type=int)
    args = parser.parse_args(argv)

    try:
        pr = fetch(args.number, executable=args.gh_executable, root=root)
        found = problems(pr)
        print(describe(pr, found))
        if found or args.command == "check":
            return 1 if found else 0
        # Tied to the commit that was checked: GitHub refuses if it has moved on.
        gh(
            [
                "pr",
                "merge",
                str(args.number),
                "--merge",
                "--delete-branch",
                "--match-head-commit",
                str(pr["headRefOid"]),
            ],
            executable=args.gh_executable,
            root=root,
        )
    except GitHubError as error:
        print(f"FAILED  {error}")
        return 1
    print(f"MERGED  pull request {args.number} at {str(pr['headRefOid'])[:10]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
