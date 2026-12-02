"""Tests for check_spec.py.

Run from the repository root:
    python3.12 -m unittest discover -s devtool_kit/tests -v
"""

from __future__ import annotations

import io
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

KIT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(KIT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from repo_files import repo_file

import check_spec
import review_records

REAL_TEMPLATE = repo_file("docs/specs/TEMPLATE.md")

REQUIREMENTS = """\
| Id | Area | Requirement |
|---|---|---|
| FR7 | Orders | The customer places an order. |
| FR8 | Payments | Full payment at checkout. |
| NFR3 | Security | Deny by default. |
"""

HEADER = """\
---
id: {id}
title: Cancel an order
size: {size}
status: {status}
requirements: {requirements}
feature: Order cancellation
areas: {areas}
approval:
  approved_by: {approved_by}
  approved_on: {approved_on}
  fingerprint: {fingerprint}
  independent_review: {independent_review}
---
"""

SECTIONS = {
    1: "## 1. Summary\nA customer can cancel a confirmed order.\n",
    2: "## 2. Out of scope\nCancellation by an administrator.\n",
    3: "## 3. Behaviour\n1. The customer opens the order and chooses cancel.\n",
    4: "## 4. What can go wrong\nThe request is sent twice: the second is ignored.\n",
    5: "## 5. Acceptance criteria\n- AC-1: A cancelled order frees the time slot.\n"
    "- AC-2: Cancelling twice changes nothing the second time.\n",
    6: "## 6. Test plan\n| Criterion | Test | Kind |\n|---|---|---|\n"
    "| AC-1 | test_cancel_frees_slot | API |\n"
    "| AC-2 | test_cancel_twice_is_harmless | API |\n",
    7: "## 7. Open questions\nNone\n",
    8: "## 8. States and transitions\nconfirmed to cancelled, by the customer or an administrator.\n",
    9: "## 9. Abuse and privacy\nOnly the customer who placed an order may cancel it.\n",
}


def build(
    *,
    spec_id: str = "SPEC-001",
    size: str = "standard",
    status: str = "draft",
    requirements: str = "[FR7]",
    areas: str = "[]",
    sections: tuple[int, ...] | None = None,
    replace: dict[int, str] | None = None,
    extra_header: str = "",
    approved_by: str = "",
    approved_on: str = "",
    fingerprint: str = "",
    independent_review: str = "",
) -> str:
    if sections is None:
        sections = check_spec.REQUIRED_SECTIONS[size]
    header = HEADER.format(
        id=spec_id,
        size=size,
        status=status,
        requirements=requirements,
        areas=areas,
        approved_by=approved_by,
        approved_on=approved_on,
        fingerprint=fingerprint,
        independent_review=independent_review,
    )
    if extra_header:
        header = header.replace("approval:", extra_header + "\napproval:", 1)
    parts = [header, "\n# Cancel an order\n"]
    for number in sections:
        parts.append((replace or {}).get(number, SECTIONS[number]))
    return "\n".join(parts)


class SpecCase(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root)
        self.specs = self.root / "specs"
        self.specs.mkdir()
        shutil.copy(REAL_TEMPLATE, self.specs / "TEMPLATE.md")
        self.requirements = self.root / "requirements.md"
        self.requirements.write_text(REQUIREMENTS, encoding="utf-8")

    def write(self, text: str, name: str = "SPEC-001-cancel-an-order.md") -> Path:
        path = self.specs / name
        path.write_text(text, encoding="utf-8")
        return path

    def add_reviews(
        self, path: Path, *, screening: str | None = "ready", independent: str | None = "done"
    ) -> None:
        """Put reviews on record for the spec's current text."""
        if screening:
            review_records.add(path, reviewer="spec-reviewer", outcome=screening, report="(test)")
        if independent:
            review_records.add(path, reviewer="independent", outcome=independent, report="(test)")

    def check(self, path: Path, for_approval: bool = False) -> list[check_spec.Failure]:
        return check_spec.check_spec(
            path,
            known_ids=check_spec.load_requirement_ids(self.requirements),
            template_sections=check_spec.load_template_sections(self.specs),
            for_approval=for_approval,
        )

    def rules(self, path: Path, for_approval: bool = False) -> set[int]:
        return {failure.rule for failure in self.check(path, for_approval)}

    def assert_passes(self, path: Path, for_approval: bool = False) -> None:
        failures = self.check(path, for_approval)
        self.assertEqual([], [f"[{f.rule}] {f.message}" for f in failures])


class ValidSpecs(SpecCase):
    def test_standard_spec_passes(self) -> None:
        self.assert_passes(self.write(build()), for_approval=True)

    def test_mini_spec_passes_with_three_sections(self) -> None:
        self.assert_passes(self.write(build(size="mini")), for_approval=True)

    def test_full_spec_with_areas_passes(self) -> None:
        self.assert_passes(self.write(build(size="full", areas="[payments]")), for_approval=True)

    def test_no_requirement_with_reason_passes(self) -> None:
        text = build(
            requirements="none",
            extra_header="no_requirement_reason: Tooling change, not a product requirement",
        )
        self.assert_passes(self.write(text))


class Rule1Name(SpecCase):
    def test_bad_file_name(self) -> None:
        self.assertIn(1, self.rules(self.write(build(), name="cancel.md")))

    def test_id_differs_from_file_name(self) -> None:
        self.assertIn(1, self.rules(self.write(build(spec_id="SPEC-002"))))

    def test_template_number_is_reserved(self) -> None:
        path = self.write(build(spec_id="SPEC-000"), name="SPEC-000-cancel.md")
        self.assertIn(1, self.rules(path))

    def test_duplicate_numbers(self) -> None:
        first = self.write(build())
        second = self.write(build(), name="SPEC-001-other-name.md")
        failures = check_spec.check_unique_ids([first, second])
        self.assertEqual([second], list(failures))


class Rule2Header(SpecCase):
    def test_unknown_size(self) -> None:
        self.assertIn(
            2, self.rules(self.write(build(size="standard").replace("size: standard", "size: large")))
        )

    def test_unknown_status(self) -> None:
        self.assertIn(2, self.rules(self.write(build().replace("status: draft", "status: done"))))

    def test_unknown_area(self) -> None:
        self.assertIn(2, self.rules(self.write(build(size="full", areas="[billing]"))))

    def test_template_title_rejected(self) -> None:
        text = build().replace("title: Cancel an order", "title: Short name of the change")
        self.assertIn(2, self.rules(self.write(text)))

    def test_no_header_at_all(self) -> None:
        self.assertIn(2, self.rules(self.write("# Just a heading\n")))


class Rule3Requirements(SpecCase):
    def test_unknown_requirement(self) -> None:
        self.assertIn(3, self.rules(self.write(build(requirements="[FR99]"))))

    def test_none_without_reason(self) -> None:
        self.assertIn(3, self.rules(self.write(build(requirements="none"))))

    def test_empty_list(self) -> None:
        self.assertIn(3, self.rules(self.write(build(requirements="[]"))))


class Rule4Sections(SpecCase):
    def test_missing_required_section(self) -> None:
        self.assertIn(4, self.rules(self.write(build(sections=(1, 2, 3, 5, 6, 7)))))

    def test_full_needs_sections_8_and_9(self) -> None:
        text = build(size="full", sections=(1, 2, 3, 4, 5, 6, 7))
        self.assertIn(4, self.rules(self.write(text)))

    def test_empty_section(self) -> None:
        text = build(replace={2: "## 2. Out of scope\n\n"})
        self.assertIn(4, self.rules(self.write(text)))

    def test_template_text_left_in(self) -> None:
        placeholder = "## 2. Out of scope\nWhat this spec deliberately does not do.\n"
        self.assertIn(4, self.rules(self.write(build(replace={2: placeholder}))))

    def test_wrong_title_for_number(self) -> None:
        text = build(replace={2: "## 2. Background\nSome text.\n"})
        self.assertIn(4, self.rules(self.write(text)))


class Rule5MinimumSize(SpecCase):
    def test_areas_force_full(self) -> None:
        self.assertIn(5, self.rules(self.write(build(size="standard", areas="[payments]"))))

    def test_mini_with_area_is_refused(self) -> None:
        self.assertIn(5, self.rules(self.write(build(size="mini", areas="[personal-data]"))))


class Rule6Criteria(SpecCase):
    def test_no_criteria(self) -> None:
        text = build(replace={5: "## 5. Acceptance criteria\nIt should work.\n"})
        self.assertIn(6, self.rules(self.write(text)))

    def test_gap_in_numbers(self) -> None:
        text = build(replace={5: "## 5. Acceptance criteria\n- AC-1: First.\n- AC-3: Third.\n"})
        self.assertIn(6, self.rules(self.write(text)))

    def test_criterion_without_text(self) -> None:
        text = build(replace={5: "## 5. Acceptance criteria\n- AC-1:\n- AC-2: Second.\n"})
        self.assertIn(6, self.rules(self.write(text)))

    def test_criterion_missing_from_test_plan(self) -> None:
        plan = "## 6. Test plan\n| Criterion | Test | Kind |\n|---|---|---|\n| AC-1 | test_a | unit |\n"
        self.assertIn(6, self.rules(self.write(build(replace={6: plan}))))

    def test_unknown_test_kind(self) -> None:
        plan = (
            "## 6. Test plan\n| Criterion | Test | Kind |\n|---|---|---|\n"
            "| AC-1 | test_a | manual |\n| AC-2 | test_b | unit |\n"
        )
        self.assertIn(6, self.rules(self.write(build(replace={6: plan}))))


class Rule7OpenQuestions(SpecCase):
    QUESTION = "## 7. Open questions\nWho pays the fee on a late cancellation?\n"

    def test_draft_may_have_open_questions(self) -> None:
        self.assert_passes(self.write(build(replace={7: self.QUESTION})))

    def test_open_question_blocks_approval(self) -> None:
        path = self.write(build(replace={7: self.QUESTION}))
        self.assertIn(7, self.rules(path, for_approval=True))


class Rule8Approval(SpecCase):
    def approved(self, **changes: str) -> Path:
        path = self.write(build())
        values = {
            "approved_by": "CTO",
            "approved_on": "2026-11-26",
            "fingerprint": check_spec.fingerprint(path),
            "independent_review": "done",
        }
        values.update(changes)
        path = self.write(build(status="approved", **values))
        self.add_reviews(path)
        return path

    def test_approved_spec_passes(self) -> None:
        self.assert_passes(self.approved())

    def test_fingerprint_ignores_status_and_approval_block(self) -> None:
        draft = self.write(build())
        before = check_spec.fingerprint(draft)
        self.assertEqual(before, check_spec.fingerprint(self.approved()))

    def test_edit_after_approval_is_caught(self) -> None:
        path = self.approved()
        text = path.read_text(encoding="utf-8")
        path.write_text(text.replace("frees the time slot", "keeps the time slot"), encoding="utf-8")
        self.assertIn(8, self.rules(path))

    def test_header_edit_after_approval_is_caught(self) -> None:
        path = self.approved()
        text = path.read_text(encoding="utf-8")
        path.write_text(text.replace("requirements: [FR7]", "requirements: [FR8]"), encoding="utf-8")
        self.assertIn(8, self.rules(path))

    def test_approved_without_stamp(self) -> None:
        self.assertIn(8, self.rules(self.write(build(status="approved"))))

    def test_stamp_on_a_draft(self) -> None:
        self.assertIn(8, self.rules(self.write(build(approved_by="CTO"))))

    def test_bad_date(self) -> None:
        self.assertIn(8, self.rules(self.approved(approved_on="26 November")))

    def test_independent_review_value_must_be_known(self) -> None:
        self.assertIn(8, self.rules(self.approved(independent_review="skipped")))

    def test_standard_spec_cannot_claim_review_not_required(self) -> None:
        self.assertIn(8, self.rules(self.approved(independent_review="not required")))


class Rule9ReviewRecords(SpecCase):
    def stamped(self, *, independent_review: str = "done") -> Path:
        draft = self.write(build())
        return self.write(
            build(
                status="approved",
                approved_by="CTO",
                approved_on="2026-11-26",
                fingerprint=check_spec.fingerprint(draft),
                independent_review=independent_review,
            )
        )

    def test_hand_stamped_spec_with_no_review_records_fails(self) -> None:
        self.assertEqual({9}, self.rules(self.stamped()))

    def test_spec_reviewer_said_not_ready(self) -> None:
        path = self.stamped()
        self.add_reviews(path, screening="not ready")
        self.assertEqual({9}, self.rules(path))

    def test_stamp_claims_independent_review_without_a_record(self) -> None:
        path = self.stamped()
        self.add_reviews(path, independent=None)
        self.assertEqual({9}, self.rules(path))

    def test_stamp_saying_not_done_needs_no_independent_record(self) -> None:
        path = self.stamped(independent_review="not done")
        self.add_reviews(path, independent="not done")
        self.assert_passes(path)

    def test_records_for_older_text_do_not_count(self) -> None:
        path = self.write(build())
        self.add_reviews(path)
        text = path.read_text(encoding="utf-8").replace("frees the time slot", "holds the time slot")
        path.write_text(text, encoding="utf-8")
        stamped = text.replace("status: draft", "status: approved")
        stamped = stamped.replace("approved_by: ", "approved_by: CTO").replace(
            "approved_on: ", "approved_on: 2026-11-26"
        )
        stamped = stamped.replace("  fingerprint: ", "  fingerprint: " + check_spec.fingerprint(path))
        stamped = stamped.replace("independent_review: ", "independent_review: done")
        path.write_text(stamped, encoding="utf-8")
        self.assertEqual({9}, self.rules(path))


class CommandLine(SpecCase):
    def run_main(self, *arguments: str) -> tuple[int, str]:
        output = io.StringIO()
        with redirect_stdout(output):
            code = check_spec.main(
                [
                    "--specs-dir",
                    str(self.specs),
                    "--requirements",
                    str(self.requirements),
                    *arguments,
                ]
            )
        return code, output.getvalue()

    def test_no_specs_is_not_a_failure(self) -> None:
        code, output = self.run_main()
        self.assertEqual(0, code)
        self.assertIn("No specs to check", output)

    def test_template_and_readme_are_skipped(self) -> None:
        (self.specs / "README.md").write_text("# specs\n", encoding="utf-8")
        self.assertEqual([], check_spec.find_specs(self.specs))

    def test_exit_codes_and_output(self) -> None:
        self.write(build())
        code, output = self.run_main()
        self.assertEqual(0, code)
        self.assertIn("PASS  SPEC-001-cancel-an-order.md", output)

        self.write(build(requirements="[FR99]"), name="SPEC-002-bad.md")
        code, output = self.run_main()
        self.assertEqual(1, code)
        self.assertIn("FAIL  SPEC-002-bad.md", output)
        self.assertIn("[rule 3]", output)

    def test_stray_file_in_specs_folder_fails(self) -> None:
        self.write(build(), name="notes.md")
        code, _ = self.run_main()
        self.assertEqual(1, code)


class RealTemplate(unittest.TestCase):
    def test_template_has_all_nine_sections(self) -> None:
        spec = check_spec.read_spec(REAL_TEMPLATE)
        self.assertEqual(set(check_spec.SECTION_TITLES), set(spec.sections))
        for number, (title, _) in spec.sections.items():
            self.assertEqual(check_spec.SECTION_TITLES[number], title)


if __name__ == "__main__":
    unittest.main()
