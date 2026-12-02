"""Tests for merge_pr.py.

GitHub is replaced by a small stand-in program, so no real pull request is
read or merged by the tests.

Run from the repository root:
    python3.12 devtool_kit/run_unittests.py
"""

from __future__ import annotations

import io
import json
import shutil
import stat
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from typing import Any

KIT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(KIT))

import merge_pr

READY = "# SPEC-001: x\n\n**Status: READY FOR THE CTO**\n"


def run(name: str, conclusion: str = "SUCCESS", status: str = "COMPLETED") -> dict[str, str]:
    return {"__typename": "CheckRun", "name": name, "status": status, "conclusion": conclusion}


def pull_request(**changes: Any) -> dict[str, Any]:
    pr: dict[str, Any] = {
        "number": 12,
        "title": "SPEC-001: API health endpoint",
        "state": "OPEN",
        "isDraft": False,
        "baseRefName": "main",
        "headRefName": "feature/spec-001-api-health",
        "headRefOid": "abc123def4567890",
        "mergeable": "MERGEABLE",
        "body": READY,
        "statusCheckRollup": [run("Quality gates"), run("CI passed")],
    }
    pr.update(changes)
    return pr


class Conditions(unittest.TestCase):
    def test_everything_in_order_may_be_merged(self) -> None:
        self.assertEqual([], merge_pr.problems(pull_request()))

    def assert_refused(self, expected: str, **changes: Any) -> None:
        found = merge_pr.problems(pull_request(**changes))
        self.assertTrue(any(expected in reason for reason in found), found)

    def test_closed_draft_or_wrong_target(self) -> None:
        self.assert_refused("merged, not open", state="MERGED")
        self.assert_refused("closed, not open", state="CLOSED")
        self.assert_refused("is a draft", isDraft=True)
        self.assert_refused("not main", baseRefName="develop")

    def test_conflict_or_not_yet_known(self) -> None:
        self.assert_refused("conflicts with main", mergeable="CONFLICTING")
        self.assert_refused("not yet confirmed", mergeable="UNKNOWN")

    def test_pipeline_failed(self) -> None:
        checks = [run("Quality gates", "FAILURE"), run("CI passed", "FAILURE")]
        self.assert_refused('"CI passed" failed', statusCheckRollup=checks)

    def test_pipeline_still_running(self) -> None:
        checks = [run("Quality gates", "", "IN_PROGRESS"), run("CI passed", "", "QUEUED")]
        self.assert_refused('"CI passed" is still running', statusCheckRollup=checks)

    def test_pipeline_never_ran(self) -> None:
        self.assert_refused("has not run on the latest commit", statusCheckRollup=[])
        self.assert_refused("has not run on the latest commit", statusCheckRollup=None)
        self.assert_refused("has not run on the latest commit", statusCheckRollup=[run("Quality gates")])

    def test_cancelled_or_timed_out_is_a_failure(self) -> None:
        for conclusion in ("CANCELLED", "TIMED_OUT", "ACTION_REQUIRED", "STALE", ""):
            self.assert_refused('"CI passed" failed', statusCheckRollup=[run("CI passed", conclusion)])

    def test_another_failing_check_also_refuses(self) -> None:
        checks = [run("CI passed"), run("Some other check", "FAILURE")]
        self.assert_refused('"Some other check" failed', statusCheckRollup=checks)

    def test_a_commit_status_is_read_too(self) -> None:
        checks = [
            run("CI passed"),
            {"__typename": "StatusContext", "context": "deploy/preview", "state": "FAILURE"},
        ]
        self.assert_refused('"deploy/preview" failed', statusCheckRollup=checks)
        checks[1]["state"] = "SUCCESS"
        self.assertEqual([], merge_pr.problems(pull_request(statusCheckRollup=checks)))

    def test_report_missing_or_not_ready(self) -> None:
        self.assert_refused("does not carry the loop's pull request report", body="Please merge.")
        self.assert_refused("does not say READY", body="# x\n\n**Status: NOT READY**\n")
        self.assert_refused("does not carry", body=None)

    def test_every_problem_is_listed_not_only_the_first(self) -> None:
        found = merge_pr.problems(pull_request(isDraft=True, mergeable="CONFLICTING", body=""))
        self.assertEqual(3, len(found))


