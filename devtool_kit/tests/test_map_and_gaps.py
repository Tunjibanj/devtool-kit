"""Tests for map.py and check_gaps.py.

graphify itself is not run by these tests; a small hand-made map stands in.

Run from the repository root:
    python3.12 devtool_kit/run_unittests.py
"""

from __future__ import annotations

import os
import sys
import unittest
from datetime import date
from pathlib import Path
from typing import ClassVar
from unittest import mock
from xml.etree import ElementTree

KIT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(KIT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_check_spec import SpecCase, build

import approve_spec
import check_gaps
import lessons
import map as code_map

TAG = "pro" + "ves:"


def graph(*links: tuple[str, str, str]) -> dict:
    """A map with one node per file and the given (user, relation, used) links."""
    files = sorted({name for user, _, used in links for name in (user, used)})
    return {
        "nodes": [{"id": name, "source_file": name} for name in files],
        "links": [{"source": user, "target": used, "relation": relation} for user, relation, used in links],
        "built_at_commit": "abc",
    }


SAMPLE = graph(
    ("api/app/routes.py", "imports", "api/app/orders.py"),
    ("api/app/orders.py", "calls", "api/app/money.py"),
    ("api/tests/test_orders.py", "calls", "api/app/orders.py"),
    ("api/app/routes.py", "contains", "api/app/unrelated.py"),
)


class Connections(unittest.TestCase):
    def test_used_by_tests_and_uses_are_separated(self) -> None:
        found = code_map.connections(SAMPLE, ["api/app/orders.py"])["api/app/orders.py"]
        self.assertEqual(["api/app/routes.py"], found["used_by"])
        self.assertEqual(["api/tests/test_orders.py"], found["tests"])
        self.assertEqual(["api/app/money.py"], found["uses"])

    def test_structure_links_are_not_dependencies(self) -> None:
        self.assertEqual(
            [], code_map.connections(SAMPLE, ["api/app/unrelated.py"])["api/app/unrelated.py"]["used_by"]
        )

    def test_reachable_follows_dependencies_through_other_files(self) -> None:
        reached = code_map.reachable_from(SAMPLE, {"api/tests/test_orders.py"})
        self.assertIn("api/app/money.py", reached)
        self.assertNotIn("api/app/routes.py", reached)

    def test_graphify_gets_no_provider_keys_and_ai_is_off(self) -> None:
        fake = {
            "ANTHROPIC_API_KEY": "k",
            "OPENAI_API_KEY": "k",
            "GEMINI_API_KEY": "k",
            "GOOGLE_API_KEY": "k",
            "GRAPHIFY_BACKEND": "gemini",
            "AWS_PROFILE": "p",
            "PATH": "/usr/bin",
        }
        with mock.patch.dict(os.environ, fake, clear=True):
            env = code_map.environment()
        self.assertEqual("none", env["GRAPHIFY_BACKEND"])
        self.assertEqual("/usr/bin", env["PATH"])
        self.assertFalse([key for key in env if key.endswith("_API_KEY") or key.startswith("AWS_")])

    def test_missing_map_is_stale(self) -> None:
        self.assertTrue(code_map.is_stale(Path("/nonexistent-folder-xyz")))


class GapCase(SpecCase):
    SETTINGS: ClassVar[dict[str, object]] = {
        "requirement_prefixes": ["FR"],
        "feature_freeze": "2030-06-30",
        "exempt": [{"path": "devtool_kit/", "reason": "tooling"}],
    }

    def run_check(
        self,
        *,
        today: date = date(2026, 12, 1),
        changed: list[str] | None = None,
        the_graph: dict | None = None,
    ) -> dict[int, check_gaps.Result]:
        results = check_gaps.check(
            self.root,
            specs_dir=self.specs,
            requirements=self.requirements,
            settings=self.SETTINGS,
            changed=changed,
            today=today,
            graph=SAMPLE if the_graph is None else the_graph,
        )
        self.results = results
        return {result.number: result for result in results}

    def put(self, relative: str, text: str) -> None:
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def approve(self, path: Path) -> None:
        self.add_reviews(path)
        ok, lines = approve_spec.approve(
            path,
            specs_dir=self.specs,
            requirements=self.requirements,
            approved_by="CTO",
            today=date(2026, 11, 26),
        )
        self.assertTrue(ok, lines)


class Traceability(GapCase):
    def test_requirement_without_spec_reports_progress_before_the_freeze(self) -> None:
        self.write(build(requirements="[FR7]"))
        result = self.run_check()[1]
        self.assertEqual(check_gaps.INFO, result.status)
        self.assertIn("1 of 2 requirements have a spec", result.details[0])
        self.assertIn("without a spec: FR8", result.details[1])

    def test_requirement_without_spec_fails_from_the_freeze(self) -> None:
        self.write(build(requirements="[FR7]"))
        self.assertEqual(check_gaps.FAIL, self.run_check(today=date(2030, 6, 30))[1].status)
        self.assertEqual(1, check_gaps.exit_code(self.results))

    def test_all_requirements_covered_passes_and_nfr_needs_no_spec(self) -> None:
        self.write(build(requirements="[FR7, FR8]"))
        self.assertEqual(check_gaps.PASS, self.run_check(today=date(2030, 7, 1))[1].status)

    def test_spec_with_no_requirement_and_no_reason_fails(self) -> None:
        self.write(build(requirements="none"))
        self.assertEqual(check_gaps.FAIL, self.run_check()[2].status)

    def test_spec_with_a_reason_passes(self) -> None:
        self.write(build(requirements="none", extra_header="no_requirement_reason: Tooling change only"))
        self.assertEqual(check_gaps.PASS, self.run_check()[2].status)

    def test_unproven_criterion_fails(self) -> None:
        self.approve(self.write(build()))
        result = self.run_check()[3]
        self.assertEqual(check_gaps.FAIL, result.status)
        self.assertTrue(any("SPEC-001 AC-1" in line for line in result.details))

    def test_tampered_approval_fails(self) -> None:
        path = self.write(build())
        self.approve(path)
        path.write_text(path.read_text(encoding="utf-8").replace("frees", "holds"), encoding="utf-8")
        self.assertEqual(check_gaps.FAIL, self.run_check()[5].status)


class CodeWithoutSpec(GapCase):
    def setUp(self) -> None:
        super().setUp()
        self.approve(self.write(build()))
        self.put("api/app/orders.py", "x = 1\n")
        self.put("api/app/money.py", "x = 1\n")
        self.put(
            "api/tests/test_orders.py",
            f"def test_a():\n    # {TAG} SPEC-001 AC-1\n    pass\n\ndef test_b():\n    # {TAG} SPEC-001 AC-2\n    pass\n",
        )

    def test_code_exercised_by_a_specs_tests_passes(self) -> None:
        self.assertEqual(check_gaps.PASS, self.run_check()[4].status)

    def test_code_nothing_points_to_fails(self) -> None:
        self.put("api/app/routes.py", "x = 1\n")
        result = self.run_check()[4]
        self.assertEqual(check_gaps.FAIL, result.status)
        self.assertEqual(
            ["api/app/routes.py: no test tagged with an approved spec exercises it"], result.details
        )

    def test_tests_of_an_unapproved_spec_do_not_count(self) -> None:
        self.write(build(spec_id="SPEC-002"), name="SPEC-002-draft.md")
        self.put("api/tests/test_orders.py", f"def test_a():\n    # {TAG} SPEC-002 AC-1\n    pass\n")
        self.assertEqual(check_gaps.FAIL, self.run_check()[4].status)

    def test_exempt_paths_and_documents_are_not_code(self) -> None:
        self.put("devtool_kit/run_gates.py", "x = 1\n")
        self.put("docs/notes.md", "# notes\n")
        self.assertEqual(check_gaps.PASS, self.run_check()[4].status)

    def test_no_map_fails_rather_than_passes(self) -> None:
        results = check_gaps.check(
            self.root,
            specs_dir=self.specs,
            requirements=self.requirements,
            settings=self.SETTINGS,
            changed=None,
            today=date(2026, 12, 1),
            graph=None,
        )
        self.assertEqual(check_gaps.FAIL, results[3].status)


class LessonsAndResult(GapCase):
    def test_open_lesson_on_changed_code_warns_without_failing(self) -> None:
        self.write(build(requirements="[FR7, FR8]"))
        lessons.add(
            self.root / "docs" / "lessons.md",
            event="bug",
            where="api/app/money.py, rounding",
            title="Fee rounded twice",
            what="x",
            lesson="y",
        )
        by_number = self.run_check(changed=["api/app/money.py"])
        self.assertEqual(check_gaps.WARN, by_number[9].status)
        self.assertIn("L-001 Fee rounded twice", by_number[9].details[0])
        self.assertNotEqual(1, check_gaps.exit_code(self.results))

    def test_lesson_elsewhere_does_not_warn(self) -> None:
        lessons.add(
            self.root / "docs" / "lessons.md",
            event="bug",
            where="mobile/src/Chat.tsx",
            title="Other",
            what="x",
            lesson="y",
        )
        self.assertEqual(check_gaps.PASS, self.run_check(changed=["api/app/money.py"])[9].status)

    def test_everything_in_order_is_a_clean_pass(self) -> None:
        self.write(build(requirements="[FR7, FR8]"))
        self.run_check()
        self.assertEqual(0, check_gaps.exit_code(self.results))


ACCESS = "acc" + "ess:"
RULE = "access-" + "rule:"
TWICE = "duplicate-" + "request:"
HEALTH = '@router.get("/healthz")\ndef health():\n    return {}\n'


class SafetyChecks(GapCase):
    def setUp(self) -> None:
        super().setUp()
        self.write(build(requirements="[FR7, FR8]"))

    def results_file(self, **cases: str) -> None:
        suite = ElementTree.Element("testsuite")
        for name, status in cases.items():
            case = ElementTree.SubElement(suite, "testcase", name=name, classname="tests.test_safety")
            if status == "failed":
                ElementTree.SubElement(case, "failure")
        folder = self.root / ".devtool_kit" / "test-results"
        folder.mkdir(parents=True, exist_ok=True)
        ElementTree.ElementTree(suite).write(folder / "api.xml")

    def tagged_test(self, name: str, tag: str) -> None:
        self.put("api/tests/test_safety.py", f"def {name}():\n    # {tag}\n    pass\n")

    def test_nothing_to_cover_passes(self) -> None:
        by_number = self.run_check()
        self.assertEqual([check_gaps.PASS] * 3, [by_number[n].status for n in (6, 7, 8)])

    def test_endpoint_without_a_permission_test_fails(self) -> None:
        self.put("api/app/routes/health.py", HEALTH)
        result = self.run_check()[6]
        self.assertEqual(check_gaps.FAIL, result.status)
        self.assertIn("GET /healthz: no test is tagged", result.details[0])

    def test_endpoint_with_a_passing_permission_test_passes(self) -> None:
        self.put("api/app/routes/health.py", HEALTH)
        self.tagged_test("test_anyone_may_call_health", f"{ACCESS} GET /healthz")
        self.results_file(test_anyone_may_call_health="passed")
        self.assertEqual(check_gaps.PASS, self.run_check()[6].status)

    def test_a_failing_permission_test_does_not_count(self) -> None:
        self.put("api/app/routes/health.py", HEALTH)
        self.tagged_test("test_anyone_may_call_health", f"{ACCESS} GET /healthz")
        self.results_file(test_anyone_may_call_health="failed")
        self.assertEqual(check_gaps.FAIL, self.run_check()[6].status)

    def test_every_method_of_a_path_needs_its_own_test(self) -> None:
        self.put(
            "api/app/routes/b.py",
            '@router.get("/orders")\ndef a(): ...\n@router.post("/orders")\ndef b(): ...\n',
        )
        self.tagged_test("test_list", f"{ACCESS} GET /orders")
        self.results_file(test_list="passed")
        result = self.run_check()[6]
        self.assertEqual(["POST /orders: no test is tagged 'access: POST /orders'"], result.details)

    def test_table_needs_an_access_rule_test(self) -> None:
        self.put(
            "supabase/migrations/001.sql",
            "create table if not exists public.orders (id uuid);\nCREATE TABLE profiles (id uuid);\n",
        )
        self.tagged_test("test_orders_rule", f"{RULE} orders")
        self.results_file(test_orders_rule="passed")
        result = self.run_check()[7]
        self.assertEqual(check_gaps.FAIL, result.status)
        self.assertEqual(["profiles: no test is tagged 'access-rule: profiles'"], result.details)

    def test_money_code_needs_a_duplicate_request_test(self) -> None:
        self.put("api/app/refunds.py", "def refund(): ...\n")
        self.put("api/app/greeting.py", "def hello(): ...\n")
        result = self.run_check()[8]
        self.assertEqual(check_gaps.FAIL, result.status)
        self.assertEqual(1, len(result.details))
        self.assertIn("api/app/refunds.py", result.details[0])

        self.tagged_test("test_refund_twice", f"{TWICE} api/app/refunds.py")
        self.results_file(test_refund_twice="passed")
        self.assertEqual(check_gaps.PASS, self.run_check()[8].status)

    def test_a_tag_outside_a_test_file_does_not_count(self) -> None:
        self.put("api/app/routes/health.py", f"# {ACCESS} GET /healthz\n" + HEALTH)
        self.assertEqual(check_gaps.FAIL, self.run_check()[6].status)


if __name__ == "__main__":
    unittest.main()
