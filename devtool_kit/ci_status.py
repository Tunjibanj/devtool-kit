#!/usr/bin/env python3
"""Watch the pipeline for a pull request, and say exactly what failed.

Two commands, both read-only:

    wait      asks GitHub until the pipeline has finished on the pull
              request's latest commit, then reports passed or failed
    failures  reads the log of the failed run and writes a short summary:
              which gate failed, for which part, and that gate's own output

The summary is what a fixer is given, so that it works from what the pipeline
actually printed and not from a guess. It is saved to .devtool_kit/ci/.

Usage:
    python3.12 devtool_kit/ci_status.py wait 12
    python3.12 devtool_kit/ci_status.py wait 12 --timeout 1800
    python3.12 devtool_kit/ci_status.py failures 12

Exit codes for "wait": 0 the pipeline passed; 1 it failed; 2 it had not
finished within the time allowed; 3 GitHub could not be asked.
Exit codes for "failures": 0 a summary was written; 1 there is no failed run
to read; 3 GitHub could not be asked.

Python 3.12, standard library only. Needs the GitHub command-line tool, gh.
"""

from __future__ import annotations

import argparse
import re
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

import merge_pr

REPO_ROOT = merge_pr.REPO_ROOT
REQUIRED_CHECK = merge_pr.REQUIRED_CHECK
PASSED, FAILED, RUNNING = 0, 1, 2
UNREACHABLE = 3
DEFAULT_TIMEOUT = 1800
POLL_SECONDS = 20
SECTION_LINES = 150
TAIL_LINES = 80

LOG_PREFIX = re.compile(r"^[^\t]*\t[^\t]*\t\S+Z ?")
ANSI = re.compile(r"\x1b\[[0-9;]*m")
GATE_ROW = re.compile(r"^\s*\d+\s{2}.+\s(PASS|FAIL|NOT BUILT|REUSED)\b")
GATE_SECTION = re.compile(r"^--- (\d+) (.+) \((.+)\) ---$")
RUN_ID = re.compile(r"/actions/runs/(\d+)")


def state_of(pr: dict[str, Any]) -> tuple[int, list[str]]:
    """PASSED, FAILED or RUNNING for the latest commit, and the checks that failed."""
    checks = [merge_pr._check_state(c) for c in pr.get("statusCheckRollup") or [] if isinstance(c, dict)]
    required = [state for name, state in checks if name == REQUIRED_CHECK]
    failed = [name for name, state in checks if state == "failed"]
    if not required or "running" in required:
        return RUNNING, failed
    # The required check has finished. Anything still running is not part of it.
    if all(state == "passed" for state in required) and not failed:
        return PASSED, failed
    return FAILED, failed


