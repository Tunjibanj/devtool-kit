#!/usr/bin/env python3
"""Guards: decide whether the coding agent may make an edit or run a command.

Claude Code calls this before every file edit and every shell command (see
the hooks in .claude/settings.json). It answers allow, ask or deny:

    deny  the action is refused
    ask   the CTO is asked to confirm; in an unattended run that is a refusal
    allow nothing is printed and the action goes ahead

What is guarded:
    - a spec's status line and approval block: only the approval command
      writes them (deny)
    - review records and saved gate and review results: only the scripts
      write them (deny)
    - the tooling itself: check scripts, gate and routing settings, agents,
      skills, guards, pipeline files, scanner allowlists (ask, unless
      guards.toml says the tooling is still under development)
    - adding a comment that silences a check, or skipping a test (ask)
    - weakening a quality setting in pyproject.toml or ruff.toml: leaving code
      out of coverage, lowering the coverage floor, excusing code from type
      checking, or switching a lint rule off (ask)
    - pushing to main (except the first upload to an empty repository),
      force-pushing, merging a pull request, bypassing git hooks (deny)

Limits, stated plainly: a guard on shell commands reads the command text and
can be worked around by a determined author. The guards stop accidents and
ordinary agent behaviour. The boundary that cannot be worked around is on
GitHub: the pipeline, the pull request report listing every change to guarded
files, and the CTO's merge.

Usage (by the hooks; input is the hook's JSON on standard input):
    python3.12 devtool_kit/guards.py

If the guard itself fails, it denies.

Python 3.12, standard library only.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent

ALLOW, ASK, DENY = "allow", "ask", "deny"
SETTINGS = Path(__file__).resolve().parent / "guards.toml"

# Written only by scripts: review records, and saved gate and review results.
SCRIPT_ONLY = ("docs/specs/reviews/", ".devtool_kit/")
# The tooling that enforces everything else.
TOOLING = (
    "devtool_kit/",
    ".claude/",
    ".github/",
    ".semgrepignore",
    ".gitleaksignore",
    ".gitleaks.toml",
    "osv-scanner.toml",
)
SPEC_FILE = re.compile(r"^docs/specs/SPEC-\d{3}-[^/]+\.md$")

SILENCERS = (
    (re.compile(r"nosemgrep"), "a Semgrep suppression"),
    (re.compile(r"gitleaks:allow"), "a gitleaks suppression"),
    (re.compile(r"#\s*noqa"), "a lint suppression"),
    (re.compile(r"#\s*type:\s*ignore"), "a type-check suppression"),
    (re.compile(r"#\s*pragma:\s*no cover"), "a coverage exclusion"),
    (re.compile(r"eslint-disable"), "a lint suppression"),
    (re.compile(r"@ts-(ignore|expect-error|nocheck)"), "a type-check suppression"),
    (re.compile(r"(pytest\.mark\.(skip|skipif|xfail)|unittest\.skip|\bxfail\b)"), "a skipped test"),
    (re.compile(r"\b(it|test|describe)\.(skip|only|todo)\b|\bx(it|describe)\("), "a skipped test"),
)

# Our own scripts, which may be run freely. Approval has its own ask rule.
OWN_SCRIPT = re.compile(
    r"^\s*(?:uv run\s+)?python3(?:\.\d+)?\s+"
    r"(?:devtool_kit/[a-z_]+\.py\b|-m\s+unittest\b)"
)
WRITES = re.compile(
    r"(>{1,2}|\btee\b|\bsed\b[^|;&]*\s-i|\brm\b|\bmv\b|\bcp\b|\btruncate\b|\bdd\b|\bchmod\b"
    r"|\bpython[0-9.]*\b|\bperl\b|\bnode\b|\bruby\b|\binstall\b|\bln\b|\btouch\b"
    r"|\bgit\s+(?:checkout|restore|reset|apply|stash|rm|mv|clean)\b)"
)
SPLIT = re.compile(r"&&|\|\||;|\||\n")


def tooling_decision(settings: Path = SETTINGS) -> str:
    """What to do with a change to the tooling: ask, unless the settings say allow.

    Anything unreadable or unexpected means ask.
    """
    try:
        value = tomllib.loads(settings.read_text(encoding="utf-8")).get("tooling_changes")
    except (OSError, tomllib.TOMLDecodeError):
        return ASK
    return ALLOW if value == "allow" else ASK


def _relative(path: str, root: Path) -> str | None:
    """The path from the repository root, or None if it is outside it."""
    try:
        return Path(path).resolve().relative_to(root.resolve()).as_posix()
    except (ValueError, OSError):
        return None


def _under(relative: str, prefixes: tuple[str, ...]) -> bool:
    return any(relative == prefix or relative.startswith(prefix) for prefix in prefixes)


# --------------------------------------------------------------------------
# Edits
# --------------------------------------------------------------------------


def text_after(before: str, tool_input: dict[str, Any]) -> str:
    """The file's text if the edit were applied."""
    if "content" in tool_input:
        return str(tool_input["content"])
    edits = tool_input.get("edits") or [tool_input]
    text = before
    for edit in edits:
        old, new = str(edit.get("old_string", "")), str(edit.get("new_string", ""))
        if not old:
            continue
        text = text.replace(old, new) if edit.get("replace_all") else text.replace(old, new, 1)
    return text


