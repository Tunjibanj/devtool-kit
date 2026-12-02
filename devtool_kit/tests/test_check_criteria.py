"""Tests for check_criteria.py and run_unittests.py.

Run from the repository root:
    python3.12 -m unittest discover -s devtool_kit/tests -v
"""

from __future__ import annotations

import io
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import date
from pathlib import Path
from xml.etree import ElementTree

KIT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(KIT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_check_spec import SpecCase, build

import approve_spec
import check_criteria
import run_unittests

REAL_TAG = "pro" + "ves:"

PY_BOTH = '''\
def test_cancel_frees_slot():
    # TAG: SPEC-001 AC-1
    assert True


def test_cancel_twice_is_harmless():
    """TAG: SPEC-001 AC-2"""
    assert True
'''


class CriteriaCase(SpecCase):
    def setUp(self) -> None:
        super().setUp()
        self.results = self.root / "results"
        self.results.mkdir()

    def approved_spec(self) -> None:
        path = self.write(build())
        self.add_reviews(path)
        approved, lines = approve_spec.approve(
            path,
            specs_dir=self.specs,
            requirements=self.requirements,
            approved_by="CTO",
            today=date(2026, 11, 26),
        )
        self.assertTrue(approved, lines)

    def add_test_file(self, text: str, name: str = "api/tests/test_cancel.py") -> None:
        # The samples say "TAG:" where a real test says the tag word, so that
        # check_criteria.py does not read this file's samples as real tags.
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text.replace("TAG:", REAL_TAG), encoding="utf-8")

    def junit(self, cases: dict[str, str], classname: str = "tests.test_cancel", file: str = "a.xml") -> None:
        suite = ElementTree.Element("testsuite")
        for name, status in cases.items():
            case = ElementTree.SubElement(suite, "testcase", name=name, classname=classname)
            if status == "failed":
                ElementTree.SubElement(case, "failure")
            elif status == "error":
                ElementTree.SubElement(case, "error")
            elif status == "skipped":
                ElementTree.SubElement(case, "skipped")
        ElementTree.ElementTree(suite).write(self.results / file)

    def run_check(self) -> tuple[int, str]:
        output = io.StringIO()
        with redirect_stdout(output):
            code = check_criteria.main(
                ["--specs-dir", str(self.specs), "--results-dir", str(self.results)],
                root=self.root,
            )
        return code, output.getvalue()


class Passing(CriteriaCase):
    def test_no_approved_specs_passes(self) -> None:
        self.write(build())  # a draft
        code, output = self.run_check()
        self.assertEqual(0, code)
        self.assertIn("No approved specs", output)

    def test_every_criterion_tagged_and_passing(self) -> None:
        self.approved_spec()
        self.add_test_file(PY_BOTH)
        self.junit({"test_cancel_frees_slot": "passed", "test_cancel_twice_is_harmless": "passed"})
        code, output = self.run_check()
        self.assertEqual(0, code, output)
        self.assertIn("PROVEN  SPEC-001 AC-1: test_cancel_frees_slot", output)
        self.assertIn("2 criteria proven, 0 problem(s).", output)

    def test_one_tag_may_name_several_criteria(self) -> None:
        self.approved_spec()
        self.add_test_file("def test_cancel():\n    # TAG: SPEC-001 AC-1, AC-2\n    pass\n")
        self.junit({"test_cancel": "passed"})
        code, output = self.run_check()
        self.assertEqual(0, code, output)

    def test_tag_above_a_test_belongs_to_that_test(self) -> None:
        self.approved_spec()
        self.add_test_file(
            "# TAG: SPEC-001 AC-1\ndef test_first():\n    pass\n\n"
            "# TAG: SPEC-001 AC-2\ndef test_second():\n    pass\n"
        )
        self.junit({"test_first": "passed", "test_second": "failed"})
        code, output = self.run_check()
        self.assertEqual(1, code)
        self.assertIn("PROVEN  SPEC-001 AC-1: test_first", output)
        self.assertIn("SPEC-001 AC-2: test_second", output)

    def test_tag_after_the_last_test_is_reported(self) -> None:
        self.approved_spec()
        self.add_test_file(PY_BOTH + "\n# TAG: SPEC-001 AC-1\n")
        self.junit({"test_cancel_frees_slot": "passed", "test_cancel_twice_is_harmless": "passed"})
        code, output = self.run_check()
        self.assertEqual(1, code)
        self.assertIn("tag is not attached to any test", output)

    def test_typescript_tests_are_read(self) -> None:
        self.approved_spec()
        self.add_test_file(
            "it('frees the slot', () => {\n  // TAG: SPEC-001 AC-1\n})\n"
            "test('ignores a second cancel', async () => {\n  // TAG: SPEC-001 AC-2\n})\n",
            name="mobile/src/cancel.test.tsx",
        )
        self.junit(
            {"Cancel frees the slot": "passed", "Cancel ignores a second cancel": "passed"},
            classname="Cancel",
        )
        code, output = self.run_check()
        self.assertEqual(0, code, output)


