#!/usr/bin/env python3
"""Check the settings on GitHub that no file in the repository can switch on.

Two settings decide whether GitHub tells us about a known hole in a library
we use, and proposes the fix:

    - alerts for vulnerable libraries
    - security updates (a pull request with the fix, opened at once)

Neither is set by .github/dependabot.yml; each is a setting of the repository
on GitHub. If one is switched off, nothing else fails: the fixes simply stop
arriving. This check is the thing that fails.

Usage:
    python3.12 devtool_kit/check_github_settings.py

Exit code 0 when both are on, 1 when one is off or GitHub could not be asked.
It is run by hand and at the trial runs, not in the pipeline: reading these
settings needs more access than the pipeline is given.

Python 3.12, standard library only. Needs the GitHub command-line tool, gh.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import merge_pr

REPO_ROOT = merge_pr.REPO_ROOT
ALERTS = "repos/{owner}/{repo}/vulnerability-alerts"
SECURITY_UPDATES = "repos/{owner}/{repo}/automated-security-fixes"


def check(*, executable: str = "gh", root: Path = REPO_ROOT) -> list[tuple[str, bool, str]]:
    """Each setting, whether it is on, and a word of detail."""
    results: list[tuple[str, bool, str]] = []

    # GitHub answers this one with success when on and "not found" when off.
    try:
        merge_pr.gh(["api", ALERTS], executable=executable, root=root)
        results.append(("Alerts for vulnerable libraries", True, ""))
    except merge_pr.GitHubError as error:
        off = "404" in str(error) or "Not Found" in str(error)
        results.append(("Alerts for vulnerable libraries", False, "switched off" if off else str(error)))

    try:
        answer = json.loads(merge_pr.gh(["api", SECURITY_UPDATES], executable=executable, root=root))
        on = isinstance(answer, dict) and answer.get("enabled") is True and answer.get("paused") is not True
        detail = (
            "" if on else ("paused" if isinstance(answer, dict) and answer.get("paused") else "switched off")
        )
        results.append(("Security updates", on, detail))
    except (merge_pr.GitHubError, json.JSONDecodeError) as error:
        results.append(("Security updates", False, str(error) or "GitHub's answer could not be read"))
    return results


def main(argv: list[str] | None = None, *, root: Path = REPO_ROOT) -> int:
    parser = argparse.ArgumentParser(description="Check the repository's security settings on GitHub.")
    parser.add_argument("--gh-executable", default="gh", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)

    results = check(executable=args.gh_executable, root=root)
    for name, on, detail in results:
        print(f"{'PASS' if on else 'FAIL'}  {name}" + (f": {detail}" if detail else ""))
    return 0 if all(on for _, on, _ in results) else 1


if __name__ == "__main__":
    sys.exit(main())