def approval_part(text: str) -> list[str]:
    """The status line and approval block of a spec, as written."""
    lines = text.replace("\r\n", "\n").split("\n")
    if not lines or lines[0].strip() != "---":
        return []
    kept: list[str] = []
    in_approval = False
    for line in lines[1:]:
        if line.strip() == "---":
            break
        if in_approval and line[:1] in (" ", "\t"):
            kept.append(line.split("#")[0].rstrip())
            continue
        in_approval = line.startswith("approval:")
        if line.startswith("status:"):
            kept.append(line.split("#")[0].rstrip())
    return kept


def _is_unapproved(part: list[str]) -> bool:
    """True for a draft with an empty approval block."""
    for line in part:
        key, _, value = line.strip().partition(":")
        value = value.strip()
        if key == "status" and value != "draft":
            return False
        if key != "status" and value:
            return False
    return True


def added_silencers(before: str, after: str) -> list[str]:
    found: list[str] = []
    for pattern, name in SILENCERS:
        if len(pattern.findall(after)) > len(pattern.findall(before)) and name not in found:
            found.append(name)
    return found


QUALITY_SETTINGS = ("pyproject.toml", "ruff.toml")
COVERAGE_FLOOR = 80
# The one lint exception that needs no confirmation: asserts in test files.
ALLOWED_TEST_IGNORE = ["S101"]


def _table(data: object, *keys: str) -> dict[str, Any]:
    for key in keys:
        data = data.get(key) if isinstance(data, dict) else None
    return data if isinstance(data, dict) else {}