class Failing(CriteriaCase):
    def test_criterion_with_no_tagged_test(self) -> None:
        self.approved_spec()
        self.add_test_file("def test_cancel_frees_slot():\n    # TAG: SPEC-001 AC-1\n    pass\n")
        self.junit({"test_cancel_frees_slot": "passed"})
        code, output = self.run_check()
        self.assertEqual(1, code)
        self.assertIn("SPEC-001 AC-2: no test is tagged as proving it", output)

    def test_tagged_test_failed(self) -> None:
        self.approved_spec()
        self.add_test_file(PY_BOTH)
        self.junit({"test_cancel_frees_slot": "passed", "test_cancel_twice_is_harmless": "failed"})
        code, output = self.run_check()
        self.assertEqual(1, code)
        self.assertIn("SPEC-001 AC-2: test_cancel_twice_is_harmless", output)
        self.assertIn("failed", output)

    def test_tagged_test_skipped_does_not_count(self) -> None:
        self.approved_spec()
        self.add_test_file(PY_BOTH)
        self.junit({"test_cancel_frees_slot": "passed", "test_cancel_twice_is_harmless": "skipped"})
        code, output = self.run_check()
        self.assertEqual(1, code)
        self.assertIn("skipped", output)

    def test_tagged_test_never_ran(self) -> None:
        self.approved_spec()
        self.add_test_file(PY_BOTH)
        self.junit({"test_cancel_frees_slot": "passed"})
        code, output = self.run_check()
        self.assertEqual(1, code)
        self.assertIn("is not in the test results", output)

    def test_no_results_at_all(self) -> None:
        self.approved_spec()
        self.add_test_file(PY_BOTH)
        code, output = self.run_check()
        self.assertEqual(1, code)
        self.assertIn("is not in the test results", output)

    def test_one_failing_parametrised_run_fails_the_criterion(self) -> None:
        self.approved_spec()
        self.add_test_file(PY_BOTH)
        self.junit(
            {
                "test_cancel_frees_slot[customer]": "passed",
                "test_cancel_frees_slot[admin]": "failed",
                "test_cancel_twice_is_harmless": "passed",
            }
        )
        code, output = self.run_check()
        self.assertEqual(1, code)
        self.assertIn("SPEC-001 AC-1: test_cancel_frees_slot", output)

    def test_tag_naming_a_spec_that_does_not_exist(self) -> None:
        self.approved_spec()
        self.add_test_file(PY_BOTH + "\ndef test_other():\n    # TAG: SPEC-077 AC-1\n    pass\n")
        self.junit(
            {
                "test_cancel_frees_slot": "passed",
                "test_cancel_twice_is_harmless": "passed",
                "test_other": "passed",
            }
        )
        code, output = self.run_check()
        self.assertEqual(1, code)
        self.assertIn("SPEC-077, which does not exist", output)

    def test_tag_naming_a_criterion_that_does_not_exist(self) -> None:
        self.approved_spec()
        self.add_test_file(PY_BOTH + "\ndef test_other():\n    # TAG: SPEC-001 AC-9\n    pass\n")
        self.junit(
            {
                "test_cancel_frees_slot": "passed",
                "test_cancel_twice_is_harmless": "passed",
                "test_other": "passed",
            }
        )
        code, output = self.run_check()
        self.assertEqual(1, code)
        self.assertIn("SPEC-001 AC-9, which is not a criterion", output)

    def test_tag_outside_a_test_file_does_not_count(self) -> None:
        self.approved_spec()
        self.add_test_file(PY_BOTH, name="api/app/cancel.py")
        self.junit({"test_cancel_frees_slot": "passed", "test_cancel_twice_is_harmless": "passed"})
        code, output = self.run_check()
        self.assertEqual(1, code)
        self.assertIn("no test is tagged", output)

    def test_same_test_name_in_another_file_does_not_count(self) -> None:
        self.approved_spec()
        self.add_test_file(PY_BOTH)
        self.junit(
            {"test_cancel_frees_slot": "passed", "test_cancel_twice_is_harmless": "failed"},
            classname="tests.test_cancel",
            file="a.xml",
        )
        self.junit({"test_cancel_twice_is_harmless": "passed"}, classname="tests.test_other", file="b.xml")
        code, _ = self.run_check()
        self.assertEqual(1, code)


class ResultFiles(CriteriaCase):
    def test_results_file_with_entities_is_not_parsed(self) -> None:
        self.approved_spec()
        self.add_test_file(PY_BOTH)
        (self.results / "a.xml").write_text(
            '<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa">]>'
            '<testsuite><testcase name="test_cancel_frees_slot" classname="tests.test_cancel"/>'
            '<testcase name="test_cancel_twice_is_harmless" classname="tests.test_cancel"/></testsuite>',
            encoding="utf-8",
        )
        code, output = self.run_check()
        self.assertEqual(1, code)
        self.assertIn("is not in the test results", output)


class UnittestResults(unittest.TestCase):
    """run_unittests.py writes results that check_criteria.py can read."""

    def test_results_file_records_pass_and_fail(self) -> None:
        import shutil
        import tempfile

        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root)
        tests = root / "tests"
        tests.mkdir()
        (tests / "test_sample.py").write_text(
            "import unittest\n\n"
            "class Sample(unittest.TestCase):\n"
            "    def test_good(self):\n        self.assertTrue(True)\n"
            "    def test_bad(self):\n        self.assertTrue(False)\n"
            "    @unittest.skip('later')\n    def test_later(self):\n        pass\n",
            encoding="utf-8",
        )
        output = root / "out" / "results.xml"
        with redirect_stderr(io.StringIO()):
            code = run_unittests.main(["--tests", str(tests), "--output", str(output)])

        self.assertEqual(1, code)
        outcomes = {o.name: o.status for o in check_criteria.load_results(output.parent)}
        self.assertEqual({"test_good": "passed", "test_bad": "failed", "test_later": "skipped"}, outcomes)


if __name__ == "__main__":
    unittest.main()
