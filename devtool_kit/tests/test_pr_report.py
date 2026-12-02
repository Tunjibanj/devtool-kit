"""Tests for pr_report.py and status.py.

Run from the repository root:
    python3.12 devtool_kit/run_unittests.py
"""

from __future__ import annotations

import io
import json
import subprocess
import sys
import unittest
from contextlib import redirect_stdout
from datetime import date
from pathlib import Path
from xml.etree import ElementTree

KIT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(KIT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_check_spec import REQUIREMENTS, SpecCase, build

import approve_spec
import check_spec
import pr_report
import status

TAG = "pro" + "ves:"
TESTS = f"def test_frees_slot():\n    # {TAG} SPEC-001 AC-1\n    pass\n\ndef test_twice():\n    # {TAG} SPEC-001 AC-2\n    pass\n"
PASS_REPORT = "REVIEW (x): SPEC-001, whole change\nVerdict: PASS\n\nMust fix\nNone\n"


ROUTING = """always = ["task-reviewer"]
ignore = ["docs/*", "*.md"]

[[rule]]
reviewer = "payments-reviewer"
area = "payments"
paths = ["*payment*"]

[[rule]]
reviewer = "test-reviewer"
paths = ["*test_*.py"]
"""
# Every risky area must have a rule. These match no file in the small repository.
NO_RULES = 'always = ["task-reviewer"]\nignore = ["docs/*", "*.md"]\n' + "".join(
    f'\n[[rule]]\nreviewer = "security-reviewer"\narea = "{area}"\npaths = ["*no-file-is-named-{area}*"]\n'
    for area in check_spec.AREAS
)
ROUTING += "".join(
    f'\n[[rule]]\nreviewer = "security-reviewer"\narea = "{area}"\npaths = ["*no-file-is-named-{area}*"]\n'
    for area in check_spec.AREAS
    if area != "payments"
)


class ReportCase(SpecCase):
    """A small repository with an approved spec, a feature branch and passing results."""

    SIZE = "standard"

    def use_routing(self, text: str) -> None:
        """Route by these rules, not by the repository's own, which name real folders."""
        config = self.root / "routing.toml"
        config.write_text(text, encoding="utf-8")
        pr_report.ROUTING_CONFIG = config

    def setUp(self) -> None:
        super().setUp()
        self.addCleanup(setattr, pr_report, "ROUTING_CONFIG", pr_report.ROUTING_CONFIG)
        self.use_routing(ROUTING)
        self.repo = self.root / "repo"
        self.specs = self.repo / "docs" / "specs"
        self.specs.mkdir(parents=True)
        (self.specs / "TEMPLATE.md").write_text(
            (self.root / "specs" / "TEMPLATE.md").read_text(encoding="utf-8"), encoding="utf-8"
        )
        self.requirements = self.repo / "requirements.md"
        self.requirements.write_text(REQUIREMENTS, encoding="utf-8")
        (self.repo / ".gitignore").write_text(".devtool_kit/\n", encoding="utf-8")
        self.git("init", "-q", "-b", "main")
        self.put("api/tests/test_old.py", "def test_old_behaviour():\n    pass\n")
        self.commit("start")
        self.git("checkout", "-q", "-b", "feature/cancel")

        self.spec = self.write(build(size=self.SIZE))
        self.add_reviews(self.spec, independent=None if self.SIZE == "mini" else "done")
        approved, lines = approve_spec.approve(
            self.spec,
            specs_dir=self.specs,
            requirements=self.requirements,
            approved_by="CTO",
            today=date(2026, 11, 26),
        )
        self.assertTrue(approved, lines)
        self.put("api/tests/test_cancel.py", TESTS)
        self.put("api/app/cancel.py", "def cancel():\n    return True\n")
        self.commit("feature")

        suite = ElementTree.Element("testsuite")
        for name in ("test_frees_slot", "test_twice"):
            ElementTree.SubElement(suite, "testcase", name=name, classname="tests.test_cancel")
        results = self.repo / ".devtool_kit" / "test-results"
        results.mkdir(parents=True)
        ElementTree.ElementTree(suite).write(results / "api.xml")
        self.save_gates()
        for reviewer in pr_report.route_reviewers.REVIEWERS:
            self.save_review(reviewer, PASS_REPORT)
        self.put(
            ".devtool_kit/reviews/independent-change-review.md",
            "INDEPENDENT REVIEW: change\nVerdict: NO MUST-FIX FINDINGS\n",
        )

    def git(self, *arguments: str) -> str:
        result = subprocess.run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *arguments],
            cwd=self.repo,
            check=True,
            capture_output=True,
            text=True,
        )
        return result.stdout.strip()

    def commit(self, message: str) -> None:
        self.git("add", "-A")
        self.git("commit", "-q", "-m", message)

    def put(self, relative: str, text: str) -> None:
        path = self.repo / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def save_gates(self, result: str = "PASS", gate_set: str = "full", commit: str | None = None) -> None:
        record = {
            "set": gate_set,
            "result": result,
            "commit": commit or self.git("rev-parse", "HEAD"),
            "parts": ["api"],
            "parts_without_code": ["mobile"],
            "checks": [{"number": 7, "name": "Tests", "part": "api", "status": result, "detail": ""}],
        }
        self.put(".devtool_kit/gates-last.json", json.dumps(record))

    def save_review(self, reviewer: str, text: str) -> int:
        report = self.root / "report.txt"
        report.write_text(text, encoding="utf-8")
        with redirect_stdout(io.StringIO()):
            return pr_report.main(
                ["save-review", "--reviewer", reviewer, "--report-file", str(report)], root=self.repo
            )

    def build_report(self) -> tuple[int, str]:
        output = io.StringIO()
        with redirect_stdout(output):
            code = pr_report.main(["build", "--spec", str(self.spec), "--base", "main"], root=self.repo)
        return code, output.getvalue()


