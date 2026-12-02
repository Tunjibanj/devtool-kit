#!/usr/bin/env python3
"""Name the reviewer agents a change needs, from the files it touches.

Usage:
    python3.12 devtool_kit/route_reviewers.py --changed-since main
    python3.12 devtool_kit/route_reviewers.py --changed-since main --spec docs/specs/SPEC-001-x.md
    python3.12 devtool_kit/route_reviewers.py --files api/app/orders.py api/tests/test_orders.py

It prints one reviewer per line, in a fixed order. With --spec it also checks
the spec's size: a change that touches a risky area must have a Full spec,
whatever areas the spec lists. Exit code 1 when that check fails.

The rules are in routing.toml. The decision is made by this script, not by
the agent doing the work.

Python 3.12, standard library only.
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import check_spec
import run_gates

REPO_ROOT = check_spec.REPO_ROOT
DEFAULT_CONFIG = Path(__file__).resolve().parent / "routing.toml"

# The order reviewers are listed and run in.
REVIEWERS = ("task-reviewer", "security-reviewer", "payments-reviewer", "test-reviewer")


class RoutingError(Exception):
    """The routing settings are missing something or name something unknown."""


@dataclass(frozen=True)
class Rule:
    reviewer: str
    paths: tuple[str, ...]
    area: str | None = None


@dataclass
class Routing:
    always: tuple[str, ...]
    rules: tuple[Rule, ...]
    ignore: tuple[str, ...]
    # The development tooling's own folders. A rule with an area does not apply
    # there, and a file there is never ignored. Everywhere else is product.
    tooling: tuple[str, ...] = ()


@dataclass
class Decision:
    reviewers: list[str]
    areas: dict[str, list[str]]  # risky area -> files that touch it


def load_routing(path: Path) -> Routing:
    if not path.is_file():
        raise RoutingError(f"settings file not found: {path}")
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as error:
        raise RoutingError(f"settings file cannot be read: {error}") from error

    always = tuple(data.get("always", []))
    if "task-reviewer" not in always:
        raise RoutingError("'always' must include task-reviewer: every change is reviewed")

    rules: list[Rule] = []
    for raw in data.get("rule", []):
        reviewer, paths, area = raw.get("reviewer"), raw.get("paths"), raw.get("area")
        if reviewer not in REVIEWERS:
            raise RoutingError(f"unknown reviewer {reviewer!r}; known: {', '.join(REVIEWERS)}")
        if not isinstance(paths, list) or not paths or not all(isinstance(p, str) for p in paths):
            raise RoutingError(f"rule for {reviewer}: 'paths' must be a list of patterns")
        if area is not None and area not in check_spec.AREAS:
            raise RoutingError(f"unknown area {area!r}; known: {', '.join(check_spec.AREAS)}")
        rules.append(Rule(reviewer=reviewer, paths=tuple(paths), area=area))

    unknown = [name for name in always if name not in REVIEWERS]
    if unknown:
        raise RoutingError(f"unknown reviewer(s) in 'always': {', '.join(unknown)}")
    uncovered = [area for area in check_spec.AREAS if area not in {rule.area for rule in rules}]
    if uncovered:
        raise RoutingError(f"every risky area needs a rule; missing: {', '.join(uncovered)}")
    for raw in data.get("rule", []):
        extra = set(raw) - {"reviewer", "paths", "area"}
        if extra:
            raise RoutingError(
                f"rule for {raw.get('reviewer')}: unexpected setting(s) {', '.join(sorted(extra))}"
            )
    tooling = data.get("tooling", [])
    if not isinstance(tooling, list) or not all(isinstance(p, str) and p for p in tooling):
        raise RoutingError("'tooling' must be a list of patterns")
    return Routing(
        always=always,
        rules=tuple(rules),
        ignore=tuple(data.get("ignore", [])),
        tooling=tuple(tooling),
    )


def _matches(file: str, patterns: tuple[str, ...]) -> bool:
    lowered = file.lower()
    return any(fnmatch.fnmatchcase(lowered, pattern.lower()) for pattern in patterns)


def decide(routing: Routing, files: list[str]) -> Decision:
    needed = set(routing.always)
    areas: dict[str, list[str]] = {}
    for file in files:
        # A risky area is named by words in a file's path. In the tooling's own folders
        # those words mean something else: pr_report.py holds no personal data. Any
        # other folder counts as product, known or not.
        in_tooling = _matches(file, routing.tooling)
        # The tooling's own files are never ignored: an agent's instructions are a
        # document, and they decide what the reviewers check.
        if _matches(file, routing.ignore) and not in_tooling:
            continue
        for rule in routing.rules:
            if rule.area and in_tooling:
                continue
            if _matches(file, rule.paths):
                needed.add(rule.reviewer)
                if rule.area:
                    areas.setdefault(rule.area, []).append(file)
    return Decision(
        reviewers=[name for name in REVIEWERS if name in needed],
        areas={area: files for area, files in sorted(areas.items())},
    )


def check_size(decision: Decision, spec_path: Path) -> list[str]:
    """Problems with the spec's size, given what the change really touches."""
    try:
        spec = check_spec.read_spec(spec_path)
    except (check_spec.SpecFormatError, OSError, UnicodeDecodeError) as error:
        return [f"the spec cannot be read: {error}"]
    size = spec.header.get("size")
    if not decision.areas or size == "full":
        return []
    problems = [f"the change touches risky area(s), so the spec must be full, not {size}:"]
    for area, files in decision.areas.items():
        shown = ", ".join(files[:3]) + (f" and {len(files) - 3} more" if len(files) > 3 else "")
        problems.append(f"  {area}: {shown}")
    return problems


def main(argv: list[str] | None = None, *, root: Path = REPO_ROOT) -> int:
    parser = argparse.ArgumentParser(description="Name the reviewers a change needs.")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--changed-since", metavar="REF", help="files changed since this commit or branch")
    source.add_argument("--files", nargs="*", help="the changed files, given directly")
    parser.add_argument("--spec", type=Path, help="also check that this spec's size fits the change")
    parser.add_argument("--json", action="store_true", help="print the decision as JSON")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    args = parser.parse_args(argv)

    try:
        routing = load_routing(args.config)
        if args.files is not None:
            files = list(args.files)
        else:
            files = run_gates.changed_files(root, args.changed_since)
    except (RoutingError, run_gates.ConfigError) as error:
        print(f"ROUTING FAILED: {error}")
        return 1

    decision = decide(routing, files)
    problems = check_size(decision, args.spec) if args.spec else []

    if args.json:
        print(
            json.dumps(
                {"reviewers": decision.reviewers, "risky_areas": decision.areas, "problems": problems},
                indent=2,
            )
        )
    else:
        print("\n".join(decision.reviewers))
        if problems:
            print("\nSIZE CHECK FAILED: " + "\n".join(problems))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
