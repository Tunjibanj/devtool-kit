#!/usr/bin/env python3
"""Run the jobs of one loop step, one after another, and print one small sheet.

The loop scripts (.claude/workflows/) used to ask an agent to run each of
these commands on its own; 28 of 37 agents in the first run did nothing else.
The jobs of a step always run together, so one command runs them all (SPEC-005).

Usage:
    python3.12 devtool_kit/loop_step.py prepare --id ID --spec SPEC
    python3.12 devtool_kit/loop_step.py start-review --id ID --spec SPEC --base main \\
        --diff-file FILE [--route]
    python3.12 devtool_kit/loop_step.py save-reviews --id ID --spec SPEC \\
        --reviewer NAME=REPORT_FILE [--reviewer NAME=REPORT_FILE ...]
    python3.12 devtool_kit/loop_step.py finish --id ID --spec SPEC --base main

The loop gives the id. The script prints exactly one line, `LOOP_STEP_RESULT=`
and a JSON object: the id, the step, `details` (the folder that holds what each
job printed, one file named after the job) and `jobs`, with the exit code and
one short answer (`value`, at most 200 characters on one line) of each job.
Nothing a job prints reaches this output, so it cannot be taken for a result.

The jobs run in the order listed, and every one runs whatever the others
returned. Exit code 0 when the sheet was printed, 1 when the id is not usable.

Python 3.12, standard library only.
"""

from __future__ import annotations

import argparse
import json
import re
import shlex
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

KIT = Path(__file__).resolve().parent
REPO_ROOT = KIT.parent

RESULT_PREFIX = "LOOP_STEP_RESULT="
STEPS = ("prepare", "start-review", "save-reviews", "finish")
MAX_VALUE = 200
ID_PATTERN = re.compile(r"[A-Za-z0-9._-]+")
REVIEWER_PATTERN = re.compile(r"[a-z][a-z-]*-reviewer")
STEPS_FOLDER = ".devtool_kit/steps"


@dataclass(frozen=True)
class Job:
    """One command, and how to cut its one short answer from what it printed."""

    name: str
    command: str
    value: Callable[[str], str] | None = None


# ---------------------------------------------------------------- the short answers


def no_value(_text: str) -> str:
    return ""


def last_line(text: str) -> str:
    lines = [line.strip() for line in text.split("\n") if line.strip()]
    return lines[-1] if lines else ""


def branch_value(text: str) -> str:
    return last_line(text)


def tooling_value(text: str) -> str:
    """The setting in guards.toml; anything but a plain `tooling_changes = "..."` line is empty."""
    found = re.fullmatch(r'tooling_changes\s*=\s*"([^"]*)"', last_line(text))
    return found.group(1) if found else ""


def size_value(text: str) -> str:
    found = re.search(r"size:\s*([a-z]+)", text)
    return found.group(1) if found else ""


def routing_value(text: str) -> str:
    """The reviewers the routing named, separated by commas."""
    names = [line.strip() for line in text.split("\n") if REVIEWER_PATTERN.fullmatch(line.strip())]
    return ",".join(names)


# ---------------------------------------------------------------- the jobs of each step


def tool(script: str) -> str:
    return f"{shlex.quote(sys.executable)} {shlex.quote(str(KIT / script))}"


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run the jobs of one loop step.")
    parser.add_argument("step", choices=STEPS)
    parser.add_argument("--id", required=True, dest="request_id", help="the id the loop gave this request")
    parser.add_argument("--spec", required=True)
    parser.add_argument("--base", default="main")
    parser.add_argument("--route", action="store_true", help="start-review: also ask the routing")
    parser.add_argument("--diff-file", help="start-review: where to write the diff of the whole change")
    parser.add_argument("--reviewer", action="append", default=[], help="save-reviews: NAME=REPORT_FILE")
    args = parser.parse_args(argv)
    if args.step == "start-review" and not args.diff_file:
        parser.error("start-review needs --diff-file")
    for item in args.reviewer:
        name, _, file = item.partition("=")
        if not REVIEWER_PATTERN.fullmatch(name) or not file:
            parser.error(f"--reviewer wants NAME=REPORT_FILE, not {item!r}")
    return args


def jobs_for(args: argparse.Namespace) -> list[Job]:
    spec = shlex.quote(args.spec)
    base = shlex.quote(args.base)
    if args.step == "prepare":
        return [
            Job("spec", f"{tool('check_spec.py')} {spec} && grep -q '^status: approved' {spec}", no_value),
            Job("branch", "git rev-parse --abbrev-ref HEAD", branch_value),
            Job(
                "tooling",
                f"grep -m1 '^tooling_changes' {shlex.quote(str(KIT / 'guards.toml'))}",
                tooling_value,
            ),
            Job("size", f"grep -m1 '^size:' {spec}", size_value),
        ]
    if args.step == "start-review":
        jobs = [Job("clear", f"{tool('pr_report.py')} clear-reviews", no_value)]
        if args.route:
            routing = f"{tool('route_reviewers.py')} --changed-since {base} --spec {spec}"
            jobs.append(Job("routing", routing, routing_value))
        diff = f"git diff {base}...HEAD > {shlex.quote(args.diff_file)}"
        jobs.append(Job("diff", diff, no_value))
        return jobs
    if args.step == "save-reviews":
        jobs = []
        for item in args.reviewer:
            name, _, file = item.partition("=")
            save = f"{tool('pr_report.py')} save-review --reviewer {name} --report-file {shlex.quote(file)}"
            jobs.append(Job(name, save, no_value))
        return jobs
    return [
        Job("independent", f"{tool('independent_review.py')} change --base {base} --spec {spec}", no_value),
        Job("report", f"{tool('pr_report.py')} build --spec {spec} --base {base}", no_value),
    ]


# ---------------------------------------------------------------- running them


def run_job(root: Path, folder: Path, job: Job) -> dict[str, object]:
    """Run one job. All it prints goes to its own file; only its exit code and answer come back."""
    file = folder / f"{job.name}.txt"
    with file.open("wb") as sink:
        done = subprocess.run(
            ["/bin/sh", "-c", job.command],
            cwd=root,
            stdin=subprocess.DEVNULL,
            stdout=sink,
            stderr=subprocess.STDOUT,
            check=False,
        )
    code = done.returncode
    value = ""
    if code == 0 and job.value is not None:
        value = job.value(file.read_text(encoding="utf-8", errors="replace"))
        if len(value) > MAX_VALUE or "\n" in value:
            # An answer is never cut short and passed on as if it were whole.
            code, value = 1, ""
    return {"exit_code": code, "value": value}


def run_step(root: Path, request_id: str, step: str, jobs: list[Job]) -> dict[str, object]:
    details = f"{STEPS_FOLDER}/{request_id}"
    folder = root / details
    folder.mkdir(parents=True, exist_ok=True)
    reported = {job.name: run_job(root, folder, job) for job in jobs}
    return {"id": request_id, "step": step, "details": details, "jobs": reported}


def main(argv: list[str] | None = None, root: Path = REPO_ROOT) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    request_id: str = args.request_id
    if not ID_PATTERN.fullmatch(request_id) or not request_id.strip("."):
        print(f"loop_step: the id {request_id!r} cannot name a folder", file=sys.stderr)
        return 1
    sheet = run_step(root, request_id, args.step, jobs_for(args))
    print(RESULT_PREFIX + json.dumps(sheet, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
