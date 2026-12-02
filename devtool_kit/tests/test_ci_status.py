"""Tests for ci_status.py.

GitHub is replaced by a small stand-in program that gives a prepared answer
each time it is asked, so no real pipeline is read by the tests.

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

import ci_status

RUN_URL = "https://github.com/o/r/actions/runs/777/job/1"


def check(name: str, conclusion: str = "SUCCESS", status: str = "COMPLETED") -> dict[str, str]:
    return {"name": name, "status": status, "conclusion": conclusion, "detailsUrl": RUN_URL}


def pull_request(*checks: dict[str, str]) -> dict[str, Any]:
    return {
        "number": 12,
        "headRefName": "feature/x",
        "headRefOid": "abc123def4567890",
        "statusCheckRollup": list(checks),
    }


PASSING = pull_request(check("Quality gates"), check("CI passed"))
FAILING = pull_request(check("Quality gates", "FAILURE"), check("CI passed", "FAILURE"))
STARTING = pull_request()
RUNNING = pull_request(check("Quality gates", "", "IN_PROGRESS"), check("CI passed", "", "QUEUED"))

LOG = "\n".join(
    f"Quality gates\tRun the ten gates\t2026-11-27T09:57:23.57803{i}Z {text}"
    for i, text in enumerate(
        [
            "GATES (full)  parts: api, devtool_kit",
            "",
            " 1  Formatting and lint    api          PASS",
            " 7  Tests                  devtool_kit  FAIL   exit code 1",
            " 8  Coverage at least 80%  devtool_kit  FAIL   exit code 1",
            "",
            "RESULT: FAIL (2 of 15 checks failed)",
            "",
            "--- 7 Tests (devtool_kit) ---",
            "$ python3.12 devtool_kit/run_unittests.py",
            "ImportError: Start directory is not importable: '/tmp/x/tests'",
            "\x1b[31mFAILED (errors=1)\x1b[0m",
            "",
            "--- 8 Coverage at least 80% (devtool_kit) ---",
            "$ uvx coverage run",
            "FAILED (errors=1)",
            "##[error]Process completed with exit code 1.",
        ]
    )
)
INSTALL_LOG = "\n".join(
    f"Quality gates\tInstall the scanners, verified by checksum\t2026-11-27T09:57:2{i}.0000000Z {text}"
    for i, text in enumerate(["curl: (22) The requested URL returned error: 404", "##[error]exit code 22"])
)


class State(unittest.TestCase):
    def test_states(self) -> None:
        self.assertEqual(ci_status.PASSED, ci_status.state_of(PASSING)[0])
        self.assertEqual(ci_status.FAILED, ci_status.state_of(FAILING)[0])
        self.assertEqual(ci_status.RUNNING, ci_status.state_of(STARTING)[0])
        self.assertEqual(ci_status.RUNNING, ci_status.state_of(RUNNING)[0])

    def test_gates_failed_but_summary_check_not_yet_reported_is_still_running(self) -> None:
        pr = pull_request(check("Quality gates", "FAILURE"), check("CI passed", "", "QUEUED"))
        self.assertEqual(ci_status.RUNNING, ci_status.state_of(pr)[0])

    def test_another_failed_check_makes_it_failed(self) -> None:
        pr = pull_request(check("CI passed"), check("Other", "FAILURE"))
        state, failed = ci_status.state_of(pr)
        self.assertEqual((ci_status.FAILED, ["Other"]), (state, failed))

    def test_run_id_is_read_from_the_failed_check(self) -> None:
        self.assertEqual("777", ci_status.run_id(FAILING))
        self.assertIsNone(ci_status.run_id(PASSING))


class Summary(unittest.TestCase):
    def test_summary_names_the_failed_gates_and_shows_their_output(self) -> None:
        summary = ci_status.summarise(LOG, FAILING)
        self.assertIn("# Pipeline failure: pull request 12", summary)
        self.assertIn("- 7  Tests                  devtool_kit  FAIL   exit code 1", summary)
        self.assertNotIn("- 1  Formatting and lint", summary)
        self.assertIn("RESULT: FAIL (2 of 15 checks failed)", summary)
        self.assertIn("## Gate 7: Tests (devtool_kit)", summary)
        self.assertIn("ImportError: Start directory is not importable", summary)
        self.assertIn("## Gate 8: Coverage at least 80% (devtool_kit)", summary)

    def test_timestamps_and_colour_codes_are_removed(self) -> None:
        summary = ci_status.summarise(LOG, FAILING)
        self.assertNotIn("2026-11-27T", summary)
        self.assertNotIn("\x1b[", summary)
        self.assertNotIn("##[error]", summary)

    def test_failure_before_the_gates_shows_the_failed_step(self) -> None:
        summary = ci_status.summarise(INSTALL_LOG, FAILING)
        self.assertIn("## Step that failed: Install the scanners, verified by checksum", summary)
        self.assertIn("returned error: 404", summary)

    def test_long_output_is_cut_to_its_end(self) -> None:
        body = "\n".join(
            f"Quality gates\tRun the ten gates\t2026-11-27T09:00:00.0Z line {i}" for i in range(400)
        )
        log = "Quality gates\tRun the ten gates\t2026-11-27T09:00:00.0Z --- 7 Tests (api) ---\n" + body
        summary = ci_status.summarise(log, FAILING)
        self.assertIn("earlier lines not shown", summary)
        self.assertIn("line 399", summary)
        self.assertNotIn("line 10\n", summary)


# A stand-in for gh. Each "pr view" gives the next prepared answer (the last
# one repeats); "run view" gives the prepared log.
STAND_IN = """#!{python}
import sys, pathlib
args = sys.argv[1:]
folder = pathlib.Path("{folder}")
if args[:2] == ["pr", "view"]:
    counter = folder / "count"
    n = int(counter.read_text()) if counter.exists() else 0
    counter.write_text(str(n + 1))
    answers = sorted(folder.glob("answer-*.json"))
    sys.stdout.write(answers[min(n, len(answers) - 1)].read_text())
    sys.exit({view_code})