def config_weakenings(text: str, name: str) -> set[str]:
    """Ways a pyproject.toml or ruff.toml excuses code from a quality check."""
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        return set()
    found: set[str] = set()

    coverage = _table(data, "tool", "coverage")
    run, report = _table(coverage, "run"), _table(coverage, "report")
    if run.get("omit") or report.get("omit"):
        found.add("code left out of the coverage measurement (omit)")
    for key in ("exclude_lines", "exclude_also", "partial_branches"):
        if report.get(key):
            found.add(f"lines left out of the coverage measurement ({key})")
    floor = report.get("fail_under")
    if isinstance(floor, (int, float)) and floor < COVERAGE_FLOOR:
        found.add(f"a coverage floor below {COVERAGE_FLOOR}%")

    mypy = _table(data, "tool", "mypy")
    if mypy.get("overrides"):
        found.add("code excused from type checking (mypy overrides)")
    if mypy.get("exclude"):
        found.add("files left out of type checking (mypy exclude)")
    for key in ("ignore_errors", "ignore_missing_imports", "follow_untyped_imports"):
        if mypy.get(key):
            found.add(f"type errors ignored (mypy {key})")
    if "strict" in mypy and mypy.get("strict") is not True:
        found.add("strict type checking switched off")
    if mypy.get("disable_error_code"):
        found.add("type errors switched off by kind (mypy disable_error_code)")
    for key, value in mypy.items():
        # A single strictness flag set to false quietly undoes part of strict mode.
        if value is False and key.startswith(("disallow_", "warn_", "strict_", "check_", "no_implicit_")):
            found.add(f"part of strict type checking switched off (mypy {key} = false)")

    ruff = data if name == "ruff.toml" else _table(data, "tool", "ruff")
    lint = _table(ruff, "lint") or ruff
    for key in ("ignore", "extend-ignore"):
        for rule in lint.get(key) or []:
            found.add(f"lint rule {rule} switched off")
    for key in ("exclude", "extend-exclude"):
        if ruff.get(key) or lint.get(key):
            found.add(f"files left out of linting ({key})")
    per_file = lint.get("per-file-ignores") or lint.get("extend-per-file-ignores") or {}
    for pattern, rules in per_file.items() if isinstance(per_file, dict) else []:
        in_tests = "test" in pattern
        for rule in rules or []:
            if not (in_tests and rule in ALLOWED_TEST_IGNORE):
                found.add(f"lint rule {rule} switched off for {pattern}")
    return found


def decide_edit(tool_input: dict[str, Any], root: Path = REPO_ROOT) -> tuple[str, str]:
    path = str(tool_input.get("file_path") or tool_input.get("notebook_path") or "")
    relative = _relative(path, root) if path else None
    if relative is None:
        return ALLOW, ""

    if _under(relative, SCRIPT_ONLY):
        return DENY, f"{relative} is written only by the devtool_kit scripts, never by hand."

    target = root / relative
    try:
        before = target.read_text(encoding="utf-8") if target.is_file() else ""
    except (OSError, UnicodeDecodeError):
        before = ""
    after = text_after(before, tool_input)

    if SPEC_FILE.match(relative):
        old_part, new_part = approval_part(before), approval_part(after)
        if before and old_part != new_part:
            return DENY, (
                "A spec's status line and approval block are written only by the approval "
                "command, on the CTO's instruction."
            )
        if not before and not _is_unapproved(new_part):
            return DENY, "A new spec starts as a draft with an empty approval block."

    if _under(relative, TOOLING) and tooling_decision() == ASK:
        return ASK, (
            f"{relative} is part of the development tooling that enforces the checks. "
            "Changes to it need the CTO's confirmation."
        )

    if Path(relative).name in QUALITY_SETTINGS:
        name = Path(relative).name
        weakened = sorted(config_weakenings(after, name) - config_weakenings(before, name))
        if weakened:
            return ASK, (
                f"This edit weakens a quality check in {relative}: {'; '.join(weakened)}. "
                "The checks apply to all the code. Excusing code from one needs the CTO's confirmation; "
                "write the missing test or fix the code instead."
            )

    silencers = added_silencers(before, after)
    if silencers:
        return ASK, (
            f"This edit adds {' and '.join(silencers)} in {relative}. Silencing a check or "
            "skipping a test needs the CTO's confirmation; fix the cause instead if you can."
        )
    return ALLOW, ""


# --------------------------------------------------------------------------
# Shell commands
# --------------------------------------------------------------------------


