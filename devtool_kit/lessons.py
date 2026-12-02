#!/usr/bin/env python3
"""The lessons inbox: record what went wrong, so that it can become a check.

A lesson is recorded when one of these things happens: a correction from the
CTO, a reviewer's "must fix" on code or on a spec, a task that hits the retry limit, a pipeline
failure after the local checks passed, a bug found after merging, or a spec
changed after approval.

A lesson stays in docs/lessons.md until the CTO has it promoted (into a test
or check, a guard, a reviewer instruction or a written rule) or dismissed.
It then leaves the inbox; git history keeps the record.

Usage:
    python3.12 devtool_kit/lessons.py add --event must-fix --where "SPEC-012, task T2, payments-reviewer" \\
        --title "Refund issued before the state check" --what "..." --lesson "..."
    python3.12 devtool_kit/lessons.py list
    python3.12 devtool_kit/lessons.py close L-004 --as promoted \\
        --note "now a test in api/tests/test_refunds.py"

Python 3.12, standard library only.
"""

from __future__ import annotations

import argparse
import re
import sys
from datetime import date
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_FILE = REPO_ROOT / "docs" / "lessons.md"

EVENTS = (
    "correction",  # the CTO corrected something
    "must-fix",  # a reviewer required a fix
    "blocked",  # a task hit the retry limit
    "pipeline",  # the pipeline failed after the local checks passed
    "bug",  # a bug was found after merging
    "spec-changed",  # a spec was changed after approval
    "council-review",  # found by a second-opinion review
    "spec-review",  # a must-fix found when a spec was reviewed
)
HEADING = re.compile(r"^## (L-(\d{3})) (.+)$")
NEXT_NUMBER = re.compile(r"\n*Next lesson number: (\d+)\n?")
INTRO = """# Lessons

The inbox of things that went wrong and have not yet been turned into a check.
Entries are added by `devtool_kit/lessons.py`. At the end of each feature the
open lessons are proposed to the CTO one at a time; a lesson that is promoted
or dismissed is removed from this file, and git history keeps the record.
"""


def read(path: Path) -> tuple[str, list[dict[str, str]]]:
    """The text before the first lesson, and the lessons."""
    if not path.is_file():
        return INTRO, []
    intro: list[str] = []
    lessons: list[dict[str, str]] = []
    current: dict[str, str] | None = None
    for line in path.read_text(encoding="utf-8").split("\n"):
        match = HEADING.match(line)
        if match:
            current = {"id": match.group(1), "title": match.group(3), "body": ""}
            lessons.append(current)
        elif current is None:
            intro.append(line)
        else:
            current["body"] += line + "\n"
    for lesson in lessons:
        for key in ("Date", "Event", "Where", "What happened", "Lesson"):
            found = re.search(rf"^- {key}: (.*)$", lesson["body"], re.MULTILINE)
            lesson[key.lower()] = found.group(1).strip() if found else ""
    return "\n".join(intro).rstrip("\n") + "\n", lessons


def write(path: Path, intro: str, lessons: list[dict[str, str]]) -> None:
    parts = [intro.rstrip("\n") + "\n"]
    for lesson in lessons:
        parts.append(f"\n## {lesson['id']} {lesson['title']}\n{lesson['body'].strip()}\n")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(parts), encoding="utf-8")


def _one_line(text: str) -> str:
    return " ".join(text.split())


def add(
    path: Path, *, event: str, where: str, title: str, what: str, lesson: str, today: date | None = None
) -> tuple[str, bool]:
    """Add a lesson. Returns its id, and False if the same lesson was already open."""
    if event not in EVENTS:
        raise ValueError(f"event must be one of: {', '.join(EVENTS)}")
    title, where = _one_line(title), _one_line(where)
    if not title or not where:
        raise ValueError("a lesson needs a title and a place (spec, file or reviewer)")
    intro, lessons = read(path)
    for existing in lessons:
        if (existing["event"], existing["where"], existing["title"]) == (event, where, title):
            return existing["id"], False
    # Numbers are never reused, even after a lesson has left the inbox: the
    # next number is kept in the file.
    stored = NEXT_NUMBER.search(intro)
    highest = max((int(entry["id"][2:]) for entry in lessons), default=0)
    number = max(int(stored.group(1)) if stored else 1, highest + 1)
    intro = NEXT_NUMBER.sub("", intro)
    lesson_id = f"L-{number:03d}"
    body = (
        f"- Date: {(today or date.today()).isoformat()}\n"
        f"- Event: {event}\n"
        f"- Where: {where}\n"
        f"- What happened: {_one_line(what)}\n"
        f"- Lesson: {_one_line(lesson)}\n"
    )
    lessons.append({"id": lesson_id, "title": title, "body": body})
    write(path, intro.rstrip("\n") + f"\n\nNext lesson number: {number + 1}\n", lessons)
    return lesson_id, True


def close(path: Path, lesson_id: str) -> dict[str, str]:
    intro, lessons = read(path)
    for lesson in lessons:
        if lesson["id"] == lesson_id:
            lessons.remove(lesson)
            write(path, intro, lessons)
            return lesson
    raise ValueError(f"{lesson_id} is not in the inbox")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="The lessons inbox.")
    parser.add_argument("--file", type=Path, default=DEFAULT_FILE)
    commands = parser.add_subparsers(dest="command", required=True)
    add_parser = commands.add_parser("add")
    add_parser.add_argument("--event", required=True, choices=EVENTS)
    add_parser.add_argument("--where", required=True)
    add_parser.add_argument("--title", required=True)
    add_parser.add_argument("--what", required=True)
    add_parser.add_argument("--lesson", default="to be worked out when the lesson is reviewed")
    commands.add_parser("list")
    close_parser = commands.add_parser("close")
    close_parser.add_argument("id")
    close_parser.add_argument("--as", dest="outcome", required=True, choices=("promoted", "dismissed"))
    close_parser.add_argument("--note", required=True, help="what it became, or why it was dismissed")
    args = parser.parse_args(argv)

    try:
        if args.command == "add":
            lesson_id, new = add(
                args.file,
                event=args.event,
                where=args.where,
                title=args.title,
                what=args.what,
                lesson=args.lesson,
            )
            print(f"{'ADDED' if new else 'ALREADY OPEN'}  {lesson_id}  {args.title}")
        elif args.command == "list":
            _, lessons = read(args.file)
            for lesson in lessons:
                print(f"{lesson['id']}  {lesson['event']:<14} {lesson['title']}  [{lesson['where']}]")
            print(f"\n{len(lessons)} open lesson(s).")
        else:
            lesson = close(args.file, args.id)
            print(f"CLOSED  {args.id} as {args.outcome}: {args.note}")
            print(f"        {lesson['title']}")
    except ValueError as error:
        print(f"FAILED  {error}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
