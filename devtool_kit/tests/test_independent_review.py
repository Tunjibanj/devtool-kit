"""Tests for review_records.py and independent_review.py.

The second model is replaced by a small stand-in program, so that no real
review is requested by the tests.

Run from the repository root:
    python3.12 devtool_kit/run_unittests.py
"""

from __future__ import annotations

import io
import stat
import subprocess
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path

KIT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(KIT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_check_spec import SpecCase, build

import independent_review
import review_records

GOOD_REPORT = "INDEPENDENT REVIEW: the spec\nVerdict: NO MUST-FIX FINDINGS\n\nMust fix\nNone\n"

# A stand-in for the second model's command-line tool. It checks that it was
# asked for a read-only run, saves the prompt it was given, and answers
# according to the MODE line in its own file.
STAND_IN = """#!{python}
import sys, time
MODE = "{mode}"
args = sys.argv[1:]
prompt = sys.stdin.read()
open("{prompt_copy}", "w").write(" ".join(args) + "\\n" + prompt)
if MODE == "slow":
    time.sleep(10)
if MODE == "crash":
    sys.stderr.write("usage limit reached\\n")
    sys.exit(2)
answer = args[args.index("-o") + 1]
if MODE == "good":
    open(answer, "w").write({report!r})
elif MODE == "empty":
    open(answer, "w").write("")
elif MODE == "chatter":
    open(answer, "w").write("I could not find the file you mentioned.")
"""


class ReviewCase(SpecCase):
    def stand_in(self, mode: str) -> str:
        path = self.root / f"fake-codex-{mode}"
        self.prompt_copy = self.root / "prompt.txt"
        path.write_text(
            STAND_IN.format(
                python=sys.executable, mode=mode, prompt_copy=self.prompt_copy, report=GOOD_REPORT
            ),
            encoding="utf-8",
        )
        path.chmod(path.stat().st_mode | stat.S_IXUSR)
        return str(path)

    def run_main(self, *arguments: str) -> tuple[int, str]:
        output = io.StringIO()
        with redirect_stdout(output):
            code = independent_review.main(list(arguments), root=self.root)
        return code, output.getvalue()


class Records(SpecCase):
    def test_record_is_tied_to_the_current_text(self) -> None:
        path = self.write(build())
        review_records.add(path, reviewer="spec-reviewer", outcome="ready", report="fine")
        self.assertEqual("ready", review_records.latest(path, "spec-reviewer")["outcome"])  # type: ignore[index]

        path.write_text(path.read_text(encoding="utf-8").replace("frees", "holds"), encoding="utf-8")
        self.assertIsNone(review_records.latest(path, "spec-reviewer"))
        self.assertEqual(1, len(review_records.load(path)))

    def test_the_latest_review_of_the_same_text_wins(self) -> None:
        path = self.write(build())
        review_records.add(path, reviewer="spec-reviewer", outcome="not ready", report="a")
        review_records.add(path, reviewer="spec-reviewer", outcome="ready", report="b")
        self.assertEqual("ready", review_records.latest(path, "spec-reviewer")["outcome"])  # type: ignore[index]

    def test_approving_does_not_invalidate_the_records(self) -> None:
        path = self.write(build())
        review_records.add(path, reviewer="spec-reviewer", outcome="ready", report="fine")
        text = path.read_text(encoding="utf-8").replace("status: draft", "status: approved")
        path.write_text(text.replace("approved_by: ", "approved_by: CTO"), encoding="utf-8")
        self.assertIsNotNone(review_records.latest(path, "spec-reviewer"))

    def test_unknown_reviewer_or_outcome_is_refused(self) -> None:
        path = self.write(build())
        with self.assertRaises(review_records.RecordError):
            review_records.add(path, reviewer="someone", outcome="ready", report="")
        with self.assertRaises(review_records.RecordError):
            review_records.add(path, reviewer="spec-reviewer", outcome="done", report="")

    def test_outcome_is_read_from_the_report(self) -> None:
        ready = "SPEC REVIEW: x\nVerdict: READY FOR THE CTO\n"
        not_ready = "SPEC REVIEW: x\n    Verdict: NOT READY\n"
        self.assertEqual("ready", review_records.outcome_from_report(ready))
        self.assertEqual("not ready", review_records.outcome_from_report(not_ready))
        with self.assertRaises(review_records.RecordError):
            review_records.outcome_from_report("Looks good to me!")

    def test_command_line_records_a_report(self) -> None:
        path = self.write(build())
        report = self.root / "report.txt"
        report.write_text("SPEC REVIEW: x\nVerdict: NOT READY\n\nMust fix\n- ...\n", encoding="utf-8")
        output = io.StringIO()
        with redirect_stdout(output):
            code = review_records.main(["add", str(path), "--report-file", str(report)])
        self.assertEqual(0, code)
        self.assertIn("RECORDED  spec-reviewer: not ready", output.getvalue())
        self.assertEqual("not ready", review_records.latest(path, "spec-reviewer")["outcome"])  # type: ignore[index]

    def test_report_without_a_verdict_is_not_recorded(self) -> None:
        path = self.write(build())
        report = self.root / "report.txt"
        report.write_text("All good.", encoding="utf-8")
        with redirect_stdout(io.StringIO()):
            code = review_records.main(["add", str(path), "--report-file", str(report)])
        self.assertEqual(1, code)
        self.assertEqual([], review_records.load(path))


class SpecReview(ReviewCase):
    def test_done_review_is_recorded_as_done(self) -> None:
        path = self.write(build())
        code, output = self.run_main("--codex-executable", self.stand_in("good"), "spec", str(path))
        self.assertEqual(0, code, output)
        self.assertIn("INDEPENDENT REVIEW DONE", output)
        record = review_records.latest(path, "independent")
        self.assertEqual("done", record["outcome"])  # type: ignore[index]
        self.assertIn("NO MUST-FIX FINDINGS", record["report"])  # type: ignore[index]

    def test_the_run_is_read_only_and_the_spec_is_in_the_prompt(self) -> None:
        path = self.write(build())
        self.run_main("--codex-executable", self.stand_in("good"), "spec", str(path))
        sent = self.prompt_copy.read_text(encoding="utf-8")
        self.assertIn("--sandbox read-only", sent)
        self.assertIn("A cancelled order frees the time slot.", sent)
        self.assertIn("defensive review of our own work", sent)

    def assert_not_done(self, mode: str, reason: str, *extra: str) -> None:
        path = self.write(build())
        code, output = self.run_main(*extra, "--codex-executable", self.stand_in(mode), "spec", str(path))
        self.assertEqual(3, code, output)
        self.assertIn("INDEPENDENT REVIEW NOT DONE", output)
        self.assertIn(reason, output)
        record = review_records.latest(path, "independent")
        self.assertEqual("not done", record["outcome"])  # type: ignore[index]

    def test_tool_failure_is_recorded_as_not_done(self) -> None:
        self.assert_not_done("crash", "usage limit reached")

    def test_empty_answer_is_not_done(self) -> None:
        self.assert_not_done("empty", "empty answer")

    def test_answer_without_a_verdict_is_not_done(self) -> None:
        self.assert_not_done("chatter", "no verdict line")

    def test_timeout_is_not_done(self) -> None:
        self.assert_not_done("slow", "no answer within 1 seconds", "--timeout", "1")

    def test_tool_not_installed_is_not_done(self) -> None:
        path = self.write(build())
        code, output = self.run_main("--codex-executable", "no-such-tool-xyz", "spec", str(path))
        self.assertEqual(3, code)
        self.assertIn("not installed", output)

    def test_not_a_spec_file_is_an_error(self) -> None:
        code, output = self.run_main("spec", str(self.specs / "TEMPLATE.md"))
        self.assertEqual(1, code)
        self.assertIn("not a spec file", output)


class ChangeReview(ReviewCase):
    def setUp(self) -> None:
        super().setUp()

        def git(*arguments: str) -> None:
            subprocess.run(
                ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *arguments],
                cwd=self.root,
                check=True,
                capture_output=True,
            )

        git("init", "-q", "-b", "main")
        (self.root / "a.py").write_text("x = 1\n", encoding="utf-8")
        git("add", "a.py")
        git("commit", "-q", "-m", "first")
        git("checkout", "-q", "-b", "feature")
        self.git = git

    def test_change_review_is_saved(self) -> None:
        (self.root / "a.py").write_text("x = 2  # changed here\n", encoding="utf-8")
        self.git("commit", "-q", "-am", "second")
        code, output = self.run_main("--codex-executable", self.stand_in("good"), "change", "--base", "main")
        self.assertEqual(0, code, output)
        saved = self.root / ".devtool_kit" / "reviews" / "independent-change-review.md"
        self.assertIn("NO MUST-FIX FINDINGS", saved.read_text(encoding="utf-8"))
        self.assertIn("changed here", self.prompt_copy.read_text(encoding="utf-8"))

    def test_unavailable_tool_leaves_a_not_done_note(self) -> None:
        (self.root / "a.py").write_text("x = 2\n", encoding="utf-8")
        self.git("commit", "-q", "-am", "second")
        code, _ = self.run_main("--codex-executable", self.stand_in("crash"), "change", "--base", "main")
        self.assertEqual(3, code)
        saved = self.root / ".devtool_kit" / "reviews" / "independent-change-review.md"
        self.assertIn("INDEPENDENT REVIEW NOT DONE", saved.read_text(encoding="utf-8"))

    def test_no_change_is_an_error(self) -> None:
        code, output = self.run_main("--codex-executable", self.stand_in("good"), "change", "--base", "main")
        self.assertEqual(1, code)
        self.assertIn("there is no change", output)


if __name__ == "__main__":
    unittest.main()
