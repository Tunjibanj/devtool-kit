"""Tests for route_reviewers.py.

Run from the repository root:
    python3.12 devtool_kit/run_unittests.py
"""

from __future__ import annotations

import io
import json
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path

KIT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(KIT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_check_spec import SpecCase, build

import route_reviewers

ROUTING = route_reviewers.load_routing(route_reviewers.DEFAULT_CONFIG)


def reviewers(*files: str) -> list[str]:
    return route_reviewers.decide(ROUTING, list(files)).reviewers


def areas(*files: str) -> list[str]:
    return list(route_reviewers.decide(ROUTING, list(files)).areas)


class RealRouting(unittest.TestCase):
    """The rules in routing.toml, as they stand."""

    def test_every_change_gets_the_task_reviewer(self) -> None:
        self.assertEqual(["task-reviewer"], reviewers("web/src/pages/about.tsx"))
        self.assertEqual(["task-reviewer"], reviewers())

    def test_database_change_files_call_security(self) -> None:
        files = ("supabase/migrations/0001_tables.sql",)
        self.assertIn("security-reviewer", reviewers(*files))
        self.assertEqual(["database-rules"], areas(*files))

    def test_money_code_calls_payments(self) -> None:
        for file in (
            "api/app/orders/service.py",
            "api/app/payments/refunds.py",
            "api/app/payment_webhooks.py",
            "api/app/admin/settings.py",
            "mobile/src/screens/OrderScreen.tsx",
        ):
            self.assertIn("payments-reviewer", reviewers(file), file)
            self.assertIn("payments", areas(file), file)

    def test_sign_in_permissions_personal_data_and_uploads_call_security(self) -> None:
        expected = {
            "api/app/auth/otp.py": "sign-in",
            "api/app/permissions.py": "permissions",
            "api/app/profiles/service.py": "personal-data",
            "api/app/uploads/photos.py": "uploads",
            "mobile/src/screens/ChatScreen.tsx": "personal-data",
        }
        for file, area in expected.items():
            self.assertIn("security-reviewer", reviewers(file), file)
            self.assertIn(area, areas(file), file)

    def test_an_api_route_calls_security_without_being_risky_by_itself(self) -> None:
        file = "api/app/routes/health.py"
        self.assertEqual(["task-reviewer", "security-reviewer"], reviewers(file))
        self.assertEqual([], areas(file))

    def test_tests_call_the_test_reviewer(self) -> None:
        self.assertIn("test-reviewer", reviewers("api/tests/test_health.py"))
        self.assertIn("test-reviewer", reviewers("mobile/src/Home.test.tsx"))

    def test_tooling_and_pipeline_call_security(self) -> None:
        for file in (".github/workflows/ci.yml", ".claude/settings.json", "devtool_kit/run_gates.py"):
            self.assertIn("security-reviewer", reviewers(file), file)

    def test_risky_words_in_tooling_file_names_do_not_make_a_change_risky(self) -> None:
        tooling = (
            "devtool_kit/pr_report.py",
            "devtool_kit/tests/test_pr_report.py",
            "devtool_kit/guards.py",
            "devtool_kit/check_github_settings.py",
            ".claude/agents/payments-reviewer.md",
            ".claude/workflows/dev-loop.js",
            ".claude/settings.json",
            ".github/workflows/ci.yml",
            "CLAUDE.md",
        )
        self.assertEqual([], areas(*tooling))
        # Each still goes to the security reviewer, by the tooling's own rule.
        for file in tooling:
            self.assertIn("security-reviewer", reviewers(file), file)
        self.assertNotIn("payments-reviewer", reviewers(".claude/settings.json"))
        self.assertEqual(("devtool_kit/*", ".claude/*", ".github/*", "CLAUDE.md"), ROUTING.tooling)

    def test_every_folder_but_the_tooling_counts_as_product(self) -> None:
        # Known product folders, and folders nobody has named yet: code put somewhere new is still caught.
        for folder in ("api", "mobile", "admin", "web", "apps/mobile", "packages/core", "scripts", "infra"):
            self.assertEqual(["personal-data"], areas(f"{folder}/src/user_export.py"), folder)
            self.assertEqual(["payments"], areas(f"{folder}/src/refunds.ts"), folder)
        self.assertEqual(["database-rules"], areas("supabase/migrations/0002.sql"))
        self.assertEqual(["permissions"], areas("infra/iam_policy.tf"))
        self.assertEqual(["payments"], areas("settings.py"))
        # A folder merely named like the tooling is not the tooling.
        self.assertEqual(["payments"], areas("api/devtool_kit/refunds.py"))

    def test_agent_instructions_are_reviewed_although_they_are_documents(self) -> None:
        for file in (
            ".claude/agents/security-reviewer.md",
            ".claude/agents/payments-reviewer.md",
            ".claude/skills/write-spec/SKILL.md",
            "CLAUDE.md",
            "devtool_kit/README.md",
        ):
            self.assertEqual(["task-reviewer", "security-reviewer"], reviewers(file), file)
        # Documents elsewhere still call no specialist.
        self.assertEqual(
            ["task-reviewer"], reviewers("docs/specs/SPEC-001-x.md", "README.md", "api/README.md")
        )

    def test_without_the_setting_risky_rules_apply_everywhere(self) -> None:
        everywhere = route_reviewers.Routing(
            always=ROUTING.always, rules=ROUTING.rules, ignore=ROUTING.ignore
        )
        self.assertEqual(
            ["personal-data"], list(route_reviewers.decide(everywhere, ["devtool_kit/pr_report.py"]).areas)
        )

    def test_documents_call_no_specialist(self) -> None:
        self.assertEqual(
            ["task-reviewer"],
            reviewers("docs/specs/SPEC-001-order-payments.md", "api/README.md"),
        )
        self.assertEqual([], areas("docs/architecture/payments-design.md"))

    def test_reviewers_come_in_a_fixed_order(self) -> None:
        self.assertEqual(
            ["task-reviewer", "security-reviewer", "payments-reviewer", "test-reviewer"],
            reviewers("api/tests/test_refunds.py", "api/app/refunds.py", "supabase/migrations/1.sql"),
        )

    def test_matching_ignores_case(self) -> None:
        self.assertIn("payments-reviewer", reviewers("mobile/src/PaymentSheet.tsx"))


class SizeCheck(SpecCase):
    def run_main(self, *arguments: str) -> tuple[int, str]:
        output = io.StringIO()
        with redirect_stdout(output):
            code = route_reviewers.main(list(arguments), root=self.root)
        return code, output.getvalue()

    def test_risky_change_under_a_standard_spec_fails(self) -> None:
        spec = self.write(build(size="standard"))
        code, output = self.run_main("--files", "api/app/refunds.py", "--spec", str(spec))
        self.assertEqual(1, code)
        self.assertIn("SIZE CHECK FAILED", output)
        self.assertIn("payments: api/app/refunds.py", output)
        self.assertIn("payments-reviewer", output)

    def test_risky_change_under_a_full_spec_passes(self) -> None:
        spec = self.write(build(size="full", areas="[payments]"))
        code, _ = self.run_main("--files", "api/app/refunds.py", "--spec", str(spec))
        self.assertEqual(0, code)

    def test_empty_areas_in_the_header_do_not_escape_the_check(self) -> None:
        spec = self.write(build(size="mini", areas="[]"))
        code, _ = self.run_main("--files", "supabase/migrations/2.sql", "--spec", str(spec))
        self.assertEqual(1, code)

    def test_harmless_change_under_a_mini_spec_passes(self) -> None:
        spec = self.write(build(size="mini"))
        code, output = self.run_main("--files", "web/src/pages/about.tsx", "--spec", str(spec))
        self.assertEqual(0, code)
        self.assertEqual("task-reviewer\n", output)

    def test_json_output(self) -> None:
        code, output = self.run_main("--files", "api/app/refunds.py", "--json")
        self.assertEqual(0, code)
        decision = json.loads(output)
        self.assertEqual(["task-reviewer", "payments-reviewer"], decision["reviewers"])
        self.assertEqual({"payments": ["api/app/refunds.py"]}, decision["risky_areas"])


class Settings(SpecCase):
    def load(self, text: str) -> route_reviewers.Routing:
        path = self.root / "routing.toml"
        path.write_text(text, encoding="utf-8")
        return route_reviewers.load_routing(path)

    def test_task_reviewer_cannot_be_removed(self) -> None:
        with self.assertRaisesRegex(route_reviewers.RoutingError, "must include task-reviewer"):
            self.load("always = []\n")

    def test_a_risky_area_cannot_be_left_without_a_rule(self) -> None:
        text = route_reviewers.DEFAULT_CONFIG.read_text(encoding="utf-8")
        without = text.replace('area = "uploads"', "")
        with self.assertRaisesRegex(route_reviewers.RoutingError, "missing: uploads"):
            self.load(without)

    def test_a_setting_misplaced_inside_a_rule_is_refused(self) -> None:
        text = route_reviewers.DEFAULT_CONFIG.read_text(encoding="utf-8")
        with self.assertRaisesRegex(route_reviewers.RoutingError, "unexpected setting"):
            self.load(text + '\nignore = ["docs/*"]\n')

    def test_unknown_reviewer_is_refused(self) -> None:
        text = route_reviewers.DEFAULT_CONFIG.read_text(encoding="utf-8")
        with self.assertRaisesRegex(route_reviewers.RoutingError, "unknown reviewer"):
            self.load(text + '\n[[rule]]\nreviewer = "nobody"\npaths = ["x"]\n')


if __name__ == "__main__":
    unittest.main()