if args[:2] == ["run", "view"]:
    (folder / "run-args").write_text(" ".join(args))
    sys.stdout.write((folder / "log.txt").read_text())
    sys.exit(0)
sys.exit(2)
"""


class CommandLine(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root)
        self.folder = self.root / "gh"
        self.folder.mkdir()
        self.slept = 0

    def stand_in(self, *answers: dict[str, Any], log: str = LOG, view_code: int = 0) -> str:
        for index, answer in enumerate(answers):
            (self.folder / f"answer-{index}.json").write_text(json.dumps(answer), encoding="utf-8")
        (self.folder / "log.txt").write_text(log, encoding="utf-8")
        path = self.root / "fake-gh"
        path.write_text(
            STAND_IN.format(python=sys.executable, folder=self.folder, view_code=view_code), encoding="utf-8"
        )
        path.chmod(path.stat().st_mode | stat.S_IXUSR)
        return str(path)

    def no_sleep(self, _seconds: float) -> None:
        self.slept += 1

    def run_main(self, executable: str, *arguments: str) -> tuple[int, str]:
        output = io.StringIO()
        with redirect_stdout(output):
            code = ci_status.main(
                ["--gh-executable", executable, *arguments], root=self.root, sleep=self.no_sleep
            )
        return code, output.getvalue()

    def test_wait_keeps_asking_until_the_pipeline_passes(self) -> None:
        code, output = self.run_main(self.stand_in(STARTING, RUNNING, RUNNING, PASSING), "wait", "12")
        self.assertEqual(0, code)
        self.assertIn("PIPELINE PASSED  pull request 12 at abc123def4", output)
        self.assertEqual(3, self.slept)

    def test_wait_reports_a_failure(self) -> None:
        code, output = self.run_main(self.stand_in(RUNNING, FAILING), "wait", "12")
        self.assertEqual(1, code)
        self.assertIn("PIPELINE FAILED", output)
        self.assertIn("CI passed", output)

    def test_wait_gives_up_after_the_time_allowed(self) -> None:
        code, output = self.run_main(self.stand_in(RUNNING), "wait", "12", "--timeout", "0")
        self.assertEqual(2, code)
        self.assertIn("PIPELINE NOT FINISHED", output)

    def test_github_unreachable_is_its_own_result(self) -> None:
        code, output = self.run_main(self.stand_in(PASSING, view_code=1), "wait", "12")
        self.assertEqual(3, code)
        self.assertIn("FAILED", output)

    def test_failures_reads_the_failed_run_and_saves_the_summary(self) -> None:
        code, output = self.run_main(self.stand_in(FAILING), "failures", "12")
        self.assertEqual(0, code)
        self.assertIn("## Gate 7: Tests (devtool_kit)", output)
        self.assertEqual("run view 777 --log-failed", (self.folder / "run-args").read_text())
        saved = self.root / ".devtool_kit" / "ci" / "failure-abc123def4.md"
        self.assertIn("ImportError", saved.read_text(encoding="utf-8"))

    def test_failures_with_nothing_failed(self) -> None:
        code, output = self.run_main(self.stand_in(PASSING), "failures", "12")
        self.assertEqual(1, code)
        self.assertIn("NO FAILED RUN", output)


if __name__ == "__main__":
    unittest.main()
