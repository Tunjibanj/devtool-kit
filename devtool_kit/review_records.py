#!/usr/bin/env python3
"""Keep a record of each review of a spec, tied to the exact text reviewed.

A record holds the reviewer, the outcome, the date, the report, and the
fingerprint of the spec at the time. The approval command and the spec check
use the records to confirm that the text being approved is the text that was
reviewed. Records live in docs/specs/reviews/, one file per spec, in git.

Usage:
    python3.12 devtool_kit/review_records.py add docs/specs/SPEC-001-x.md \\
        --reviewer spec-reviewer --report-file /path/to/report.txt
    python3.12 devtool_kit/review_records.py show docs/specs/SPEC-001-x.md

The outcome of a spec-reviewer record is read from the "Verdict:" line of the
report itself. Records from the independent review are written by
independent_review.py.

Python 3.12, standard library only.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import check_spec

SPEC_REVIEWER = "spec-reviewer"
INDEPENDENT = "independent"
READY, NOT_READY = "ready", "not ready"
DONE, NOT_DONE = "done", "not done"
OUTCOMES = {SPEC_REVIEWER: (READY, NOT_READY), INDEPENDENT: (DONE, NOT_DONE)}

VERDICT = re.compile(r"^\s*Verdict:\s*(READY FOR THE CTO|NOT READY)\s*$", re.MULTILINE)


class RecordError(Exception):
    """A review record cannot be written or read."""


def records_file(spec_path: Path) -> Path:
    match = check_spec.FILE_NAME.match(spec_path.name)
    if not match:
        raise RecordError(f"{spec_path.name} is not named like a spec")
    return spec_path.parent / "reviews" / f"{match.group(1)}.json"


def load(spec_path: Path) -> list[dict[str, str]]:
    path = records_file(spec_path)
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise RecordError(f"{path.name} cannot be read: {error}") from error
    reviews = data.get("reviews") if isinstance(data, dict) else None
    if not isinstance(reviews, list):
        raise RecordError(f"{path.name} has no list of reviews")
    return [review for review in reviews if isinstance(review, dict)]


def add(
    spec_path: Path,
    *,
    reviewer: str,
    outcome: str,
    report: str,
    today: date | None = None,
) -> dict[str, str]:
    if reviewer not in OUTCOMES:
        raise RecordError(f"unknown reviewer {reviewer!r}")
    if outcome not in OUTCOMES[reviewer]:
        raise RecordError(f"outcome for {reviewer} must be one of: {', '.join(OUTCOMES[reviewer])}")
    record = {
        "reviewer": reviewer,
        "outcome": outcome,
        "date": (today or date.today()).isoformat(),
        "fingerprint": check_spec.fingerprint(spec_path),
        "report": report.strip(),
    }
    reviews = [*load(spec_path), record]
    path = records_file(spec_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    spec_id = path.stem
    path.write_text(
        json.dumps({"spec": spec_id, "reviews": reviews}, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return record


def latest(spec_path: Path, reviewer: str) -> dict[str, str] | None:
    """The most recent record by this reviewer for the spec's current text."""
    current = check_spec.fingerprint(spec_path)
    matching = [
        review
        for review in load(spec_path)
        if review.get("reviewer") == reviewer and review.get("fingerprint") == current
    ]
    return matching[-1] if matching else None


def outcome_from_report(report: str) -> str:
    match = VERDICT.search(report)
    if not match:
        raise RecordError("the report has no line 'Verdict: READY FOR THE CTO' or 'Verdict: NOT READY'")
    return READY if match.group(1) == "READY FOR THE CTO" else NOT_READY


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Record or show the reviews of a spec.")
    commands = parser.add_subparsers(dest="command", required=True)
    add_parser = commands.add_parser("add", help="record a spec reviewer's report")
    add_parser.add_argument("spec", type=Path)
    add_parser.add_argument("--reviewer", choices=(SPEC_REVIEWER,), default=SPEC_REVIEWER)
    add_parser.add_argument("--report-file", type=Path, required=True)
    show_parser = commands.add_parser("show", help="list the reviews on record")
    show_parser.add_argument("spec", type=Path)
    args = parser.parse_args(argv)

    spec_path = args.spec.resolve()
    try:
        if args.command == "add":
            report = args.report_file.read_text(encoding="utf-8")
            record = add(
                spec_path,
                reviewer=args.reviewer,
                outcome=outcome_from_report(report),
                report=report,
            )
            print(f"RECORDED  {args.reviewer}: {record['outcome']}  ({record['fingerprint'][:19]}...)")
            return 0
        current = check_spec.fingerprint(spec_path)
        reviews = load(spec_path)
        if not reviews:
            print("No reviews on record.")
        for review in reviews:
            state = "current text" if review.get("fingerprint") == current else "older text"
            print(f"{review.get('date')}  {review.get('reviewer'):<14} {review.get('outcome'):<10} {state}")
        return 0
    except (RecordError, OSError, check_spec.SpecFormatError) as error:
        print(f"FAILED  {error}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