class Ready(ReportCase):
    def test_everything_in_place_is_ready(self) -> None:
        code, report = self.build_report()
        self.assertEqual(0, code, report)
        self.assertIn("**Status: READY FOR THE CTO**", report)
        self.assertIn(
            "| AC-1 | A cancelled order frees the time slot. | `test_frees_slot` | passed |", report
        )
        self.assertIn("| task-reviewer | PASS |", report)
        self.assertIn("| independent (second model) | NO MUST-FIX FINDINGS |", report)
        saved = (self.repo / ".devtool_kit" / "pr-report.md").read_text(encoding="utf-8")
        self.assertEqual(report.strip(), saved.strip())
        self.assertIn("Spec: `docs/specs/SPEC-001-cancel-an-order.md`", report)

    def test_independent_review_not_done_is_stated_but_does_not_block(self) -> None:
        self.put(
            ".devtool_kit/reviews/independent-change-review.md",
            "INDEPENDENT REVIEW NOT DONE\nReason: usage limit reached\n",
        )
        code, report = self.build_report()
        self.assertEqual(0, code, report)
        self.assertIn("| independent (second model) | **not done** |", report)
        self.assertIn("independent review not done: usage limit reached", report)

    def test_independent_must_fix_is_surfaced_for_confirmation(self) -> None:
        self.put(
            ".devtool_kit/reviews/independent-change-review.md",
            "INDEPENDENT REVIEW: change\nVerdict: MUST FIX\n",
        )
        code, report = self.build_report()
        self.assertEqual(0, code)
        self.assertIn("independent review reported must-fix findings", report)


class NotReady(ReportCase):
    def assert_not_ready(self, reason: str) -> str:
        code, report = self.build_report()
        self.assertEqual(1, code, report)
        self.assertIn("**Status: NOT READY**", report)
        self.assertIn(reason, report)
        return report

    def test_a_reviewer_has_not_reported(self) -> None:
        (self.repo / ".devtool_kit" / "reviews" / "security-reviewer.md").unlink()
        self.assert_not_ready("security-reviewer has not reviewed the whole change")

    def test_a_reviewer_says_must_fix(self) -> None:
        self.save_review("test-reviewer", "REVIEW (test): x\nVerdict: MUST FIX\n")
        self.assert_not_ready("test-reviewer: MUST FIX")

    def test_gates_failed(self) -> None:
        self.save_gates(result="FAIL")
        self.assert_not_ready("the gate result is FAIL")

    def test_gates_incomplete(self) -> None:
        self.save_gates(result="INCOMPLETE")
        self.assert_not_ready("the gate result is INCOMPLETE")

    def test_only_the_fast_gates_were_run(self) -> None:
        self.save_gates(gate_set="fast")
        self.assert_not_ready("fast set, not the full set")

    def test_gates_were_run_on_an_earlier_commit(self) -> None:
        self.put("api/app/cancel.py", "def cancel():\n    return False\n")
        self.commit("changed after the gates ran")
        self.assert_not_ready("gate results are for an earlier commit")

    def test_uncommitted_changes(self) -> None:
        self.put("api/app/cancel.py", "def cancel():\n    return None\n")
        self.assert_not_ready("uncommitted changes")

    def test_a_criterion_is_not_proven(self) -> None:
        self.put("api/tests/test_cancel.py", TESTS.replace("AC-2", "AC-1"))
        self.commit("retag")
        self.save_gates()
        report = self.assert_not_ready("SPEC-001 AC-2: no test is tagged")
        self.assertIn(
            "| AC-2 | Cancelling twice changes nothing the second time. | | **not proven** |", report
        )


