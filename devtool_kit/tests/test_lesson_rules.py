"""Tests for SPEC-006: the open lessons as standing instructions.

Run from the repository root:
    python3.12 devtool_kit/run_unittests.py
"""

from __future__ import annotations

import re
import unittest

from repo_files import repo_file

SKILL = repo_file(".claude/skills/write-spec/SKILL.md")
HEADING = "## Rules from lessons"
REPORT = "## Your report"
AGENTS = {
    name: repo_file(f".claude/agents/{name}-reviewer.md") for name in ("spec", "test", "security", "payments")
}

CHECKLIST = [
    "For a check the spec adds: it says who is able to write what the check relies on, and in which files a mark counts. The change being judged cannot write its own evidence. (L-011, L-015)",
    "For anything the spec reuses, skips or stops doing: it says what makes an earlier result valid, what that result is tied to and how it stops being used; when a safeguard finds a failure, what it cancels and who is told; and it lists everything else the skipped step did, with a criterion for each duty. (L-009, L-010, L-012, L-013, L-014)",
    "For anything an agent carries from one step to the next: each answer has its own name and is small, and the bulk goes in a file. (L-016, L-017)",
]
RULES = {
    "spec": [
        "In a spec that adds a check, reuses a result or removes a step, look for evidence the judged change could write itself, a file the check reads that nothing covers, a safeguard that finds a failure and cancels nothing or tells nobody, and a duty of the removed step left unstated. (L-009, L-010, L-011, L-012, L-013, L-014, L-015)",
        "Check every numeric target against the others: a recovery target, an availability target and a restore time must be able to hold together. (L-005)",
    ],
    "test": [
        "A test of a rule must show what is allowed and that everything else is refused. A test that only lists forbidden cases is a must-fix. (L-008)",
    ],
    "security": [
        "The API is not the only door: the database's own endpoints stay reachable by any client. Access rules must be tested by calling the database directly, not only through the API. (L-001)",
        "A database's hosting region does not prove where data is processed. Before personal data goes to any vendor, its data flow and residency must be stated. (L-002)",
    ],
    "payments": [
        "Money needs its states, who may cause each move, and its failure cases written down: idempotency keys, reconciliation against the payment provider, and a money record that is only added to. (L-003)",
        "A recurring schedule is local time; a scheduled moment is an exact moment in UTC. Look for a test across the clock change. (L-004)",
    ],
}


def section(name: str) -> list[str]:
    """The list items between the lessons heading and the next heading, as written."""
    lines = AGENTS[name].read_text(encoding="utf-8").splitlines()
    start = lines.index(HEADING) + 1
    body = []
    for line in lines[start:]:
        if line.startswith("#"):
            break
        body.append(line)
    return [line for line in body if line.strip()]


def items(name: str) -> list[str]:
    return [line[2:] for line in section(name) if line.startswith("- ")]


class Skill(unittest.TestCase):
    def test_the_spec_checklist_ends_with_the_three_lesson_items(self) -> None:
        # example: SPEC-006 AC-1 (docs/examples/specs)
        text = SKILL.read_text(encoding="utf-8")
        start = text.index("Before any review, check the draft yourself")
        block = text[start:].split("\n## ", 1)[0]
        listed = [line[2:] for line in block.splitlines() if line.startswith("- ")]
        self.assertEqual(CHECKLIST, listed[-3:])


class Reviewers(unittest.TestCase):
    def test_the_spec_reviewer_has_its_two_lesson_rules(self) -> None:
        # example: SPEC-006 AC-2 (docs/examples/specs)
        self.assertEqual(RULES["spec"], items("spec"))

    def test_the_test_reviewer_has_its_lesson_rule(self) -> None:
        # example: SPEC-006 AC-3 (docs/examples/specs)
        self.assertEqual(RULES["test"], items("test"))

    def test_the_security_reviewer_has_its_two_lesson_rules(self) -> None:
        # example: SPEC-006 AC-4 (docs/examples/specs)
        self.assertEqual(RULES["security"], items("security"))

    def test_the_payments_reviewer_has_its_two_lesson_rules(self) -> None:
        # example: SPEC-006 AC-5 (docs/examples/specs)
        self.assertEqual(RULES["payments"], items("payments"))

    def test_lesson_rules_sit_before_the_report_and_stay_short(self) -> None:
        # example: SPEC-006 AC-6 (docs/examples/specs)
        ending = re.compile(r"^- .* \((L-\d{3})(, L-\d{3})*\)$")
        for name, path in AGENTS.items():
            lines = path.read_text(encoding="utf-8").splitlines()
            at = lines.index(HEADING)
            self.assertEqual(REPORT, lines[lines.index(REPORT, at)], name)
            between = [line for line in lines[at + 1 : lines.index(REPORT, at)] if line.strip()]
            self.assertLessEqual(len(between), 8, name)
            for line in between:
                self.assertRegex(line, ending, name)
        for line in SKILL.read_text(encoding="utf-8").splitlines():
            if line[2:] in CHECKLIST:
                self.assertRegex(line, ending)
        for rule in CHECKLIST:
            self.assertIn(f"- {rule}", SKILL.read_text(encoding="utf-8").splitlines())


if __name__ == "__main__":
    unittest.main()
