"""Tests for SPEC-004: the development loop matches its effort to the spec's
size, with a model for each role; and the pull request report asks a Mini
change for fewer reviewers.

The two loop scripts are run by the workflow runtime, not by Python, so their
tests read the scripts' text.

Run from the repository root:
    python3.12 devtool_kit/run_unittests.py
"""

from __future__ import annotations

import io
import re
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

KIT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(KIT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from repo_files import repo_file
from test_pr_report import NO_RULES, PASS_REPORT, ROUTING, ReportCase

import pr_report

DEV_LOOP = repo_file(".claude/workflows/dev-loop.js")
CI_FIX_LOOP = repo_file(".claude/workflows/ci-fix-loop.js")
MODELS = "const MODELS = { plan: 'opus', build: 'sonnet', fix: 'sonnet', fixFromRoundFour: 'opus', routine: 'haiku' }"
FIX_MODEL = "const fixModel = round => (round > SAME_APPROACH_ROUNDS ? MODELS.fixFromRoundFour : MODELS.fix)"
SIZE_CONDITION = re.compile(r"\b(effort\.|size\b|SIZES\b|EFFORT\b)")
MUST_FIX = "REVIEW (x): SPEC-001, whole change\nVerdict: MUST FIX\n\nMust fix\n- something\n"


def lines_of(path: Path) -> list[str]:
    return path.read_text(encoding="utf-8").split("\n")


def line_with(lines: list[str], needle: str) -> int:
    # A line that is only a comment does nothing, so it never counts.
    found = [
        number for number, line in enumerate(lines) if needle in line and not line.lstrip().startswith("//")
    ]
    if len(found) != 1:
        raise AssertionError(f"expected exactly one line with {needle!r}, found {len(found)}")
    return found[0]


def indent(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def conditions_around(lines: list[str], number: int) -> list[str]:
    """The `if` and `else` lines whose blocks enclose this line, innermost first."""
    found = []
    depth = indent(lines[number])
    for earlier in range(number - 1, -1, -1):
        line = lines[earlier]
        if not line.strip() or indent(line) >= depth:
            continue
        depth = indent(line)
        if re.match(r"\s*(if \(|\} else)", line):
            found.append(line.strip())
        if re.match(r"\s*\} else", line):
            # An else branch is under the condition of its own `if`, a few lines up.
            opener = next(
                n
                for n in range(earlier - 1, -1, -1)
                if indent(lines[n]) == depth and re.match(r"\s*if \(", lines[n])
            )
            found.append(lines[opener].strip())
        if depth == 0:
            break
    return found


def under_size_condition(lines: list[str], needle: str) -> bool:
    return any(SIZE_CONDITION.search(line) for line in conditions_around(lines, line_with(lines, needle)))


def size_guarded_exits(lines: list[str]) -> list[str]:
    """Each `continue`, `break` or `return` that a condition on the size decides.

    A step can be skipped without sitting inside an `if`: by leaving the round
    early. So every such exit is listed, and each test names the ones allowed.
    """
    exits = []
    for number, line in enumerate(lines):
        if line.lstrip().startswith("//") or not re.search(r"\b(continue|break|return)\b", line):
            continue
        guards = [line.strip(), *conditions_around(lines, number)]
        if re.match(r"\s*if \(", line) or len(guards) > 1:
            deciding = [
                guard
                for guard in guards
                if guard.startswith(("if (", "} else")) and SIZE_CONDITION.search(guard)
            ]
            if deciding:
                word = re.search(r"\b(continue|break|return)\b", line)
                exits.append(f"{deciding[0]} -> {word.group(1) if word else ''}")
    return exits


def agent_calls(lines: list[str]) -> list[str]:
    """The text of each agent step: from `agent(` to the end of its options."""
    calls = []
    for number, line in enumerate(lines):
        if re.search(r"\bawait agent\(|^\s+agent\($", line):
            end = next(n for n in range(number, len(lines)) if "schema:" in lines[n])
            calls.append("\n".join(lines[number : end + 3]))
    return calls


class Models(unittest.TestCase):
    def test_each_reviewer_agent_names_its_model(self) -> None:
        # example: SPEC-004 AC-1 (docs/examples/specs)
        expected = {
            "spec-reviewer": "opus",
            "security-reviewer": "opus",
            "payments-reviewer": "opus",
            "task-reviewer": "sonnet",
            "test-reviewer": "sonnet",
        }
        for name, model in expected.items():
            text = repo_file(f".claude/agents/{name}.md").read_text(encoding="utf-8")
            header = text.split("---")[1]
            self.assertEqual([f"model: {model}"], re.findall(r"(?m)^model:.*$", header), name)

    def test_loop_steps_take_their_model_from_one_table(self) -> None:
        # example: SPEC-004 AC-2 (docs/examples/specs)
        for path in (DEV_LOOP, CI_FIX_LOOP):
            text = path.read_text(encoding="utf-8")
            self.assertEqual(1, text.count("const MODELS ="), path.name)
            self.assertIn(MODELS, text, path.name)
            self.assertIn(FIX_MODEL, text, path.name)
            # Each role's own entry: the helper that runs one command is routine.
            self.assertIn("schema: RUN_SCHEMA, effort: 'low', model: MODELS.routine }", text, path.name)
            calls = agent_calls(lines_of(path))
            self.assertGreaterEqual(len(calls), 3, path.name)
            for call in calls:
                self.assertRegex(call, r"agentType: name|model: (MODELS\.|fixModel\(|round === 0)", path.name)
            # No model is written anywhere but in the table.
            outside = text.replace(MODELS, "")
            self.assertNotRegex(outside, r"model: '(opus|sonnet|haiku|fable)'", path.name)

        loop = DEV_LOOP.read_text(encoding="utf-8")
        self.assertIn("schema: PLAN_SCHEMA, model: MODELS.plan }", loop)
        # A task: the first build takes build, rounds one to three fix, round four on the heavy entry.
        self.assertEqual(1, loop.count("model: round === 0 ? MODELS.build : fixModel(round),"))
        # The whole change has no first build: every round there is a fix round.
        self.assertEqual(1, loop.count("      model: fixModel(round),"))
        # The pipeline fix loop numbers its rounds from one.
        fixes = CI_FIX_LOOP.read_text(encoding="utf-8")
        self.assertIn("const number = round + 1", fixes)
        self.assertEqual(1, fixes.count("    model: fixModel(number),"))
        for text in (loop, fixes):
            self.assertIn("const SAME_APPROACH_ROUNDS = 3", text)


class Scripts(unittest.TestCase):
    def test_both_loop_scripts_are_valid_javascript(self) -> None:
        # The other tests read the scripts as text; this one makes sure they would load at all.
        for path in (DEV_LOOP, CI_FIX_LOOP):
            body = path.read_text(encoding="utf-8").replace("export const meta", "const meta", 1)
            wrapped = (
                f"(async (args, agent, parallel, pipeline, phase, log, workflow, budget) => {{\n{body}\n}})\n"
            )
            with tempfile.TemporaryDirectory() as folder:
                script = Path(folder) / path.name
                script.write_text(wrapped, encoding="utf-8")
                result = subprocess.run(
                    ["node", "--check", str(script)], capture_output=True, text=True, check=False
                )
            self.assertEqual(0, result.returncode, f"{path.name}: {result.stderr}")


class Effort(unittest.TestCase):
    def setUp(self) -> None:
        self.lines = lines_of(DEV_LOOP)
        self.text = "\n".join(self.lines)

    def test_loop_effort_table_has_the_three_sizes(self) -> None:
        # example: SPEC-004 AC-3 (docs/examples/specs)
        table = self.text[
            self.text.index("const EFFORT = {") : self.text.index(
                "\n}\n", self.text.index("const EFFORT = {")
            )
        ]
        self.assertEqual(
            [
                "  mini: { plan: false, reviewAfterTask: false, finalReviewers: 'routed' },",
                "  standard: { plan: true, reviewAfterTask: false, finalReviewers: 'all' },",
                "  full: { plan: true, reviewAfterTask: true, finalReviewers: 'all' },",
            ],
            table.split("\n")[1:],
        )
        # The loop acts on the table: planning and the reviewers after a task run only under its entries.
        planning = conditions_around(self.lines, line_with(self.lines, "label: 'split the spec into tasks'"))
        self.assertIn("if (effort.plan && (!tasks || !tasks.length)) {", planning)
        after_task = conditions_around(
            self.lines, line_with(self.lines, "await reviewAll(reviewers, `task ${task.id}")
        )
        self.assertEqual("if (effort.reviewAfterTask) {", after_task[0])
        self.assertIn("  let finalReviewers = REVIEWERS", self.lines)
        self.assertIn(
            "const reviews = await reviewAll(finalReviewers, 'whole change', wholeDiff, 'Finish')", self.text
        )

    def test_loop_reads_the_size_and_stops_on_an_unknown_one(self) -> None:
        # example: SPEC-004 AC-4 (docs/examples/specs)
        for path, first_work, reading in (
            (DEV_LOOP, "phase('Plan')", "const size = preparedJob('size').value"),
            (CI_FIX_LOOP, "for (let round = 0;", "await run(`grep -m1 '^size:' ${spec}`"),
        ):
            lines = lines_of(path)
            read = line_with(lines, reading)
            stop = line_with(lines, "which is not mini, standard or full")
            self.assertIn("status: 'blocked'", lines[stop], path.name)
            self.assertLess(read, stop, path.name)
            self.assertLess(stop, line_with(lines, first_work), path.name)
        self.assertIn("const effort = Object.hasOwn(EFFORT, size) ? EFFORT[size] : null", self.text)
        self.assertIn("if (!effort) {", self.text)
        fixes = CI_FIX_LOOP.read_text(encoding="utf-8")
        self.assertIn("const SIZES = ['mini', 'standard', 'full']", fixes)
        self.assertIn("if (!SIZES.includes(size)) {", fixes)

    def test_gates_and_independent_review_do_not_depend_on_size(self) -> None:
        # example: SPEC-004 AC-5 (docs/examples/specs)
        for step in (
            "run_gates.py fast --changed-since ${startCommit}",
            "await run(`${PY}run_gates.py full --fresh`",
            "loop_step.py finish --id ${id} --spec ${spec} --base ${base}",
        ):
            self.assertFalse(under_size_condition(self.lines, step), step)
        # Nor can a size condition leave a round early, past a gate. The one exit a size
        # condition decides is a must-fix from the reviewers after a task, for a Full spec.
        self.assertEqual(["if (effort.reviewAfterTask) { -> continue"], size_guarded_exits(self.lines))
        self.assertEqual(
            ["if (!SIZES.includes(size)) { -> return"],
            size_guarded_exits(lines_of(CI_FIX_LOOP)),
        )

    def test_risky_area_check_runs_for_every_size(self) -> None:
        # example: SPEC-004 AC-6 (docs/examples/specs)
        call = "route_reviewers.py --changed-since ${startCommit} --spec ${spec}"
        stop = "entry.failed = 'the change touches a risky area, but the spec is not Full size'"
        self.assertFalse(under_size_condition(self.lines, call))
        self.assertFalse(under_size_condition(self.lines, stop))
        self.assertEqual(
            "if (routing.exit_code !== 0) {", conditions_around(self.lines, line_with(self.lines, stop))[0]
        )
        # It comes before the reviewers after a task, which do depend on the size.
        self.assertLess(line_with(self.lines, stop), line_with(self.lines, "if (effort.reviewAfterTask) {"))

    def test_mini_builds_one_task_without_planning(self) -> None:
        # example: SPEC-004 AC-7 (docs/examples/specs)
        start = line_with(self.lines, "if (!effort.plan) {")
        middle = line_with(self.lines, "  tasks = args.tasks")
        block = "\n".join(self.lines[start:middle])
        self.assertEqual(1, block.count("tasks = [{"))
        self.assertEqual(1, block.count("id: 'T1'"))
        self.assertIn("covering every acceptance criterion", block)
        self.assertNotIn("agent(", block)
        self.assertNotIn("args.tasks", block)
        # The caller's list is read only on the other branch, and planning only where the table says.
        self.assertEqual("} else {", conditions_around(self.lines, middle)[0])
        self.assertEqual(1, self.text.count("args.tasks"))
        self.assertEqual(1, self.text.count("label: 'split the spec into tasks'"))

    def test_mini_final_reviewers_come_from_the_routing(self) -> None:
        # example: SPEC-004 AC-8 (docs/examples/specs)
        # The routing is asked for only for a Mini spec: the flag is set from the table's entry.
        self.assertIn("  const routed = effort.finalReviewers === 'routed'", self.lines)
        self.assertIn("${routed ? ' --route' : ''}", self.text)
        call = line_with(self.lines, "const named = started.jobs.routing.value.split(',')")
        around = conditions_around(self.lines, call)
        self.assertEqual(["if (started.jobs.routing.exit_code === 0) {", "if (routed) {"], around[:2])
        self.assertIn("for (let round = 0; round <= MAX_FIX_ROUNDS && !ready; round++) {", self.lines)
        self.assertLess(
            line_with(self.lines, "for (let round = 0; round <= MAX_FIX_ROUNDS && !ready; round++) {"), call
        )
        self.assertLess(call, line_with(self.lines, "if (!ready) {"))
        # The same base as the report is given.
        self.assertIn("loop_step.py finish --id ${id} --spec ${spec} --base ${base}", self.text)
        # All four unless the routing answered; then the task reviewer and those it names.
        self.assertIn(
            "finalReviewers = REVIEWERS.filter(name => name === 'task-reviewer' || named.includes(name))",
            self.lines[call + 1],
        )


class FinalReview(unittest.TestCase):
    def test_loop_clears_the_reports_before_each_final_review(self) -> None:
        # example: SPEC-004 AC-16 (docs/examples/specs)
        for path, loop_start, reviewers in (
            (
                DEV_LOOP,
                "for (let round = 0; round <= MAX_FIX_ROUNDS && !ready; round++) {",
                "await reviewAll(finalReviewers,",
            ),
            (
                CI_FIX_LOOP,
                "for (let round = 0; round <= MAX_FIX_ROUNDS; round++) {",
                "const reviews = (await parallel(names.map(",
            ),
        ):
            lines = lines_of(path)
            # The clearing is the first job of the step that starts the final review (SPEC-005).
            step = line_with(lines, "loop_step.py start-review --id ${id}")
            clear = line_with(lines, "  if (started.jobs.clear.exit_code !== 0) {")
            self.assertLess(line_with(lines, loop_start), step, path.name)
            self.assertLess(step, clear, path.name)
            self.assertFalse(
                under_size_condition(lines, "  if (started.jobs.clear.exit_code !== 0) {"), path.name
            )
            # A failed clearing records the round as failed and moves on before any reviewer runs.
            closing = next(n for n in range(clear + 1, len(lines)) if lines[n] == "  }")
            block = lines[clear + 1 : closing]
            self.assertIn(
                "    entry.failed = 'the reports of the reviewers could not be cleared'", block, path.name
            )
            self.assertEqual("    continue", block[-1], path.name)
            self.assertTrue(any(".push(entry)" in line for line in block), path.name)
            self.assertLess(closing, line_with(lines, reviewers), path.name)
        # In the pipeline fix loop it comes after the gates have passed on the fix.
        fixes = lines_of(CI_FIX_LOOP)
        self.assertLess(
            line_with(fixes, "run_gates.py full`"), line_with(fixes, "loop_step.py start-review --id ${id}")
        )

    def test_pipeline_fix_loop_reviews_the_whole_change(self) -> None:
        # example: SPEC-004 AC-18 (docs/examples/specs)
        lines = lines_of(CI_FIX_LOOP)
        text = "\n".join(lines)
        self.assertIn("--diff-file ${wholeDiff}", text)
        self.assertIn("Diff file: ${wholeDiff}", text)
        self.assertIn("Review: the whole change, after a fix made because the pipeline failed", text)
        # Nothing reviews the fix alone any more.
        self.assertNotIn("diffFile", text)
        self.assertNotIn("git diff ${startCommit}", text)
        # All four, unless the spec is Mini and the routing answers from the base.
        self.assertIn("  const routed = size === 'mini'", lines)
        self.assertIn("${routed ? ' --route' : ''}", text)
        call = line_with(lines, "const named = started.jobs.routing.value.split(',')")
        self.assertEqual(
            ["if (started.jobs.routing.exit_code === 0) {", "if (routed) {"],
            conditions_around(lines, call)[:2],
        )
        self.assertEqual("  let names = REVIEWERS", lines[line_with(lines, "  let names = REVIEWERS")])
        self.assertIn(
            "names = REVIEWERS.filter(name => name === 'task-reviewer' || named.includes(name))",
            lines[call + 1],
        )
        self.assertEqual(1, text.count("names = REVIEWERS.filter("))

    def test_both_loops_save_each_review_and_stop_when_a_save_fails(self) -> None:
        # example: SPEC-004 AC-20 (docs/examples/specs)
        for path, after in (
            (DEV_LOOP, "loop_step.py finish --id ${id} --spec ${spec} --base ${base}"),
            (CI_FIX_LOOP, "pr_report.py build --spec ${spec} --base ${base}"),
        ):
            lines = lines_of(path)
            # Each report is saved by its own job of the one step, under the reviewer's name (SPEC-005).
            save = line_with(lines, "loop_step.py save-reviews --id ${id}")
            self.assertIn("--reviewer ${r.name}=", lines[save + 1], path.name)
            self.assertIn("reviews.map(r => r.name)", lines[save - 2], path.name)
            failed = line_with(lines, "  if (unsaved.length) {")
            closing = next(n for n in range(failed + 1, len(lines)) if lines[n] == "  }")
            block = lines[failed + 1 : closing]
            self.assertIn(
                "    entry.failed = 'the report of a reviewer could not be saved'", block, path.name
            )
            self.assertTrue(any(".push(entry)" in line for line in block), path.name)
            self.assertEqual("    continue", block[-1], path.name)
            self.assertLess(save, failed, path.name)
            self.assertIn("saves.jobs[r.name].exit_code !== 0", lines[failed - 1], path.name)
            self.assertLess(closing, line_with(lines, after), path.name)


class Standard(ReportCase):
    def test_report_requires_all_four_for_standard_and_full(self) -> None:
        # example: SPEC-004 AC-9 (docs/examples/specs)
        for reviewer in pr_report.route_reviewers.REVIEWERS:
            report = self.repo / ".devtool_kit" / "reviews" / f"{reviewer}.md"
            kept = report.read_text(encoding="utf-8")
            report.unlink()
            for size in ("standard", "full"):
                _, problems, _ = pr_report.reviews_section(self.repo, size, "main")
                self.assertEqual([f"{reviewer} has not reviewed the whole change"], problems, size)
            code, text = self.build_report()
            self.assertEqual(1, code, reviewer)
            self.assertIn("**Status: NOT READY**", text)
            report.write_text(kept, encoding="utf-8")
        self.assertEqual(0, self.build_report()[0])

    def test_report_requires_all_four_when_it_cannot_tell(self) -> None:
        # example: SPEC-004 AC-13 (docs/examples/specs)
        everyone = set(pr_report.route_reviewers.REVIEWERS)
        self.use_routing(NO_RULES)
        self.assertEqual({"task-reviewer"}, pr_report.required_reviewers(self.repo, "mini", "main")[0])
        # A size that is not one of the three.
        for size in ("huge", "", None, "Mini"):
            self.assertEqual(everyone, pr_report.required_reviewers(self.repo, size, "main")[0], size)
        # The changed files cannot be read.
        self.assertEqual(everyone, pr_report.required_reviewers(self.repo, "mini", "no-such-branch")[0])
        # The routing settings cannot be read.
        pr_report.ROUTING_CONFIG = self.root / "missing.toml"
        self.assertEqual(everyone, pr_report.required_reviewers(self.repo, "mini", "main")[0])
        self.use_routing("this is not a settings file [")
        self.assertEqual(everyone, pr_report.required_reviewers(self.repo, "mini", "main")[0])
        (self.repo / ".devtool_kit" / "reviews" / "payments-reviewer.md").unlink()
        _, problems, _ = pr_report.reviews_section(self.repo, "mini", "main")
        self.assertEqual(2, len(problems), problems)
        # The risky-area check could not be made either, and that is said, not passed over.
        self.assertTrue(problems[0].startswith("risky areas could not be checked: "), problems)
        self.assertEqual("payments-reviewer has not reviewed the whole change", problems[1])
        self.assertEqual(
            ["payments-reviewer has not reviewed the whole change"],
            pr_report.reviews_section(self.repo, "full", "main")[1],
        )

    def test_report_blocks_on_a_risky_area_below_full(self) -> None:
        # example: SPEC-004 AC-14 (docs/examples/specs)
        self.put("api/app/payment.py", "def pay():\n    return True\n")
        self.commit("touch a risky area")
        self.save_gates()
        for size in ("mini", "standard"):
            _, problems, _ = pr_report.reviews_section(self.repo, size, "main")
            self.assertEqual(
                [f"the change touches risky area(s), so the spec must be full, not {size}: payments"],
                problems,
            )
        self.assertEqual([], pr_report.reviews_section(self.repo, "full", "main")[1])
        code, text = self.build_report()
        self.assertEqual(1, code, text)
        self.assertIn(
            "- the change touches risky area(s), so the spec must be full, not standard: payments", text
        )

    def test_report_blocks_on_a_required_reviewer_that_did_not_pass(self) -> None:
        # example: SPEC-004 AC-19 (docs/examples/specs)
        folder = self.repo / ".devtool_kit" / "reviews"
        for size in ("mini", "standard"):
            self.save_review("task-reviewer", MUST_FIX)
            self.assertEqual(
                ["task-reviewer: MUST FIX"], pr_report.reviews_section(self.repo, size, "main")[1]
            )
            # A report with no verdict that can be read counts as no review.
            (folder / "task-reviewer.md").write_text("The change looks fine to me.\n", encoding="utf-8")
            self.assertEqual(
                ["task-reviewer has not reviewed the whole change"],
                pr_report.reviews_section(self.repo, size, "main")[1],
            )
            (folder / "task-reviewer.md").write_text("", encoding="utf-8")
            self.assertEqual(
                ["task-reviewer has not reviewed the whole change"],
                pr_report.reviews_section(self.repo, size, "main")[1],
            )
            self.save_review("task-reviewer", PASS_REPORT)
            self.assertEqual([], pr_report.reviews_section(self.repo, size, "main")[1])


class Clearing(ReportCase):
    def clear(self) -> tuple[int, str]:
        output = io.StringIO()
        with redirect_stdout(output):
            code = pr_report.main(["clear-reviews"], root=self.repo)
        return code, output.getvalue()

    def test_clear_reviews_empties_only_the_reports_folder(self) -> None:
        # example: SPEC-004 AC-15 (docs/examples/specs)
        work = self.repo / ".devtool_kit"
        folder = work / "reviews"
        self.assertEqual(
            ["independent-change-review.md", *sorted(f"{r}.md" for r in pr_report.route_reviewers.REVIEWERS)],
            sorted(path.name for path in folder.iterdir()),
        )
        self.assertEqual(0, self.clear()[0])
        self.assertEqual(["independent-change-review.md"], [path.name for path in folder.iterdir()])
        self.assertTrue((work / "gates-last.json").is_file())
        self.assertTrue((work / "test-results" / "api.xml").is_file())
        # Nothing to remove, and no folder at all, are both a success.
        self.assertEqual(0, self.clear()[0])
        (folder / "independent-change-review.md").unlink()
        folder.rmdir()
        self.assertEqual(0, self.clear()[0])
        # A report that cannot be removed is a failure.
        self.save_review("task-reviewer", PASS_REPORT)
        with mock.patch.object(Path, "unlink", side_effect=PermissionError("denied")):
            code, said = self.clear()
        self.assertEqual(1, code, said)
        self.assertIn("FAILED  task-reviewer's report could not be removed", said)
        self.assertTrue((folder / "task-reviewer.md").is_file())


class Mini(ReportCase):
    SIZE = "mini"

    def setUp(self) -> None:
        super().setUp()
        self.folder = self.repo / ".devtool_kit" / "reviews"
        for reviewer in pr_report.route_reviewers.REVIEWERS:
            (self.folder / f"{reviewer}.md").unlink()

    def test_report_for_mini_is_ready_with_the_task_reviewer_alone(self) -> None:
        # example: SPEC-004 AC-10 (docs/examples/specs)
        self.use_routing(NO_RULES)
        code, text = self.build_report()
        self.assertEqual(1, code, text)
        self.assertIn("- task-reviewer has not reviewed the whole change", text)
        self.save_review("task-reviewer", PASS_REPORT)
        code, text = self.build_report()
        self.assertEqual(0, code, text)
        self.assertIn("**Status: READY FOR THE CTO**", text)
        self.assertIn("| task-reviewer | PASS |", text)
        for reviewer in ("security-reviewer", "payments-reviewer", "test-reviewer"):
            self.assertIn(f"| {reviewer} | not needed for this change |", text)

    def test_report_for_mini_requires_the_routed_reviewer(self) -> None:
        # example: SPEC-004 AC-11 (docs/examples/specs)
        self.use_routing(ROUTING)  # the change holds a test file, which goes to the test reviewer
        self.save_review("task-reviewer", PASS_REPORT)
        code, text = self.build_report()
        self.assertEqual(1, code, text)
        self.assertIn("**Status: NOT READY**", text)
        self.assertIn("- test-reviewer has not reviewed the whole change", text)
        self.assertIn("| test-reviewer | **no report** |", text)
        self.assertIn("| security-reviewer | not needed for this change |", text)
        self.save_review("test-reviewer", PASS_REPORT)
        code, text = self.build_report()
        self.assertEqual(0, code, text)
        self.assertIn("**Status: READY FOR THE CTO**", text)

    def test_report_for_mini_blocks_on_a_failing_extra_report(self) -> None:
        # example: SPEC-004 AC-12 (docs/examples/specs)
        self.use_routing(NO_RULES)
        self.save_review("task-reviewer", PASS_REPORT)
        self.assertEqual(0, self.build_report()[0])
        self.save_review("security-reviewer", MUST_FIX)
        code, text = self.build_report()
        self.assertEqual(1, code, text)
        self.assertIn("- security-reviewer: MUST FIX", text)
        self.assertIn("| security-reviewer | MUST FIX |", text)
        # A report that is there but holds no verdict is not a pass either.
        (self.folder / "security-reviewer.md").write_text("cut off before the verd", encoding="utf-8")
        code, text = self.build_report()
        self.assertEqual(1, code, text)
        self.assertIn("- security-reviewer: its report holds no verdict that can be read", text)
        (self.folder / "security-reviewer.md").unlink()
        self.assertEqual(0, self.build_report()[0])

    def test_an_old_passing_report_does_not_count_after_clearing(self) -> None:
        # example: SPEC-004 AC-17 (docs/examples/specs)
        self.use_routing(ROUTING)
        self.save_review("task-reviewer", PASS_REPORT)
        self.save_review("test-reviewer", PASS_REPORT)  # left by an earlier change
        self.assertEqual(0, self.build_report()[0])
        with redirect_stdout(io.StringIO()):
            self.assertEqual(0, pr_report.main(["clear-reviews"], root=self.repo))
        self.save_review("task-reviewer", PASS_REPORT)  # this change's review; the test reviewer did not run
        code, text = self.build_report()
        self.assertEqual(1, code, text)
        self.assertIn("- test-reviewer has not reviewed the whole change", text)
        self.save_review("test-reviewer", PASS_REPORT)
        self.assertEqual(0, self.build_report()[0])


if __name__ == "__main__":
    unittest.main()
