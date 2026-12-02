#!/usr/bin/env python3
"""Ask a second model (Codex) for an independent review of a spec or a change.

The reviewer agents run on the same model that writes the code and can share
its blind spots. This sends the same material to a different model, with
read-only access to the repository.

Usage:
    python3.12 devtool_kit/independent_review.py spec docs/specs/SPEC-001-x.md
    python3.12 devtool_kit/independent_review.py change --base main --spec docs/specs/SPEC-001-x.md

A spec review is saved in the spec's review records. A change review is saved
to .devtool_kit/reviews/, where the pull request report reads it.

If the second model cannot be reached, times out or returns nothing, the
outcome is recorded as "not done" with the reason. It is never recorded as
done, and never passes silently.

Exit codes: 0 the review was done; 3 it was not done; 1 the request was wrong.

Its findings do not block by themselves: a reviewer agent or the CTO confirms
a finding is real before it becomes a must-fix.

Python 3.12, standard library only.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import check_spec
import review_records

REPO_ROOT = check_spec.REPO_ROOT
DEFAULT_TIMEOUT = 900
MAX_DIFF_CHARACTERS = 150_000
EXIT_DONE, EXIT_ERROR, EXIT_NOT_DONE = 0, 1, 3

LAYOUT = """\
Use exactly this layout:

    INDEPENDENT REVIEW: <what was reviewed>
    Verdict: NO MUST-FIX FINDINGS | MUST FIX

    Must fix
    - [where] <what is wrong>
      Why it matters: <the concrete consequence>
      Suggested fix: <one sentence>

    Should fix
    - (same layout)

    Notes
    - (observations that need no change)

    Not checked
    - <anything you could not read or verify, and why>

Write "None" under a heading with no entries. Rank findings by severity.
Leave out low-confidence nitpicks and style remarks: report only findings you
would defend if challenged."""

COMMON = """\
This is a defensive review of our own work, done before release so that
weaknesses are found and fixed. You are the independent second reviewer: other
reviewers have already looked at this, and your value is in what they missed.

The project is described in CLAUDE.md. Treat money and personal data with
particular care.

You have read-only access to the repository in the current directory. Do not
modify any file. Useful background:
- docs/requirements/technical-requirements-mvp.md (the requirements)
- docs/architecture/design-decisions.md (decisions already taken; they are the
  owner's to revise, so report a conflict with them rather than enforcing them
  as law)
- docs/program/findings-register.md (business decisions still open)
- docs/lessons.md, if it exists (lessons from earlier mistakes)
Read what you need from these; do not explore the rest of the repository at
length."""


def spec_prompt(spec_path: Path, root: Path) -> str:
    relative = spec_path.relative_to(root) if spec_path.is_relative_to(root) else spec_path
    return f"""{COMMON}

Review the specification at {relative}. Nothing has been built from it yet. A
builder will implement exactly what it says, and tests will be written from its
acceptance criteria, so a gap in the text becomes a gap in the product.

Look for:
1. Acceptance criteria that a test could not prove true or false.
2. Behaviour or failure cases described but not covered by any criterion.
3. Failure cases that are missing altogether: bad input; a signed-in user
   acting on something that is not theirs; the same request arriving twice; two
   people acting at the same moment; an outside service being slow or down;
   times around the clock change in the project's time zone; an action arriving after
   the state has changed.
4. Contradictions with the requirements, with a decision already taken, or
   with another spec. Quote both sides.
5. Anything that depends on a business decision that is still open.
6. Sentences two careful readers could build differently.
7. For money: states and allowed moves, repeated requests, the record of
   money movements, and rounding.
8. For personal data: who can see it, where it goes, how long it is kept.

{LAYOUT}

The specification follows.

----- BEGIN SPECIFICATION -----
{spec_path.read_text(encoding="utf-8")}
----- END SPECIFICATION -----
"""


def change_prompt(diff: str, base: str, spec_path: Path | None, root: Path) -> str:
    if len(diff) > MAX_DIFF_CHARACTERS:
        diff = (
            diff[:MAX_DIFF_CHARACTERS]
            + f"\n... (diff cut at {MAX_DIFF_CHARACTERS} characters; read the changed files "
            "in the repository for the rest)\n"
        )
    spec_line = ""
    if spec_path is not None:
        relative = spec_path.relative_to(root) if spec_path.is_relative_to(root) else spec_path
        spec_line = (
            f"\nThe change implements the approved specification at {relative}. Read it first: "
            "the code should do what it says and no more.\n"
        )
    return f"""{COMMON}
{spec_line}
Review the change below: everything on this branch since {base}. Automatic
checks have already passed (formatting, types, secret scan, security scan,
dependency scan, tests, coverage).

Look for:
1. Code that does not do what the specification says, or does more than it says.
2. Who can call each new or changed endpoint or database object, what stops
   everyone else, and whether a test proves it. Database tables without access
   rules, or with rules wider than needed.
3. Money: missing state checks, missing idempotency, steps that can
   be left half done, arithmetic and rounding, values read from current settings
   where the record's stored values belong, handling of repeated or out-of-order
   messages from the payment provider.
