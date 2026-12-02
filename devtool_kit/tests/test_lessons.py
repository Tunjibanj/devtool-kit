"""Tests for lessons.py and check_line_limits.py.

Run from the repository root:
    python3.12 devtool_kit/run_unittests.py
"""

from __future__ import annotations

import io
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import date
from pathlib import Path

KIT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(KIT))

import check_line_limits
import lessons

DAY = date(2026, 11, 26)


class Case(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root)
        self.file = self.root / "docs" / "lessons.md"

    def add(self, title: str = "Refund before the state check", **changes: str) -> tuple[str, bool]:
        values = {
            "event": "must-fix",
            "where": "SPEC-012, task T2, payments-reviewer",
            "what": "The refund was sent before the order state was checked.",
            "lesson": "Check the state in the same step as the money call.",
        }
        values.update(changes)
        return lessons.add(self.file, title=title, today=DAY, **values)


class Inbox(Case):
    def test_first_lesson_creates_the_file(self) -> None:
        lesson_id, new = self.add()
        self.assertEqual(("L-001", True), (lesson_id, new))
        text = self.file.read_text(encoding="utf-8")
        self.assertIn("# Lessons", text)
        self.assertIn("## L-001 Refund before the state check", text)
        self.assertIn("- Date: 2026-11-26", text)
        self.assertIn("- Where: SPEC-012, task T2, payments-reviewer", text)

    def test_lessons_are_numbered_in_order(self) -> None:
        self.add()
        self.assertEqual("L-002", self.add(title="Another")[0])
        self.assertEqual("L-003", self.add(title="A third")[0])
        self.assertEqual(["L-001", "L-002", "L-003"], [entry["id"] for entry in lessons.read(self.file)[1]])

    def test_the_same_lesson_is_not_added_twice(self) -> None:
        self.add()
        lesson_id, new = self.add()
        self.assertEqual(("L-001", False), (lesson_id, new))
        self.assertEqual(1, len(lessons.read(self.file)[1]))

    def test_same_title_in_another_place_is_a_different_lesson(self) -> None:
        self.add()
        self.assertEqual("L-002", self.add(where="SPEC-014, task T1, payments-reviewer")[0])

    def test_closing_removes_it_and_the_number_is_not_reused(self) -> None:
        self.add()
        self.add(title="Second")
        closed = lessons.close(self.file, "L-002")
        self.assertEqual("Second", closed["title"])
        self.assertEqual(["L-001"], [entry["id"] for entry in lessons.read(self.file)[1]])
        self.assertEqual("L-003", self.add(title="Third")[0])

    def test_numbers_survive_an_empty_inbox(self) -> None:
        self.add()
        lessons.close(self.file, "L-001")
        self.assertEqual("L-002", self.add(title="Later")[0])

    def test_closing_an_unknown_lesson_fails(self) -> None:
        self.add()
        with self.assertRaises(ValueError):
            lessons.close(self.file, "L-009")

    def test_unknown_event_and_missing_place_are_refused(self) -> None:
        with self.assertRaises(ValueError):
            self.add(event="whim")
        with self.assertRaises(ValueError):
            self.add(where="  ")

    def test_text_is_kept_on_one_line(self) -> None:
        self.add(what="First line.\nSecond line.\n- not a new field: x")
        lesson = lessons.read(self.file)[1][0]
        self.assertEqual("First line. Second line. - not a new field: x", lesson["what happened"])

    def test_command_line(self) -> None:
        output = io.StringIO()
        with redirect_stdout(output):
            code = lessons.main(
                [
                    "--file",
                    str(self.file),
                    "add",
                    "--event",
                    "blocked",
                    "--where",
                    "SPEC-001, task T3",
                    "--title",
                    "Slot hold never expires",
                    "--what",
                    "Five rounds did not fix it.",
                ]
            )
            lessons.main(["--file", str(self.file), "list"])
            lessons.main(
                ["--file", str(self.file), "close", "L-001", "--as", "dismissed", "--note", "one-off"]
            )
        self.assertEqual(0, code)
        self.assertIn("ADDED  L-001", output.getvalue())
        self.assertIn("1 open lesson(s).", output.getvalue())
        self.assertIn("CLOSED  L-001 as dismissed", output.getvalue())


class LineLimits(Case):
    def put(self, relative: str, text: str) -> None:
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def test_short_files_pass(self) -> None:
        self.put("CLAUDE.md", "# Project\n\nA few lines.\n")
        self.put(".claude/rules/api.md", "---\npaths: api/**\n---\n- Amounts are whole cents (L-003)\n")
        self.assertEqual([], check_line_limits.check(self.root))

    def test_general_instructions_over_250_lines_fail(self) -> None:
        self.put("CLAUDE.md", "line\n" * 251)
        self.assertIn("CLAUDE.md has 251 lines; the limit is 250", check_line_limits.check(self.root))
        self.put("CLAUDE.md", "line\n" * 250)
        self.assertEqual([], check_line_limits.check(self.root))

    def test_area_rule_file_over_40_lines_fails(self) -> None:
        self.put(".claude/rules/api.md", "- rule (L-001)\n" * 41)
        self.assertEqual(
            [".claude/rules/api.md has 41 lines; the limit is 40"], check_line_limits.check(self.root)
        )

    def test_area_rule_without_its_lesson_fails(self) -> None:
        self.put(".claude/rules/api.md", "# API\n- Amounts are whole cents (L-003)\n- Always be careful\n")
        problems = check_line_limits.check(self.root)
        self.assertEqual(1, len(problems))
        self.assertIn("line 3", problems[0])

    def test_rules_from_lessons_section_must_name_lessons(self) -> None:
        self.put(
            "CLAUDE.md",
            "# Project\n- an ordinary note\n\n## Rules from lessons\n- Named rule (L-002)\n- Unnamed rule\n\n## Other\n- fine\n",
        )
        problems = check_line_limits.check(self.root)
        self.assertEqual(["CLAUDE.md line 6: a rule from a lesson must name it, e.g. (L-007)"], problems)


if __name__ == "__main__":
    unittest.main()
