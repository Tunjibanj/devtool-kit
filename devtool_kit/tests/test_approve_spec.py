"""Tests for approve_spec.py.

Run from the repository root:
    python3.12 -m unittest discover -s devtool_kit/tests -v
"""

from __future__ import annotations

import contextlib
import io
import sys
import unittest
from contextlib import redirect_stdout
from datetime import date
from pathlib import Path
from unittest import mock

KIT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(KIT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_check_spec import SpecCase, build

import approve_spec
import check_spec

DAY = date(2026, 11, 26)
QUESTION = "## 7. Open questions\nWho pays the fee on a late cancellation?\n"


class ApproveCase(SpecCase):
    def approve(
        self,
        path: Path,
        approved_by: str = "CTO",
        *,
        reviews: bool = True,
        without_independent_review: bool = False,
    ) -> tuple[bool, str]:
        """Approve, first putting passing reviews on record unless told not to."""
        if reviews:
            # A spec too broken to fingerprint is refused anyway.
            with contextlib.suppress(Exception):
                self.add_reviews(path)
        approved, lines = approve_spec.approve(
            path,
            specs_dir=self.specs,
            requirements=self.requirements,
            approved_by=approved_by,
            today=DAY,
            without_independent_review=without_independent_review,
        )
        return approved, "\n".join(lines)

    def header(self, path: Path) -> dict[str, object]:
        return check_spec.read_spec(path).header


class Approving(ApproveCase):
    def test_valid_draft_is_approved_and_stamped(self) -> None:
        path = self.write(build())
        expected = check_spec.fingerprint(path)

        approved, output = self.approve(path)

        self.assertTrue(approved)
        self.assertIn("APPROVED  SPEC-001-cancel-an-order.md", output)
        header = self.header(path)
        self.assertEqual("approved", header["status"])
        self.assertEqual(
            {
                "approved_by": "CTO",
                "approved_on": "2026-11-26",
                "fingerprint": expected,
                "independent_review": "done",
            },
            header["approval"],
        )

    def test_approved_spec_then_passes_the_normal_check(self) -> None:
        path = self.write(build(size="full", areas="[payments]"))
        self.approve(path)
        self.assert_passes(path)

    def test_only_status_and_stamp_lines_change(self) -> None:
        path = self.write(build())
        before = path.read_text(encoding="utf-8").split("\n")
        self.approve(path)
        after = path.read_text(encoding="utf-8").split("\n")

        self.assertEqual(len(before), len(after))
        changed = [old for old, new in zip(before, after, strict=False) if old != new]
        self.assertEqual(
            [
                "status: draft",
                "  approved_by: ",
                "  approved_on: ",
                "  fingerprint: ",
                "  independent_review: ",
            ],
            changed,
        )

    def test_summary_reports_size_and_criteria(self) -> None:
        _, output = self.approve(self.write(build()))
        self.assertIn("size: standard", output)
        self.assertIn("criteria: 2", output)


class ReviewEvidence(ApproveCase):
    def test_no_reviews_on_record_refuses(self) -> None:
        path = self.write(build())
        text = path.read_text(encoding="utf-8")
        approved, output = self.approve(path, reviews=False)
        self.assertFalse(approved)
        self.assertIn("the spec reviewer has not reviewed this exact text", output)
        self.assertIn("the independent review has not been done", output)
        self.assertEqual(text, path.read_text(encoding="utf-8"))

    def test_spec_reviewer_not_ready_refuses(self) -> None:
        path = self.write(build())
        self.add_reviews(path, screening="not ready")
        approved, output = self.approve(path, reviews=False)
        self.assertFalse(approved)
        self.assertIn("NOT READY", output)

    def test_reviews_of_an_earlier_text_do_not_count(self) -> None:
        path = self.write(build())
        self.add_reviews(path)
        text = path.read_text(encoding="utf-8")
        path.write_text(text.replace("frees the time slot", "holds the time slot"), encoding="utf-8")
        approved, output = self.approve(path, reviews=False)
        self.assertFalse(approved)
        self.assertIn("has not reviewed this exact text", output)

    def test_independent_review_not_done_refuses_without_the_override(self) -> None:
        path = self.write(build())
        self.add_reviews(path, independent="not done")
        approved, output = self.approve(path, reviews=False)
        self.assertFalse(approved)
        self.assertIn("--without-independent-review", output)

    def test_override_approves_and_the_stamp_says_not_done(self) -> None:
        path = self.write(build())
        self.add_reviews(path, independent="not done")
        approved, output = self.approve(path, reviews=False, without_independent_review=True)
        self.assertTrue(approved, output)
        self.assertEqual("not done", self.header(path)["approval"]["independent_review"])  # type: ignore[index]
        self.assertIn("independent review: not done", output)
        self.assert_passes(path)

    def test_override_does_not_excuse_the_spec_reviewer(self) -> None:
        path = self.write(build())
        approved, _ = self.approve(path, reviews=False, without_independent_review=True)
        self.assertFalse(approved)

    def test_mini_spec_needs_only_the_spec_reviewer(self) -> None:
        path = self.write(build(size="mini"))
        self.add_reviews(path, independent=None)
        approved, output = self.approve(path, reviews=False)
        self.assertTrue(approved, output)
        self.assertEqual("not required", self.header(path)["approval"]["independent_review"])  # type: ignore[index]

    def test_override_is_not_recorded_when_the_review_was_done(self) -> None:
        path = self.write(build())
        approved, _ = self.approve(path, without_independent_review=True)
        self.assertTrue(approved)
        self.assertEqual("done", self.header(path)["approval"]["independent_review"])  # type: ignore[index]


class Refusing(ApproveCase):
    def assert_refused_unchanged(self, text: str, rule: str) -> None:
        path = self.write(text)
        approved, output = self.approve(path)
        self.assertFalse(approved)
        self.assertIn("REFUSED", output)
        self.assertIn(rule, output)
        self.assertEqual(text, path.read_text(encoding="utf-8"))

    def test_open_question_refuses(self) -> None:
        self.assert_refused_unchanged(build(replace={7: QUESTION}), "[rule 7]")

    def test_unknown_requirement_refuses(self) -> None:
        self.assert_refused_unchanged(build(requirements="[FR99]"), "[rule 3]")

    def test_area_with_wrong_size_refuses(self) -> None:
        self.assert_refused_unchanged(build(areas="[payments]"), "[rule 5]")

    def test_duplicate_number_refuses(self) -> None:
        self.write(build())
        path = self.write(build(), name="SPEC-001-zz-second.md")
        approved, output = self.approve(path)
        self.assertFalse(approved)
        self.assertIn("[rule 1]", output)


class ApprovingAgain(ApproveCase):
    def test_unchanged_approved_spec_is_left_alone(self) -> None:
        path = self.write(build())
        self.approve(path, approved_by="CTO")
        stamped = path.read_text(encoding="utf-8")

        approved, output = self.approve(path, approved_by="Someone Else")

        self.assertTrue(approved)
        self.assertIn("ALREADY APPROVED", output)
        self.assertEqual(stamped, path.read_text(encoding="utf-8"))

    def test_edited_spec_gets_a_new_stamp(self) -> None:
        path = self.write(build())
        self.approve(path)
        old = self.header(path)["approval"]["fingerprint"]  # type: ignore[index]

        text = path.read_text(encoding="utf-8")
        path.write_text(text.replace("frees the time slot", "releases the time slot"), encoding="utf-8")
        self.assertIn(8, self.rules(path))

        approved, _ = self.approve(path)

        self.assertTrue(approved)
        new = self.header(path)["approval"]["fingerprint"]  # type: ignore[index]
        self.assertNotEqual(old, new)
        self.assert_passes(path)

    def test_edited_spec_with_new_fault_is_refused(self) -> None:
        path = self.write(build())
        self.approve(path)
        text = path.read_text(encoding="utf-8")
        path.write_text(text.replace("## 7. Open questions\nNone", QUESTION.rstrip("\n")), encoding="utf-8")

        approved, output = self.approve(path)

        self.assertFalse(approved)
        self.assertIn("[rule 7]", output)

    def test_hand_typed_stamp_on_a_draft_is_replaced_by_a_real_one(self) -> None:
        path = self.write(build(approved_by="Agent", fingerprint="sha256:fake"))
        approved, _ = self.approve(path)
        self.assertTrue(approved)
        approval = self.header(path)["approval"]
        self.assertEqual("CTO", approval["approved_by"])  # type: ignore[index]
        self.assertEqual(check_spec.fingerprint(path), approval["fingerprint"])  # type: ignore[index]


class CommandLine(ApproveCase):
    def run_main(self, *arguments: str, name: str | None = "CTO") -> tuple[int, str]:
        output = io.StringIO()
        with mock.patch.object(approve_spec, "git_user_name", return_value=name), redirect_stdout(output):
            code = approve_spec.main(["--requirements", str(self.requirements), *arguments])
        return code, output.getvalue()

    def test_approves_and_exits_zero(self) -> None:
        path = self.write(build())
        self.add_reviews(path)
        code, output = self.run_main(str(path))
        self.assertEqual(0, code)
        self.assertIn("APPROVED", output)

    def test_refusal_exits_one(self) -> None:
        path = self.write(build(replace={7: QUESTION}))
        code, _ = self.run_main(str(path))
        self.assertEqual(1, code)

    def test_missing_file(self) -> None:
        code, output = self.run_main(str(self.specs / "SPEC-009-nope.md"))
        self.assertEqual(1, code)
        self.assertIn("does not exist", output)

    def test_template_cannot_be_approved(self) -> None:
        code, output = self.run_main(str(self.specs / "TEMPLATE.md"))
        self.assertEqual(1, code)
        self.assertIn("not a spec", output)

    def test_no_git_name_refuses(self) -> None:
        path = self.write(build())
        code, output = self.run_main(str(path), name=None)
        self.assertEqual(1, code)
        self.assertIn("no git user name", output)
        self.assertEqual("draft", self.header(path)["status"])


if __name__ == "__main__":
    unittest.main()
