#!/usr/bin/env python3
"""Keep the written instructions short, and every written rule traceable.

Instructions that grow without limit stop being followed. So:
    - CLAUDE.md, the general instructions, is at most 250 lines
    - each area rule file in .claude/rules/ is at most 40 lines
    - every rule in an area rule file, and every rule under the heading
      "Rules from lessons" in CLAUDE.md, names the lesson it came from,
      for example "(L-007)"

Tests and checks are exempt: a lesson that has become a check costs no lines.

Usage:
    python3.12 devtool_kit/check_line_limits.py

Exit code 0 when within the limits, 1 otherwise.

Python 3.12, standard library only.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
GENERAL_LIMIT = 250
AREA_LIMIT = 40
SOURCE = re.compile(r"\(L-\d{3}\)")
RULES_HEADING = "rules from lessons"


def _rules_without_source(lines: list[str]) -> list[int]:
    return [
        number
        for number, line in enumerate(lines, start=1)
        if line.lstrip().startswith(("- ", "* ")) and not SOURCE.search(line)
    ]


def check(root: Path = REPO_ROOT) -> list[str]:
    problems: list[str] = []
    general = root / "CLAUDE.md"
    if general.is_file():
        lines = general.read_text(encoding="utf-8").split("\n")
        count = len(lines) - (1 if lines and lines[-1] == "" else 0)
        if count > GENERAL_LIMIT:
            problems.append(f"CLAUDE.md has {count} lines; the limit is {GENERAL_LIMIT}")
        inside = False
        section: list[tuple[int, str]] = []
        for number, line in enumerate(lines, start=1):
            if line.startswith("#"):
                inside = line.lstrip("# ").strip().lower() == RULES_HEADING
                continue
            if inside:
                section.append((number, line))
        for number, line in section:
            if line.lstrip().startswith(("- ", "* ")) and not SOURCE.search(line):
                problems.append(f"CLAUDE.md line {number}: a rule from a lesson must name it, e.g. (L-007)")

    rules = root / ".claude" / "rules"
    for path in sorted(rules.glob("*.md")) if rules.is_dir() else []:
        lines = path.read_text(encoding="utf-8").split("\n")
        count = len(lines) - (1 if lines and lines[-1] == "" else 0)
        name = f".claude/rules/{path.name}"
        if count > AREA_LIMIT:
            problems.append(f"{name} has {count} lines; the limit is {AREA_LIMIT}")
        body = lines
        if lines and lines[0].strip() == "---":  # skip the header block
            end = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), 0)
            body = [""] * (end + 1) + lines[end + 1 :]
        for number in _rules_without_source(body):
            problems.append(
                f"{name} line {number}: every rule must name the lesson it came from, e.g. (L-007)"
            )
    return problems


def main() -> int:
    problems = check()
    for problem in problems:
        print(f"FAIL  {problem}")
    if not problems:
        print("PASS  instruction files are within their limits")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