# A stand-in for the gh tool: answers "pr view" from a file and records "pr merge".
STAND_IN = """#!{python}
import sys
args = sys.argv[1:]
open("{log}", "a").write(" ".join(args) + "\\n")
if args[:2] == ["pr", "view"]:
    sys.stdout.write(open("{answer}").read())
    sys.exit({view_code})
if args[:2] == ["pr", "merge"]:
    sys.stderr.write("{merge_error}")
    sys.exit({merge_code})
sys.exit(2)
"""


class CommandLine(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root)
        self.log = self.root / "calls.log"

    def stand_in(
        self, pr: dict[str, Any], *, view_code: int = 0, merge_code: int = 0, merge_error: str = ""
    ) -> str:
        answer = self.root / "answer.json"
        answer.write_text(json.dumps(pr), encoding="utf-8")
        path = self.root / "fake-gh"
        path.write_text(
            STAND_IN.format(
                python=sys.executable,
                log=self.log,
                answer=answer,
                view_code=view_code,
                merge_code=merge_code,
                merge_error=merge_error,
            ),
            encoding="utf-8",
        )
        path.chmod(path.stat().st_mode | stat.S_IXUSR)
        return str(path)

    def run_main(self, executable: str, *arguments: str) -> tuple[int, str]:
        output = io.StringIO()
        with redirect_stdout(output):
            code = merge_pr.main(["--gh-executable", executable, *arguments], root=self.root)
        return code, output.getvalue()

    def calls(self) -> list[str]:
        return self.log.read_text(encoding="utf-8").splitlines() if self.log.is_file() else []

    def test_check_reports_and_never_merges(self) -> None:
        code, output = self.run_main(self.stand_in(pull_request()), "check", "12")
        self.assertEqual(0, code)
        self.assertIn("MAY BE MERGED", output)
        self.assertEqual(1, len(self.calls()))
        self.assertTrue(self.calls()[0].startswith("pr view 12"))

    def test_merge_merges_the_exact_commit_that_was_checked(self) -> None:
        code, output = self.run_main(self.stand_in(pull_request()), "merge", "12")
        self.assertEqual(0, code, output)
        self.assertIn("MERGED  pull request 12", output)
        merge_call = self.calls()[1]
        self.assertTrue(merge_call.startswith("pr merge 12"))
        self.assertIn("--match-head-commit abc123def4567890", merge_call)

    def test_merge_is_refused_when_the_pipeline_failed(self) -> None:
        pr = pull_request(statusCheckRollup=[run("CI passed", "FAILURE")])
        code, output = self.run_main(self.stand_in(pr), "merge", "12")
        self.assertEqual(1, code)
        self.assertIn("MAY NOT BE MERGED", output)
        self.assertEqual(1, len(self.calls()), "nothing but the view may have been called")

    def test_check_exits_one_when_it_may_not_be_merged(self) -> None:
        code, _ = self.run_main(self.stand_in(pull_request(isDraft=True)), "check", "12")
        self.assertEqual(1, code)

    def test_github_refusing_the_merge_is_reported_as_failure(self) -> None:
        executable = self.stand_in(pull_request(), merge_code=1, merge_error="Head commit has changed")
        code, output = self.run_main(executable, "merge", "12")
        self.assertEqual(1, code)
        self.assertIn("FAILED  Head commit has changed", output)
        self.assertNotIn("MERGED  pull request", output)

    def test_github_unreachable_is_a_failure_not_a_pass(self) -> None:
        code, output = self.run_main(self.stand_in(pull_request(), view_code=1), "check", "12")
        self.assertEqual(1, code)
        self.assertIn("FAILED", output)

    def test_tool_not_installed(self) -> None:
        code, output = self.run_main("no-such-gh-tool-xyz", "check", "12")
        self.assertEqual(1, code)
        self.assertIn("not installed", output)


if __name__ == "__main__":
    unittest.main()