def wait(
    number: int,
    *,
    timeout: int,
    executable: str,
    root: Path,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> tuple[int, dict[str, Any]]:
    deadline = clock() + timeout
    while True:
        pr = merge_pr.fetch(number, executable=executable, root=root)
        state, _ = state_of(pr)
        if state != RUNNING or clock() >= deadline:
            return state, pr
        sleep(POLL_SECONDS)


def run_id(pr: dict[str, Any]) -> str | None:
    """The pipeline run behind the pull request's failed checks."""
    for check in pr.get("statusCheckRollup") or []:
        if isinstance(check, dict) and merge_pr._check_state(check)[1] == "failed":
            match = RUN_ID.search(str(check.get("detailsUrl") or check.get("targetUrl") or ""))
            if match:
                return match.group(1)
    return None


def clean(log: str) -> list[tuple[str, str]]:
    """The log as (step, text) lines, without timestamps or colour codes."""
    lines: list[tuple[str, str]] = []
    for raw in log.splitlines():
        parts = raw.split("\t")
        step = parts[1].strip() if len(parts) >= 3 else ""
        text = ANSI.sub("", LOG_PREFIX.sub("", raw)).replace("﻿", "").rstrip()
        lines.append((step, text))
    return lines


def summarise(log: str, pr: dict[str, Any]) -> str:
    lines = clean(log)
    texts = [text for _, text in lines]
    out = [
        f"# Pipeline failure: pull request {pr.get('number')}",
        "",
        f"Branch `{pr.get('headRefName')}` at commit `{str(pr.get('headRefOid', ''))[:10]}`.",
        "",
    ]

    rows = [text.strip() for text in texts if GATE_ROW.match(text)]
    result = next((text.strip() for text in texts if text.startswith("RESULT:")), "")
    failed_rows = [row for row in rows if re.search(r"\sFAIL\b", row)]
    if rows:
        out += ["## Gates that failed", ""]
        out += [f"- {row}" for row in failed_rows] or ["- none listed"]
        out += ["", result, ""] if result else [""]
        # A reused check was not run again: its files had not changed since it last passed.
        reused_rows = [row for row in rows if re.search(r"\sREUSED\b", row)]
        if reused_rows:
            out += ["## Checks reused, not run again", ""]
            out += [f"- {row}" for row in reused_rows] + [""]

    sections: list[tuple[str, list[str]]] = []
    current: list[str] | None = None
    for text in texts:
        match = GATE_SECTION.match(text.strip())
        if match:
            current = []
            sections.append((f"Gate {match.group(1)}: {match.group(2)} ({match.group(3)})", current))
        elif current is not None and not text.startswith("##[error]"):
            current.append(text)
    for title, body in sections:
        shown = body[-SECTION_LINES:]
        dropped = len(body) - len(shown)
        out += [f"## {title}", "", "```"]
        if dropped > 0:
            out.append(f"... ({dropped} earlier lines not shown)")
        out += [*shown, "```", ""]

    if not sections:
        # The run failed before the gates printed anything, for example while
        # a tool was being installed. Show the end of each failed step.
        by_step: dict[str, list[str]] = {}
        for step, text in lines:
            by_step.setdefault(step or "unknown step", []).append(text)
        for step, body in by_step.items():
            out += [f"## Step that failed: {step}", "", "```", *body[-TAIL_LINES:], "```", ""]
    return "\n".join(out).rstrip() + "\n"


def main(
    argv: list[str] | None = None, *, root: Path = REPO_ROOT, sleep: Callable[[float], None] = time.sleep
) -> int:
    parser = argparse.ArgumentParser(description="Watch the pipeline for a pull request.")
    parser.add_argument("--gh-executable", default="gh", help=argparse.SUPPRESS)
    commands = parser.add_subparsers(dest="command", required=True)
    wait_parser = commands.add_parser("wait", help="wait until the pipeline has finished")
    wait_parser.add_argument("number", type=int)
    wait_parser.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT, help="seconds to wait")
    failures_parser = commands.add_parser("failures", help="summarise what the failed run printed")
    failures_parser.add_argument("number", type=int)
    args = parser.parse_args(argv)

    try:
        if args.command == "wait":
            state, pr = wait(
                args.number, timeout=args.timeout, executable=args.gh_executable, root=root, sleep=sleep
            )
            head = str(pr.get("headRefOid", ""))[:10]
            if state == PASSED:
                print(f"PIPELINE PASSED  pull request {args.number} at {head}")
            elif state == FAILED:
                failed = ", ".join(state_of(pr)[1]) or REQUIRED_CHECK
                print(f"PIPELINE FAILED  pull request {args.number} at {head}: {failed}")
            else:
                print(
                    print(
                        f"PIPELINE NOT FINISHED  pull request {args.number} at {head} "
                        f"after {args.timeout} seconds"
                    )
                )
            return state

        pr = merge_pr.fetch(args.number, executable=args.gh_executable, root=root)
        identifier = run_id(pr)
        if state_of(pr)[0] != FAILED or identifier is None:
            print(
                f"NO FAILED RUN  pull request {args.number} has no failed pipeline run on its latest commit"
            )
            return 1
        log = merge_pr.gh(
            ["run", "view", identifier, "--log-failed"], executable=args.gh_executable, root=root
        )
    except merge_pr.GitHubError as error:
        print(f"FAILED  {error}")
        return UNREACHABLE

    summary = summarise(log, pr)
    folder = root / ".devtool_kit" / "ci"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"failure-{str(pr.get('headRefOid', 'unknown'))[:10]}.md").write_text(summary, encoding="utf-8")
    print(summary)
    return 0


if __name__ == "__main__":
    sys.exit(main())
