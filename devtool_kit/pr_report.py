#!/usr/bin/env python3
"""Build the pull request report, and the blocked report, in a fixed layout.

The pull request report is assembled from what the scripts saved, never from
an agent's own account of its work:
    - the last full gate run (.devtool_kit/gates-last.json)
    - the acceptance criteria and the tests that prove them
    - the reviewers' reports on the whole change (.devtool_kit/reviews/)
    - the independent review
    - changes only the CTO should allow: tooling changed, checks silenced,
      tests removed or skipped, specs touched

Usage:
    python3.12 devtool_kit/pr_report.py save-review --reviewer task-reviewer --report-file FILE
    python3.12 devtool_kit/pr_report.py build --spec docs/specs/SPEC-001-x.md --base main
    python3.12 devtool_kit/pr_report.py blocked --spec docs/specs/SPEC-001-x.md --task "..." --history FILE

"build" exits 0 when the change is ready for the CTO's review, 1 when it is
not; either way the report is printed and saved to .devtool_kit/pr-report.md.

Python 3.12, standard library only.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

import check_criteria
import check_spec
import guards
import route_reviewers
import run_gates

REPO_ROOT = check_spec.REPO_ROOT
WORK = Path(".devtool_kit")
INDEPENDENT_FILE = "independent-change-review.md"
VERDICT = re.compile(r"^\s*Verdict:\s*(.+?)\s*$", re.MULTILINE)
PASSING_VERDICTS = ("PASS", "NO MUST-FIX FINDINGS")
NOT_NEEDED = "not needed for this change"
# The tooling, the pipeline and the agents' instructions: what decides how a change is checked.
TOOLING_FOLDERS = ("devtool_kit", ".github", ".claude", ".devtool_kit")
ROUTING_CONFIG = route_reviewers.DEFAULT_CONFIG


def git(root: Path, *arguments: str) -> str:
    result = subprocess.run(["git", *arguments], cwd=root, capture_output=True, text=True, check=False)
    return result.stdout if result.returncode == 0 else ""


# --------------------------------------------------------------------------
# Pieces of the report
# --------------------------------------------------------------------------


def gates_section(root: Path) -> tuple[list[str], list[str]]:
    """Table lines, and reasons the gates do not count as passed."""
    path = root / run_gates.RESULT_FILE
    if not path.is_file():
        return ["No gate results found."], ["the full gates have not been run"]
    record = json.loads(path.read_text(encoding="utf-8"))
    problems: list[str] = []
    if record.get("set") != "full":
        problems.append("the last gate run was the fast set, not the full set")
    head = git(root, "rev-parse", "HEAD").strip()
    if record.get("commit") != head:
        problems.append("the gate results are for an earlier commit, not the one in this pull request")
    if git(root, "status", "--porcelain").strip():
        problems.append("there are uncommitted changes, so the gate results may not match the commit")
    if record.get("result") != run_gates.PASS:
        problems.append(f"the gate result is {record.get('result')}")

    lines = ["| # | Gate | Part | Result |", "|---|---|---|---|"]
    for check in record.get("checks", []):
        detail = f" ({check['detail']})" if check.get("detail") else ""
        if check.get("status") == run_gates.REUSED and not detail:
            # Always say where a reused result came from, even if the record's wording is missing.
            origin = str(check.get("reused_from") or "unknown")[:10]
            marked = ", saved with uncommitted changes" if check.get("reused_uncommitted") else ""
            detail = f" (evidence from commit {origin}{marked})"
        lines.append(f"| {check['number']} | {check['name']} | {check['part']} | {check['status']}{detail} |")
    for part in record.get("parts_without_code", []):
        lines.append(f"| | (no code yet) | {part} | nothing to check |")
    return lines, problems


def criteria_section(root: Path, spec_path: Path) -> tuple[list[str], list[str]]:
    spec = check_spec.read_spec(spec_path)
    spec_id = str(spec.header.get("id"))
    report = check_criteria.check(root, spec_path.parent, root / check_criteria.DEFAULT_RESULTS_DIR)
    texts = {
        match.group(1): match.group(3)
        for line in spec.sections.get(5, ("", ""))[1].split("\n")
        if (match := check_spec.CRITERION.match(line.strip()))
    }
    proven = {
        line.split(":")[0].split()[1]: line.split(": ", 1)[1]
        for line in report.proven
        if line.startswith(spec_id)
    }
    lines = ["| Criterion | Says | Proven by | Result |", "|---|---|---|---|"]
    for name, text in texts.items():
        if name in proven:
            lines.append(f"| {name} | {text} | `{proven[name]}` | passed |")
        else:
            lines.append(f"| {name} | {text} | | **not proven** |")
    problems = list(report.problems)
    if spec.header.get("status") != "approved":
        problems.append("the spec is not approved")
    return lines, problems


def read_verdict(path: Path) -> str | None:
    if not path.is_file():
        return None
    match = VERDICT.search(path.read_text(encoding="utf-8"))
    return match.group(1) if match else None


def required_reviewers(root: Path, size: object, base: str) -> tuple[set[str], list[str]]:
    """The reviewers that must have reviewed the whole change, and risky-area problems.

    Worked out here from the files changed, never taken from the loop. All
    four are required unless the spec is Mini and the routing can be read;
    then the task reviewer and those the routing rules select.
    """
    everyone = set(route_reviewers.REVIEWERS)
    try:
        routing = route_reviewers.load_routing(ROUTING_CONFIG)
        decision = route_reviewers.decide(routing, run_gates.changed_files(root, base))
    except (route_reviewers.RoutingError, run_gates.ConfigError, OSError) as error:
        # The risky-area check cannot be made either, so it must not pass unseen.
        unchecked = [] if size == "full" else [f"risky areas could not be checked: {error}"]
        return everyone, unchecked
    problems: list[str] = []
    if size != "full" and decision.areas:
        problems.append(
            f"the change touches risky area(s), so the spec must be full, not {size}: "
            + ", ".join(decision.areas)
        )
    if size == "mini":
        return {"task-reviewer", *decision.reviewers}, problems
    return everyone, problems


def reviews_section(root: Path, size: object, base: str) -> tuple[list[str], list[str], list[str]]:
    """Table lines, problems that block, and things not verified."""
    folder = root / WORK / "reviews"
    lines = ["| Reviewer | Verdict |", "|---|---|"]
    unverified: list[str] = []
    required, problems = required_reviewers(root, size, base)
    for reviewer in route_reviewers.REVIEWERS:
        report = folder / f"{reviewer}.md"
        verdict = read_verdict(report)
        # Only a reviewer that left no report at all is "not needed". A report that
        # is there but holds no verdict is not a pass, whoever wrote it.
        if reviewer not in required and not report.exists():
            lines.append(f"| {reviewer} | {NOT_NEEDED} |")
            continue
        lines.append(f"| {reviewer} | {verdict or '**no report**'} |")
        if verdict is None and reviewer not in required:
            problems.append(f"{reviewer}: its report holds no verdict that can be read")
        elif verdict is None:
            problems.append(f"{reviewer} has not reviewed the whole change")
        elif verdict not in PASSING_VERDICTS:
            problems.append(f"{reviewer}: {verdict}")

    independent = folder / INDEPENDENT_FILE
    text = independent.read_text(encoding="utf-8") if independent.is_file() else ""
    verdict = read_verdict(independent)
    if not text or text.startswith("INDEPENDENT REVIEW NOT DONE") or verdict is None:
        reason = text.split("Reason:", 1)[1].strip() if "Reason:" in text else "it was not run"
        lines.append("| independent (second model) | **not done** |")
        unverified.append(f"independent review not done: {reason}")
    else:
        lines.append(f"| independent (second model) | {verdict} |")
        if verdict not in PASSING_VERDICTS:
            unverified.append(
                "the independent review reported must-fix findings; they block only once a "
                "reviewer agent or the CTO confirms them (see its report)"
            )
    return lines, problems, unverified


def attention_section(root: Path, base: str) -> list[str]:
    """Changes only the CTO should allow, read from the diff itself."""
    names = [line for line in git(root, "diff", "--name-only", f"{base}...HEAD").splitlines() if line]
    # Documents are left out: a review report or a spec may quote the very
    # words this looks for, and a document cannot silence a check.
    diff = git(root, "diff", "--unified=0", f"{base}...HEAD", "--", ".", ":(exclude)docs", ":(exclude)*.md")
    added = "\n".join(
        line[1:] for line in diff.splitlines() if line.startswith("+") and not line.startswith("+++")
    )
    removed = "\n".join(
        line[1:] for line in diff.splitlines() if line.startswith("-") and not line.startswith("---")
    )

    lines: list[str] = []
    tooling = [name for name in names if guards._under(name, guards.TOOLING)]
    if tooling:
        lines.append("Development tooling changed: " + ", ".join(f"`{name}`" for name in tooling))
    # Every commit that altered the tooling or the pipeline, also one whose alteration a
    # later commit undid: such a change is in no final diff, and still ran with this change.
    # --full-history: without it git may leave out a commit whose change was later undone.
    log = subprocess.run(
        ["git", "log", "--full-history", "--format=%h %s", f"{base}..HEAD", "--", *TOOLING_FOLDERS],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    touched = log.stdout.splitlines()
    if log.returncode != 0:
        lines.append("Commits that altered the tooling or the pipeline: could not be listed (git failed)")
    elif touched:
        lines.append(
            "Commits that altered the tooling or the pipeline: " + "; ".join(f"`{c}`" for c in touched)
        )
    specs = [name for name in names if name.startswith("docs/specs/")]
    if specs:
        lines.append("Specs or review records changed: " + ", ".join(f"`{name}`" for name in specs))
    silenced = guards.added_silencers(removed, added)
    if silenced:
        lines.append("Checks silenced or tests skipped: this change adds " + " and ".join(silenced))
    for name in names:
        if Path(name).name in guards.QUALITY_SETTINGS:
            before = git(root, "show", f"{base}:{name}")
            now = (root / name).read_text(encoding="utf-8") if (root / name).is_file() else ""
            short = Path(name).name
            for item in sorted(
                guards.config_weakenings(now, short) - guards.config_weakenings(before, short)
            ):
                lines.append(f"Quality check weakened in `{name}`: {item}")
    gone = set(_tests(removed)) - set(_tests(added))
    if gone:
        lines.append("Tests removed: " + ", ".join(f"`{name}`" for name in sorted(gone)))
    return lines


def _shown(path: Path, root: Path) -> str:
    """The path from the repository root, for display."""
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return str(path)


def _tests(text: str) -> list[str]:
    return [name for line in text.split("\n") if (name := check_criteria._test_name(line))]


# --------------------------------------------------------------------------
# The reports
# --------------------------------------------------------------------------


def build(root: Path, spec_path: Path, base: str) -> tuple[bool, str]:
    spec = check_spec.read_spec(spec_path)
    gate_lines, gate_problems = gates_section(root)
    criteria_lines, criteria_problems = criteria_section(root, spec_path)
    review_lines, review_problems, unverified = reviews_section(root, spec.header.get("size"), base)
    attention = attention_section(root, base)
    problems = gate_problems + criteria_problems + review_problems
    ready = not problems

    out = [
        f"# {spec.header.get('id')}: {spec.header.get('title')}",
        "",
        f"**Status: {'READY FOR THE CTO' if ready else 'NOT READY'}**",
        "",
        f"Spec: `{_shown(spec_path, root)}` ({spec.header.get('size')}, {spec.header.get('status')})",
        "",
        "## Gates",
        *gate_lines,
        "",
        "## Acceptance criteria",
        *criteria_lines,
        "",
        "## Reviews of the whole change",
        *review_lines,
        "",
        "## For the CTO's attention",
        *([f"- {line}" for line in attention] or ["- None"]),
        "",
        "## Not verified",
        *([f"- {line}" for line in unverified] or ["- None"]),
    ]
    if problems:
        out += ["", "## Why it is not ready", *[f"- {line}" for line in problems]]
    return ready, "\n".join(out) + "\n"


def blocked(spec_path: Path, task: str, history: list[dict[str, Any]], root: Path) -> str:
    spec = check_spec.read_spec(spec_path)
    out = [
        f"# BLOCKED: {spec.header.get('id')}, {task}",
        "",
        f"The task did not pass after {len(history)} round(s). Nothing was pushed; the work is on "
        f"branch `{git(root, 'rev-parse', '--abbrev-ref', 'HEAD').strip()}`.",
        "",
        "## What failed last",
        f"{history[-1].get('failed', 'not recorded')}" if history else "not recorded",
        "",
        "## What was tried",
        "| Round | Agent | What failed | What was changed |",
        "|---|---|---|---|",
    ]
    for entry in history:
        out.append(
            f"| {entry.get('round', '')} | {entry.get('agent', '')} | {entry.get('failed', '')} "
            f"| {entry.get('change', '')} |"
        )
    out += [
        "",
        "## Options",
        "- Change the spec (it must then be reviewed and approved again).",
        "- Give direction on the approach and run the task again.",
        "- Take the task out of this feature.",
        "",
        "Gates, checks and specs were not weakened to get past this stop.",
    ]
    return "\n".join(out) + "\n"


def main(argv: list[str] | None = None, *, root: Path = REPO_ROOT) -> int:
    parser = argparse.ArgumentParser(description="Build the pull request report or the blocked report.")
    commands = parser.add_subparsers(dest="command", required=True)
    save = commands.add_parser("save-review", help="save a reviewer's report on the whole change")
    save.add_argument("--reviewer", required=True, choices=route_reviewers.REVIEWERS)
    save.add_argument("--report-file", type=Path, required=True)
    commands.add_parser("clear-reviews", help="remove the four reviewers' reports before a final review")
    build_parser = commands.add_parser("build", help="build the pull request report")
    build_parser.add_argument("--spec", type=Path, required=True)
    build_parser.add_argument("--base", default="main")
    blocked_parser = commands.add_parser("blocked", help="build the blocked report")
    blocked_parser.add_argument("--spec", type=Path, required=True)
    blocked_parser.add_argument("--task", required=True)
    blocked_parser.add_argument("--history", type=Path, required=True)
    args = parser.parse_args(argv)

    if args.command == "save-review":
        text = args.report_file.read_text(encoding="utf-8")
        if not VERDICT.search(text):
            print("FAILED  the report has no 'Verdict:' line, so it was not saved")
            return 1
        target = root / WORK / "reviews" / f"{args.reviewer}.md"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        print(f"SAVED  {args.reviewer}: {VERDICT.search(text).group(1)}")  # type: ignore[union-attr]
        return 0

    if args.command == "clear-reviews":
        # Only the four reviewers' reports. The independent review's report is
        # rewritten by its own script on every run, so it is left alone.
        for reviewer in route_reviewers.REVIEWERS:
            target = root / WORK / "reviews" / f"{reviewer}.md"
            try:
                target.unlink(missing_ok=True)
            except OSError as error:
                print(f"FAILED  {reviewer}'s report could not be removed: {error}")
                return 1
        print("CLEARED  the reviewers' reports")
        return 0

    spec_path = args.spec.resolve()
    if not spec_path.is_file():
        print(f"FAILED  {args.spec} does not exist")
        return 1
    if args.command == "build":
        ready, text = build(root, spec_path, args.base)
        (root / WORK).mkdir(parents=True, exist_ok=True)
        (root / WORK / "pr-report.md").write_text(text, encoding="utf-8")
        print(text)
        return 0 if ready else 1

    history = json.loads(args.history.read_text(encoding="utf-8"))
    text = blocked(spec_path, args.task, history, root)
    folder = root / WORK / "blocked"
    folder.mkdir(parents=True, exist_ok=True)
    name = re.sub(r"[^a-z0-9]+", "-", args.task.lower()).strip("-")[:50] or "task"
    (folder / f"{name}.md").write_text(text, encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