class Attention(ReportCase):
    def test_nothing_to_flag_in_an_ordinary_change(self) -> None:
        _, report = self.build_report()
        section = report.split("## For the CTO's attention")[1].split("##")[0]
        self.assertIn("Specs or review records changed", section)  # the spec itself is in the change
        self.assertNotIn("tooling", section)
        self.assertNotIn("silenced", section)

    def test_words_quoted_in_a_document_are_not_a_silenced_check(self) -> None:
        self.put("docs/specs/reviews/note.md", "The guard asks before a `# no" + "qa` is added.\n")
        self.put("docs/notes.txt", "x = 1  # no" + "qa\n")
        self.commit("documents quoting the words")
        self.save_gates()
        _, report = self.build_report()
        self.assertNotIn("silenced", report.split("## For the CTO's attention")[1].split("##")[0])

    def test_tooling_change_silenced_check_and_removed_test_are_listed(self) -> None:
        self.put("devtool_kit/gates.toml", "# changed\n")
        self.put("api/app/cancel.py", "def cancel():\n    return True  # no" + "qa\n")
        (self.repo / "api" / "tests" / "test_old.py").unlink()
        self.commit("risky")
        self.save_gates()
        _, report = self.build_report()
        self.assertIn("Development tooling changed: `devtool_kit/gates.toml`", report)
        self.assertIn("this change adds a lint suppression", report)
        self.assertIn("Tests removed: `test_old_behaviour`", report)


class Saving(ReportCase):
    def test_a_report_without_a_verdict_is_not_saved(self) -> None:
        (self.repo / ".devtool_kit" / "reviews" / "task-reviewer.md").unlink()
        self.assertEqual(1, self.save_review("task-reviewer", "Looks fine to me."))
        self.assertFalse((self.repo / ".devtool_kit" / "reviews" / "task-reviewer.md").exists())


class Blocked(ReportCase):
    def test_blocked_report(self) -> None:
        history = self.root / "history.json"
        history.write_text(
            json.dumps(
                [
                    {
                        "round": 1,
                        "agent": "same",
                        "failed": "gate 7 Tests (api)",
                        "change": "fixed the query",
                    },
                    {
                        "round": 5,
                        "agent": "fresh",
                        "failed": "payments-reviewer: MUST FIX",
                        "change": "added a state check",
                    },
                ]
            ),
            encoding="utf-8",
        )
        output = io.StringIO()
        with redirect_stdout(output):
            code = pr_report.main(
                [
                    "blocked",
                    "--spec",
                    str(self.spec),
                    "--task",
                    "Task 3: refund on cancel",
                    "--history",
                    str(history),
                ],
                root=self.repo,
            )
        report = output.getvalue()
        self.assertEqual(0, code)
        self.assertIn("# BLOCKED: SPEC-001, Task 3: refund on cancel", report)
        self.assertIn("did not pass after 2 round(s)", report)
        self.assertIn("branch `feature/cancel`", report)
        self.assertIn("payments-reviewer: MUST FIX", report)
        self.assertTrue(list((self.repo / ".devtool_kit" / "blocked").glob("*.md")))
        self.assertIn("Blocked tasks: 1", status.status(self.repo))


class Status(ReportCase):
    def test_status_summarises_the_repository(self) -> None:
        self.write(build(spec_id="SPEC-002"), name="SPEC-002-second.md")
        text = status.status(self.repo)
        self.assertIn("Branch: feature/cancel", text)
        self.assertIn("Specs: 1 approved, 1 in draft", text)
        self.assertIn("draft: SPEC-002 Cancel an order (standard)", text)
        self.assertIn("Last gate run: full set, PASS, on this commit", text)


if __name__ == "__main__":
    unittest.main()