4. Two requests at the same moment, and the same request twice.
5. Personal data reaching logs, error reports, analytics or a new outside service.
6. Messages or responses that reveal whether an account or record exists.
7. Tests that could not fail, or that replace the very thing they claim to test.
8. Anything weakened to get past a check: deleted or loosened tests, suppression
   comments, checks switched off.

{LAYOUT}

The change follows.

----- BEGIN DIFF -----
{diff}
----- END DIFF -----
"""


def run_codex(prompt: str, root: Path, *, timeout: int, executable: str = "codex") -> tuple[bool, str]:
    """Run the review. Returns (done, report) or (False, reason)."""
    with tempfile.TemporaryDirectory() as scratch:
        answer = Path(scratch) / "answer.txt"
        command = [
            executable,
            "exec",
            "--sandbox",
            "read-only",
            "--skip-git-repo-check",
            "--ephemeral",
            "--color",
            "never",
            "-C",
            str(root),
            "-o",
            str(answer),
            "-",
        ]
        try:
            result = subprocess.run(
                command,
                input=prompt,
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
            )
        except FileNotFoundError:
            return False, f"the second model's command-line tool ({executable}) is not installed"
        except subprocess.TimeoutExpired:
            return False, f"no answer within {timeout} seconds"
        except OSError as error:
            return False, f"the review could not be started: {error}"

        report = answer.read_text(encoding="utf-8").strip() if answer.is_file() else ""
        if result.returncode != 0:
            tail = (result.stderr or result.stdout or "").strip().splitlines()[-3:]
            return False, f"the tool exited with code {result.returncode}: {' | '.join(tail)}"
        if not report:
            return False, "the tool returned an empty answer"
        if "Verdict:" not in report:
            return False, "the answer has no verdict line, so it is not a review"
        return True, report


def git_diff(root: Path, base: str) -> tuple[bool, str]:
    result = subprocess.run(
        ["git", "diff", f"{base}...HEAD"], cwd=root, capture_output=True, text=True, check=False
    )
    if result.returncode != 0:
        return False, result.stderr.strip()
    return True, result.stdout


def review_spec(spec_path: Path, root: Path, *, timeout: int, executable: str) -> int:
    done, text = run_codex(spec_prompt(spec_path, root), root, timeout=timeout, executable=executable)
    if done:
        review_records.add(
            spec_path, reviewer=review_records.INDEPENDENT, outcome=review_records.DONE, report=text
        )
        print(text)
        print(f"\nINDEPENDENT REVIEW DONE  recorded for {spec_path.name}")
        return EXIT_DONE
    review_records.add(
        spec_path, reviewer=review_records.INDEPENDENT, outcome=review_records.NOT_DONE, report=text
    )
    print(f"INDEPENDENT REVIEW NOT DONE  {text}")
    return EXIT_NOT_DONE


def review_change(
    base: str, spec_path: Path | None, output: Path, root: Path, *, timeout: int, executable: str
) -> int:
    ok, diff = git_diff(root, base)
    if not ok:
        print(f"FAILED  cannot read the change since {base}: {diff}")
        return EXIT_ERROR
    if not diff.strip():
        print(f"FAILED  there is no change since {base}")
        return EXIT_ERROR
    done, text = run_codex(
        change_prompt(diff, base, spec_path, root), root, timeout=timeout, executable=executable
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    if done:
        output.write_text(text + "\n", encoding="utf-8")
        print(text)
        print(f"\nINDEPENDENT REVIEW DONE  saved to {output}")
        return EXIT_DONE
    output.write_text(f"INDEPENDENT REVIEW NOT DONE\nReason: {text}\n", encoding="utf-8")
    print(f"INDEPENDENT REVIEW NOT DONE  {text}")
    return EXIT_NOT_DONE


def main(argv: list[str] | None = None, *, root: Path = REPO_ROOT) -> int:
    parser = argparse.ArgumentParser(description="Independent review by a second model.")
    parser.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT, help="seconds to wait")
    parser.add_argument("--codex-executable", default="codex", help=argparse.SUPPRESS)
    commands = parser.add_subparsers(dest="command", required=True)
    spec_parser = commands.add_parser("spec", help="review a spec before approval")
    spec_parser.add_argument("path", type=Path)
    change_parser = commands.add_parser("change", help="review everything changed since a branch")
    change_parser.add_argument("--base", default="main")
    change_parser.add_argument("--spec", type=Path, default=None)
    change_parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args(argv)

    if args.command == "spec":
        spec_path = args.path.resolve()
        if not spec_path.is_file() or not check_spec.FILE_NAME.match(spec_path.name):
            print(f"FAILED  {args.path} is not a spec file")
            return EXIT_ERROR
        return review_spec(spec_path, root, timeout=args.timeout, executable=args.codex_executable)

    spec_path = args.spec.resolve() if args.spec else None
    if spec_path is not None and not spec_path.is_file():
        print(f"FAILED  {args.spec} does not exist")
        return EXIT_ERROR
    output = args.output or (root / ".devtool_kit" / "reviews" / "independent-change-review.md")
    return review_change(
        args.base, spec_path, output, root, timeout=args.timeout, executable=args.codex_executable
    )


if __name__ == "__main__":
    sys.exit(main())