def current_branch(root: Path) -> str:
    result = subprocess.run(
        ["git", "rev-parse", "--abbrev-ref", "HEAD"],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    return result.stdout.strip() if result.returncode == 0 else ""


def remote_has_main(root: Path) -> bool | None:
    """Whether the remote already has a main branch. None if that cannot be found out."""
    try:
        result = subprocess.run(
            ["git", "ls-remote", "--heads", "origin", "main", "master"],
            cwd=root,
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0:
        return None
    return bool(result.stdout.strip())


# One push command: "git", anything but a command separator, "push", and the rest of that command.
PUSH = re.compile(r"\bgit\b[^|;&\n]*\bpush\b(?P<after>[^|;&\n]*)")


def decide_bash(command: str, root: Path = REPO_ROOT, branch: str | None = None) -> tuple[str, str]:
    # Each push is judged by its own words: from "git ... push" to the end of that one command.
    # What follows on the same line is another command. "git push origin feature && gh pr create
    # --base main" pushes the feature branch; the word "main" belongs to the pull request. Reading
    # the whole line once refused the loop's own last step, on every change headed for main.
    for push in PUSH.finditer(command.replace("\\\n", " ")):
        after = push.group("after")
        if re.search(r"(\s--force\b|\s--force-with-lease\b|\s-f\b|\s\+\S+)", after):
            return DENY, "Force-pushing is not allowed."
        on_branch = branch if branch is not None else current_branch(root)
        names_main = re.search(r"\b(main|master)\b", after)
        if (names_main or on_branch in ("main", "master")) and remote_has_main(root) is not False:
            # The one exception is the first upload to an empty repository: the
            # remote has no main yet, so no reviewed history is being bypassed.
            # If the remote cannot be reached, the push is refused.
            return (
                DENY,
                "Pushing to main is not allowed. Work reaches main through a pull request the CTO merges.",
            )
    if re.search(r"\bgh\s+pr\s+merge\b|\bgh\s+api\b[^|;&]*/merge\b", command):
        return DENY, "Merging a pull request is the CTO's decision alone."
    if re.search(r"\bmerge_pr\.py\b[^|;&]*\bmerge\b", command):
        return ASK, (
            "Merging a pull request is the CTO's decision alone. This runs the merge check and, "
            "if every condition holds, merges."
        )
    if re.search(r"--no-verify\b|\bcore\.hooksPath\b", command):
        return DENY, "Bypassing or redirecting git hooks is not allowed."
    if re.search(r"\bgh\s+pr\s+review\b[^|;&]*--approve\b", command):
        return DENY, "Approving a pull request is the CTO's decision alone."

    verdict, reason = ALLOW, ""
    # Redirections that write nowhere (2>&1, >/dev/null) are not writes.
    harmless = re.sub(r"\d*>&\d+|\d*>\s*/dev/null", " ", command)
    for segment in SPLIT.split(harmless):
        if not segment.strip() or not WRITES.search(segment):
            continue
        own = bool(OWN_SCRIPT.match(segment)) and ">" not in segment
        if own:
            continue
        if any(prefix in segment for prefix in SCRIPT_ONLY):
            return DENY, ("Review records and saved results are written only by the devtool_kit scripts.")
        if "docs/specs/SPEC-" in segment:
            verdict, reason = (
                ASK,
                "This command may change a spec from the shell, where the edit guards cannot "
                "see what changes. It needs the CTO's confirmation.",
            )
        elif any(prefix in segment for prefix in TOOLING) and tooling_decision() == ASK:
            verdict, reason = (
                ASK,
                "This command may change the development tooling from the shell, where the edit "
                "guards cannot see what changes. It needs the CTO's confirmation.",
            )
    return verdict, reason


# --------------------------------------------------------------------------
# Hook entry point
# --------------------------------------------------------------------------


def decide(event: dict[str, Any], root: Path = REPO_ROOT) -> tuple[str, str]:
    tool = event.get("tool_name", "")
    tool_input = event.get("tool_input") or {}
    if tool == "Bash":
        return decide_bash(str(tool_input.get("command", "")), root)
    if tool in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
        return decide_edit(tool_input, root)
    return ALLOW, ""


def respond(decision: str, reason: str) -> str:
    if decision == ALLOW:
        return ""
    return json.dumps(
        {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": decision,
                "permissionDecisionReason": reason,
            }
        }
    )


def main() -> int:
    try:
        event = json.loads(sys.stdin.read() or "{}")
        decision, reason = decide(event)
    except Exception as error:  # the guard must fail closed, whatever went wrong
        decision, reason = DENY, f"The guard failed and so refused the action: {error!r}"
    output = respond(decision, reason)
    if output:
        print(output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
