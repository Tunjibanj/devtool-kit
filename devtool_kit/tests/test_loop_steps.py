"""Tests for the loop's steps, ids and sheets (SPEC-005, the amendment).

Three faults showed in the loop's first run: no lesson was recorded when a
reviewer required a fix in the final review, a remark after the result line
made a result unreadable, and 28 of 37 agents only ran one command each. So:

  - the final review records a lesson for each reviewer that requires a fix
  - every request to run a command has an id, and the result line carries it
  - jobs that always run together are run by devtool_kit/loop_step.py, which
    prints one small sheet; the loop reads the sheet and nothing else

The loop scripts are JavaScript, so they are run here with node and a
stand-in for the agent that answers each request the way a real one would.

Run from the repository root:
    python3.12 devtool_kit/run_unittests.py
"""

from __future__ import annotations

import contextlib
import io
import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

KIT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(KIT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from repo_files import repo_file

import loop_step

DEV = repo_file(".claude/workflows/dev-loop.js")
CI = repo_file(".claude/workflows/ci-fix-loop.js")
LOOPS = {"dev-loop.js": DEV, "ci-fix-loop.js": CI}
SPEC = "docs/specs/SPEC-005-product-code-needs-a-spec.md"
PREFIX = "LOOP_STEP_RESULT="

# ---------------------------------------------------------------- node harnesses

# Loads run, runStep and what they use out of a loop script; the stand-in agent
# answers from a list of replies, with {id} and {step} filled in.
UNIT = r"""
const fs = require('fs')
const text = fs.readFileSync(process.argv[2], 'utf8')
const cases = JSON.parse(process.argv[3])
const start = text.indexOf('const EXIT_MARK = ')
const end = text.indexOf('\n}\n', text.indexOf('async function runStep(')) + 3
const MODELS = { routine: 'haiku' }, RUN_SCHEMA = {}, specId = 'SPEC-005', PY = 'python3.12 devtool_kit/'
let seen = [], replies = [], calls = 0
const agent = async (prompt, options) => {
  const id = /LOOP_EXIT_CODE\[([^\]]+)\]=/.exec(prompt)[1]
  seen.push({ id, label: options.label })
  const reply = replies[Math.min(calls, replies.length - 1)]
  calls += 1
  if (reply === null) return null
  return { exit_code: 99, output: reply.split('{id}').join(id) }
}
const api = eval(`(() => { ${text.slice(start, end)}; return { run, runStep } })()`)
;(async () => {
  const out = []
  for (const item of cases) {
    seen = []; calls = 0; replies = item.replies
    let result
    if (item.call === 'run') {
      const command = item.template ? id => item.template.split('{id}').join(id) : item.command
      result = await api.run(command, 'the step', 'Build', item.opts || {})
    } else {
      const command = id => item.command.split('{id}').join(id)
      result = await api.runStep(item.step, item.round, item.expected, command, 'Build', item.opts || {})
    }
    out.push({ result, seen })
  }
  console.log(JSON.stringify(out))
})()
"""

# Runs a whole loop script with a stand-in agent. Plain commands answer from the
# rules (a command containing the text of a rule's "match"), else exit 0; the
# four steps answer with a sheet that holds every job at 0, unless a rule says
# otherwise. Everything the agent was asked is kept in "calls".
LOOP = r"""
const fs = require('fs')
const [, , file, configText] = process.argv
const config = JSON.parse(configText)
const body = fs.readFileSync(file, 'utf8').replace('export const meta', 'const meta')
const AsyncFunction = Object.getPrototypeOf(async function () {}).constructor
const main = new AsyncFunction('args', 'agent', 'parallel', 'pipeline', 'phase', 'log', 'workflow', 'budget', body)
const calls = [], counters = {}
const jobsOf = (step, command) => {
  if (step === 'prepare') return ['spec', 'branch', 'tooling', 'size']
  if (step === 'finish') return ['independent', 'report']
  if (step === 'save-reviews') return [...command.matchAll(/--reviewer ([\w-]+)=/g)].map(m => m[1])
  return command.includes('--route') ? ['clear', 'routing', 'diff'] : ['clear', 'diff']
}
const values = { spec: '', branch: 'feature/x', tooling: 'allow', size: config.size, routing: config.routing || 'task-reviewer' }
function answer(command, id) {
  const step = /loop_step\.py (prepare|start-review|save-reviews|finish) /.exec(command)
  for (const rule of config.rules || []) {
    if (!command.includes(rule.match)) continue
    const n = counters[rule.match] = (counters[rule.match] || 0) + 1
    const a = rule.answers[Math.min(n - 1, rule.answers.length - 1)]
    if (a.raw !== undefined) return a.raw
    if (a.exit !== undefined) return `${a.output || ''}\nLOOP_EXIT_CODE[${id}]=${a.exit}`
    if (a.jobs) return sheet(step[1], command, id, a.jobs)
  }
  if (step) return sheet(step[1], command, id, {})
  let output = ''
  if (command.includes("grep -m1 '^size:'")) output = `size: ${config.size}`
  if (command.includes("grep -m1 '^tooling_changes'")) output = 'tooling_changes = "allow"'
  if (command.includes('git rev-parse HEAD')) output = 'abc123'
  if (command.includes('gh pr create')) output = 'https://github.com/o/r/pull/9'
  const exit = command.includes('ci_status.py wait') ? 1 : 0
  return `${output}\nLOOP_EXIT_CODE[${id}]=${exit}`
}
function sheet(step, command, id, overrides) {
  const jobs = {}
  for (const name of jobsOf(step, command)) jobs[name] = { exit_code: overrides[name] || 0, value: values[name] || '' }
  const line = 'LOOP_STEP_RESULT=' + JSON.stringify({ id, step, details: `.devtool_kit/steps/${id}`, jobs })
  return `${line}\nLOOP_EXIT_CODE[${id}]=0`
}
const agent = async (prompt, options) => {
  if (prompt.startsWith('Run the two shell commands below')) {
    const id = /LOOP_EXIT_CODE\[([^\]]+)\]=\$\?/.exec(prompt)[1]
    const command = prompt.slice(prompt.indexOf('\n\n( ') + 4, prompt.lastIndexOf('\n); echo'))
    calls.push({ kind: 'run', command, id })
    const output = answer(command, id)
    return output === null ? null : { exit_code: 99, output }
  }
  if (options.agentType) {
    calls.push({ kind: 'reviewer', name: options.agentType })
    return { verdict: (config.reviewers || {})[options.agentType] || 'PASS', report: 'the report of ' + options.agentType }
  }
  calls.push({ kind: 'agent', label: options.label, prompt })
  return { done: true, summary: 'changed it', cause: 'a cause', could_not_do: '' }
}
const parallel = thunks => Promise.all(thunks.map(f => f()))
const noop = () => {}
const workflow = async () => ({ status: 'watched' })
const args = config.pr ? { pr: 7, spec: config.spec, base: 'main' } : { spec: config.spec, base: 'main' }
;(async () => {
  const result = await main(args, agent, parallel, null, noop, noop, workflow, null)
  console.log(JSON.stringify({ result, calls }))
})()
"""


def node(harness: str, script: Path, data: object) -> object:
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "harness.js"
        path.write_text(harness, encoding="utf-8")
        done = subprocess.run(
            ["node", str(path), str(script), json.dumps(data)],
            capture_output=True,
            text=True,
            check=False,
            cwd=folder,
        )
    if done.returncode != 0:
        raise AssertionError(done.stderr)
    return json.loads(done.stdout)


def unit(script: Path, cases: list[dict[str, object]]) -> list[dict[str, object]]:
    answer = node(UNIT, script, cases)
    assert isinstance(answer, list)
    return answer


def sheet_line(step: str, jobs: dict[str, object], **changes: object) -> str:
    """A sheet as the script prints it, then the loop's own result line."""
    sheet: dict[str, object] = {"id": "{id}", "step": step, "details": "x", "jobs": jobs}
    sheet.update(changes)
    return f"{PREFIX}{json.dumps(sheet)}\nLOOP_EXIT_CODE[{{id}}]=0"


def good_jobs(*names: str) -> dict[str, object]:
    return {name: {"exit_code": 0, "value": ""} for name in names}


def play(script: Path, **config: object) -> dict[str, list[dict[str, str]]]:
    """Run a whole loop script; the answer holds its return value and every request."""
    config.setdefault("spec", SPEC)
    config.setdefault("size", "mini")
    answer = node(LOOP, script, config)
    assert isinstance(answer, dict)
    return answer


def commands(played: dict[str, object], text: str) -> list[dict[str, str]]:
    calls = played["calls"]
    assert isinstance(calls, list)
    return [c for c in calls if c["kind"] == "run" and text in c["command"]]


def kinds(played: dict[str, object], kind: str) -> list[dict[str, str]]:
    calls = played["calls"]
    assert isinstance(calls, list)
    return [c for c in calls if c["kind"] == kind]


def fixers(played: dict[str, object]) -> list[dict[str, str]]:
    return [c for c in kinds(played, "agent") if "fix round" in c["label"]]


# ---------------------------------------------------------------- AC-7


class Lessons(unittest.TestCase):
    def test_the_final_review_records_a_lesson_for_each_must_fix(self) -> None:
        # example: SPEC-005 AC-7 (docs/examples/specs)
        for name, script in LOOPS.items():
            played = play(
                script,
                routing="task-reviewer,security-reviewer,test-reviewer",
                pr=name != "dev-loop.js",
                reviewers={"security-reviewer": "MUST FIX", "test-reviewer": "MUST FIX"},
            )
            rounds = commands(played, "loop_step.py save-reviews")
            lessons = commands(played, "lessons.py add --event must-fix")
            self.assertGreaterEqual(len(rounds), 2, name)
            # Every reviewer that required a fix, in every round in which it happened, and no other.
            for reviewer in ("security-reviewer", "test-reviewer"):
                found = [c for c in lessons if f"{reviewer} required a fix" in c["command"]]
                self.assertEqual(len(rounds), len(found), f"{name}: {reviewer}")
            self.assertEqual(2 * len(rounds), len(lessons), name)


# ---------------------------------------------------------------- AC-8


class ResultLine(unittest.TestCase):
    def test_the_result_line_is_found_anywhere_and_the_summary_says_what_happened(self) -> None:
        # example: SPEC-005 AC-8 (docs/examples/specs)
        for name, script in LOOPS.items():
            unknown = 1 if name == "dev-loop.js" else 3
            remark, last_of_two, own_line_missing, fake, ids = unit(
                script,
                [
                    {
                        "call": "run",
                        "command": "echo hi",
                        "replies": ["hi\nLOOP_EXIT_CODE[{id}]=0\nI hope that helps!"],
                    },
                    {
                        "call": "run",
                        "command": "echo hi",
                        "replies": ["LOOP_EXIT_CODE[{id}]=0\nhi\nLOOP_EXIT_CODE[{id}]=4\nall done"],
                    },
                    {
                        "call": "run",
                        "command": "echo hi",
                        # What the command itself printed: a bare line and a line with another id.
                        "replies": ["LOOP_EXIT_CODE=0\nLOOP_EXIT_CODE[other-id]=0\nI ran it."],
                    },
                    {
                        "call": "run",
                        "command": "echo LOOP_EXIT_CODE=0; exit 6",
                        "replies": ["LOOP_EXIT_CODE=0\nLOOP_EXIT_CODE[x]=0\nLOOP_EXIT_CODE[{id}]=6\nthe end"],
                    },
                    {"call": "run", "command": "echo one", "replies": [None, "LOOP_EXIT_CODE[{id}]=0"]},
                ],
            )
            self.assertEqual((0, False), (remark["result"]["exit_code"], remark["result"]["unknown"]), name)
            self.assertEqual(4, last_of_two["result"]["exit_code"], name)
            self.assertIs(True, own_line_missing["result"]["unknown"], name)
            self.assertEqual(unknown, own_line_missing["result"]["exit_code"], name)
            self.assertEqual(
                "the result of the command could not be read", own_line_missing["result"]["output"], name
            )
            self.assertEqual(6, fake["result"]["exit_code"], name)
            # Each request has an id of its own, a second attempt included.
            seen = ids["seen"]
            self.assertEqual(2, len(seen), name)
            self.assertEqual(2, len({entry["id"] for entry in seen}), name)

    def test_every_request_in_a_run_has_an_id_of_its_own(self) -> None:
        # example: SPEC-005 AC-8 (docs/examples/specs)
        for name, script in LOOPS.items():
            played = play(script, routing="task-reviewer", pr=name == "ci-fix-loop.js")
            ids = [c["id"] for c in kinds(played, "run")]
            self.assertGreater(len(ids), 8, name)
            self.assertEqual(len(ids), len(set(ids)), name)

    def test_the_summary_gives_the_independent_review_as_it_ended(self) -> None:
        # example: SPEC-005 AC-8 (docs/examples/specs)
        said = {}
        for code, jobs in (
            (0, "done"),
            (3, "not done"),
            (1, "failed (1)"),
            (2, "failed (2)"),
            (7, "failed (7)"),
        ):
            played = play(
                DEV,
                rules=[{"match": "loop_step.py finish", "answers": [{"jobs": {"independent": code}}]}],
            )
            result = played["result"]
            assert isinstance(result, dict)
            said[code] = result["independent_review"]
            self.assertEqual(jobs, said[code], code)
        unread = play(DEV, rules=[{"match": "loop_step.py finish", "answers": [{"raw": "nothing"}]}])
        result = unread["result"]
        assert isinstance(result, dict)
        self.assertEqual("could not be read", result["independent_review"])


# ---------------------------------------------------------------- AC-9


def args_for(*argv: str) -> object:
    return loop_step.parse_args(list(argv))


class Sheet(unittest.TestCase):
    def run_main(self, jobs: list[loop_step.Job], step: str = "prepare") -> tuple[str, Path]:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        out = io.StringIO()
        with (
            mock.patch.object(loop_step, "jobs_for", return_value=jobs),
            contextlib.redirect_stdout(out),
        ):
            code = loop_step.main(
                ["--id", "SPEC-005-dev-loop-x-0-1", step, "--spec", SPEC], root=Path(folder.name)
            )
        self.assertEqual(0, code)
        return out.getvalue(), Path(folder.name)

    def sheet_of(self, out: str) -> dict[str, object]:
        lines = [line for line in out.split("\n") if line.startswith(PREFIX)]
        self.assertEqual(1, len(lines), out[:300])
        answer = json.loads(lines[0][len(PREFIX) :])
        assert isinstance(answer, dict)
        return answer

    def test_a_step_prints_one_sheet_with_each_job_under_its_own_name(self) -> None:
        # example: SPEC-005 AC-9 (docs/examples/specs)
        jobs = [
            loop_step.Job(
                "first", "echo hello; echo a >> order.txt", lambda text: text.strip().split("\n")[0]
            ),
            loop_step.Job("second", "echo b >> order.txt; echo broke; exit 4"),
            loop_step.Job("third", "echo c >> order.txt"),
        ]
        out, root = self.run_main(jobs)
        sheet = self.sheet_of(out)
        self.assertEqual({"id", "step", "details", "jobs"}, set(sheet))
        self.assertEqual(("SPEC-005-dev-loop-x-0-1", "prepare"), (sheet["id"], sheet["step"]))
        reported = sheet["jobs"]
        assert isinstance(reported, dict)
        self.assertEqual(["first", "second", "third"], list(reported))
        self.assertEqual({"exit_code": 0, "value": "hello"}, reported["first"])
        self.assertEqual({"exit_code": 4, "value": ""}, reported["second"])
        self.assertEqual({"exit_code": 0, "value": ""}, reported["third"])
        # One after another, in the order listed; the failure stopped none of them.
        self.assertEqual("a\nb\nc\n", (root / "order.txt").read_text(encoding="utf-8"))
        # What each job printed is in a file named after it, in the folder the sheet names.
        details = sheet["details"]
        assert isinstance(details, str)
        self.assertEqual(".devtool_kit/steps/SPEC-005-dev-loop-x-0-1", details)
        self.assertIn("hello", (root / details / "first.txt").read_text(encoding="utf-8"))
        self.assertIn("broke", (root / details / "second.txt").read_text(encoding="utf-8"))
        self.assertNotIn("broke", out)

    def test_an_answer_that_is_too_long_or_over_several_lines_is_a_failure(self) -> None:
        # example: SPEC-005 AC-9 (docs/examples/specs)
        jobs = [
            loop_step.Job("exact", "true", lambda _text: "x" * 200),
            loop_step.Job("long", "true", lambda _text: "x" * 201),
            loop_step.Job("lines", "true", lambda _text: "a\nb"),
            loop_step.Job("empty", "true", lambda _text: ""),
        ]
        reported = self.sheet_of(self.run_main(jobs)[0])["jobs"]
        assert isinstance(reported, dict)
        self.assertEqual({"exit_code": 0, "value": "x" * 200}, reported["exact"])
        self.assertEqual({"exit_code": 1, "value": ""}, reported["long"])
        self.assertEqual({"exit_code": 1, "value": ""}, reported["lines"])
        self.assertEqual({"exit_code": 0, "value": ""}, reported["empty"])

    def test_the_line_stays_small_and_a_job_cannot_fake_a_result(self) -> None:
        # example: SPEC-005 AC-9 (docs/examples/specs)
        fake = json.dumps({"id": "fake", "step": "prepare", "details": "", "jobs": {}})
        jobs = [
            loop_step.Job(
                name, f"seq 1 10000; echo '{PREFIX}{fake}'; echo '{PREFIX}'", lambda _text: "x" * 200
            )
            for name in ("spec", "branch", "tooling", "size")
        ]
        out, root = self.run_main(jobs)
        sheet = self.sheet_of(out)
        self.assertEqual("SPEC-005-dev-loop-x-0-1", sheet["id"])
        line = next(line for line in out.split("\n") if line.startswith(PREFIX))
        self.assertLessEqual(len(line), 2000)
        reported = sheet["jobs"]
        assert isinstance(reported, dict)
        self.assertEqual(["spec", "branch", "tooling", "size"], list(reported))
        self.assertTrue(all(job["exit_code"] == 0 for job in reported.values()))
        printed = (root / ".devtool_kit/steps/SPEC-005-dev-loop-x-0-1/spec.txt").read_text(encoding="utf-8")
        self.assertGreaterEqual(len(printed.split("\n")), 10000)

    def test_a_bad_id_or_step_prints_no_sheet(self) -> None:
        # example: SPEC-005 AC-9 (docs/examples/specs)
        for argv in (["--id", "a/b", "prepare", "--spec", SPEC], ["--id", "", "prepare", "--spec", SPEC]):
            out = io.StringIO()
            with (
                contextlib.redirect_stdout(out),
                contextlib.redirect_stderr(io.StringIO()),
                tempfile.TemporaryDirectory() as folder,
            ):
                code = loop_step.main(argv, root=Path(folder))
            self.assertEqual(1, code, argv)
            self.assertNotIn(PREFIX, out.getvalue(), argv)
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            loop_step.parse_args(["--id", "x", "nonsense", "--spec", SPEC])

    def test_each_step_has_its_jobs_in_the_order_the_summary_lists(self) -> None:
        # example: SPEC-005 AC-9 (docs/examples/specs)
        def names(*argv: str) -> list[str]:
            return [job.name for job in loop_step.jobs_for(loop_step.parse_args(list(argv)))]

        base = ["--id", "i", "--spec", SPEC, "--base", "main"]
        self.assertEqual(["spec", "branch", "tooling", "size"], names("prepare", *base))
        self.assertEqual(
            ["clear", "routing", "diff"], names("start-review", *base, "--route", "--diff-file", "d.diff")
        )
        self.assertEqual(["clear", "diff"], names("start-review", *base, "--diff-file", "d.diff"))
        self.assertEqual(
            ["task-reviewer", "test-reviewer"],
            names(
                "save-reviews",
                *base,
                "--reviewer",
                "task-reviewer=a.txt",
                "--reviewer",
                "test-reviewer=b.txt",
            ),
        )
        self.assertEqual([], names("save-reviews", *base))
        self.assertEqual(["independent", "report"], names("finish", *base))

    def test_each_job_runs_the_command_it_always_did(self) -> None:
        # example: SPEC-005 AC-9 (docs/examples/specs)
        def command(job: str, *argv: str) -> str:
            parsed = loop_step.parse_args(list(argv))
            return next(j.command for j in loop_step.jobs_for(parsed) if j.name == job)

        base = ["--id", "i", "--spec", SPEC, "--base", "main"]
        self.assertRegex(
            command("spec", "prepare", *base),
            rf"check_spec\.py {SPEC} && grep -q '\^status: approved' {SPEC}",
        )
        self.assertIn("git rev-parse --abbrev-ref HEAD", command("branch", "prepare", *base))
        self.assertIn("grep -m1 '^tooling_changes'", command("tooling", "prepare", *base))
        self.assertIn(f"grep -m1 '^size:' {SPEC}", command("size", "prepare", *base))
        review = ["start-review", *base, "--route", "--diff-file", "/tmp/w.diff"]
        self.assertIn("pr_report.py clear-reviews", command("clear", *review))
        self.assertIn(f"route_reviewers.py --changed-since main --spec {SPEC}", command("routing", *review))
        self.assertIn("git diff main...HEAD > /tmp/w.diff", command("diff", *review))
        save = ["save-reviews", *base, "--reviewer", "task-reviewer=/tmp/t.txt"]
        self.assertIn(
            "pr_report.py save-review --reviewer task-reviewer --report-file /tmp/t.txt",
            command("task-reviewer", *save),
        )
        self.assertIn(
            f"independent_review.py change --base main --spec {SPEC}", command("independent", "finish", *base)
        )
        self.assertIn(f"pr_report.py build --spec {SPEC} --base main", command("report", "finish", *base))

    def test_the_short_answers_are_cut_from_what_the_jobs_print(self) -> None:
        # example: SPEC-005 AC-9 (docs/examples/specs)
        self.assertEqual("feature/x", loop_step.branch_value("Switched\nfeature/x\n"))
        self.assertEqual("allow", loop_step.tooling_value('tooling_changes = "allow"\n'))
        self.assertEqual("ask", loop_step.tooling_value('tooling_changes="ask"  '))
        self.assertEqual("", loop_step.tooling_value('tooling_changes = "allow" # for now'))
        self.assertEqual("", loop_step.tooling_value("tooling_changes = allow"))
        self.assertEqual("mini", loop_step.size_value("size: mini\n"))
        self.assertEqual("", loop_step.size_value("nothing"))
        self.assertEqual(
            "task-reviewer,test-reviewer",
            loop_step.routing_value("task-reviewer\ntest-reviewer\n\nSIZE CHECK FAILED: no"),
        )
        self.assertEqual("", loop_step.routing_value(""))
        self.assertEqual("", loop_step.no_value("anything"))


# ---------------------------------------------------------------- AC-10


class Reading(unittest.TestCase):
    def read(self, script: Path, reply: str, expected: list[str], step: str = "prepare") -> dict[str, object]:
        (case,) = unit(
            script,
            [
                {
                    "call": "step",
                    "step": step,
                    "round": 0,
                    "expected": expected,
                    "command": "x --id {id}",
                    "replies": [reply],
                }
            ],
        )
        result = case["result"]
        assert isinstance(result, dict)
        return result

    def test_the_loop_accepts_only_the_sheet_it_asked_for(self) -> None:
        # example: SPEC-005 AC-10 (docs/examples/specs)
        for name, script in LOOPS.items():
            names = ["spec", "size"]
            accepted = self.read(script, sheet_line("prepare", good_jobs(*names)), names)
            self.assertIs(False, accepted["unreadable"], name)
            self.assertEqual(0, accepted["jobs"]["spec"]["exit_code"], name)
            self.assertEqual("x", accepted["details"], name)
            for what, reply in {
                "another id": sheet_line("prepare", good_jobs(*names), id="another"),
                "another step": sheet_line("finish", good_jobs(*names)),
                "a job missing": sheet_line("prepare", good_jobs("spec")),
                "a job not expected": sheet_line("prepare", good_jobs("spec", "size", "extra")),
                "exit code a string": sheet_line(
                    "prepare",
                    {"spec": {"exit_code": "0", "value": ""}, "size": {"exit_code": 0, "value": ""}},
                ),
                "exit code a fraction": sheet_line(
                    "prepare",
                    {"spec": {"exit_code": 0.5, "value": ""}, "size": {"exit_code": 0, "value": ""}},
                ),
                "exit code missing": sheet_line(
                    "prepare", {"spec": {"value": ""}, "size": {"exit_code": 0, "value": ""}}
                ),
                "a job that is not an object": sheet_line(
                    "prepare", {"spec": 0, "size": {"exit_code": 0, "value": ""}}
                ),
                "jobs a list": sheet_line("prepare", []),
                "not JSON": f"{PREFIX}{{not json\nLOOP_EXIT_CODE[{{id}}]=0",
                "no sheet": "LOOP_EXIT_CODE[{id}]=0",
                "a sheet but no exit line": f"{PREFIX}{{}}",
                "a sheet that is a number": f"{PREFIX}5\nLOOP_EXIT_CODE[{{id}}]=0",
            }.items():
                result = self.read(script, reply, names)
                self.assertIs(True, result["unreadable"], f"{name}: {what}")
                self.assertEqual({}, result["jobs"], f"{name}: {what}")

    def test_a_remark_after_the_sheet_does_no_harm_and_the_last_sheet_counts(self) -> None:
        # example: SPEC-005 AC-10 (docs/examples/specs)
        for name, script in LOOPS.items():
            good = sheet_line("prepare", good_jobs("spec"))
            result = self.read(script, good + "\nHope that helps.", ["spec"])
            self.assertIs(False, result["unreadable"], name)
            bad = sheet_line("prepare", good_jobs("spec"), id="x").replace("\nLOOP_EXIT", "\nnote\nLOOP_EXIT")
            self.assertIs(True, self.read(script, bad, ["spec"])["unreadable"], name)


# ---------------------------------------------------------------- AC-11


class FourSteps(unittest.TestCase):
    def test_the_four_steps_each_run_as_one_command(self) -> None:
        # example: SPEC-005 AC-11 (docs/examples/specs)
        dev = DEV.read_text(encoding="utf-8")
        ci = CI.read_text(encoding="utf-8")
        for step in ("prepare", "start-review", "save-reviews", "finish"):
            self.assertEqual(1, len(re.findall(rf"await runStep\(\s*'{step}'", dev)), step)
            self.assertIn(f"loop_step.py {step} ", dev, step)
        for step in ("start-review", "save-reviews"):
            self.assertEqual(1, len(re.findall(rf"await runStep\(\s*'{step}'", ci)), step)
            self.assertIn(f"loop_step.py {step} ", ci, step)
        self.assertNotRegex(ci, r"runStep\(\s*'(prepare|finish)'")
        # No job of a step is a command of its own any more.
        for text in (dev, ci):
            for gone in (
                "pr_report.py clear-reviews",
                "pr_report.py save-review",
                "git diff ${base}...HEAD > ${wholeDiff}",
                "route_reviewers.py --changed-since ${base}",
            ):
                self.assertNotIn(gone, text, gone)
        for gone in (
            "independent_review.py",
            "check_spec.py",
            "git rev-parse --abbrev-ref HEAD",
            "grep -m1 '^tooling_changes'",
            "grep -m1 '^size:'",
            "pr_report.py build",
        ):
            self.assertNotIn(gone, dev, gone)

    def test_a_request_id_is_made_of_spec_script_step_round_and_attempt(self) -> None:
        # example: SPEC-005 AC-11 (docs/examples/specs)
        for name, script in LOOPS.items():
            loop = name.removesuffix(".js")
            first, second = unit(
                script,
                [
                    {
                        "call": "step",
                        "step": "start-review",
                        "round": 2,
                        "expected": ["clear"],
                        "command": "x --id {id}",
                        "replies": [sheet_line("start-review", good_jobs("clear"))],
                    },
                    {
                        "call": "step",
                        "step": "start-review",
                        "round": 2,
                        "expected": ["clear"],
                        "command": "x --id {id}",
                        "replies": ["nothing", sheet_line("start-review", good_jobs("clear"))],
                    },
                ],
            )
            self.assertEqual([f"SPEC-005-{loop}-start-review-2-1"], [s["id"] for s in first["seen"]], name)
            # Asked twice in one run: the ids never repeat, a second attempt included.
            ids = [s["id"] for s in second["seen"]]
            self.assertEqual(2, len(ids), name)
            self.assertEqual(f"SPEC-005-{loop}-start-review-2-1", ids[0].rsplit("-x", 1)[0], name)
            self.assertEqual(f"SPEC-005-{loop}-start-review-2-2", ids[1].rsplit("-x", 1)[0], name)
            self.assertNotIn(ids[0], [s["id"] for s in first["seen"]], name)
            self.assertEqual(2, len(set(ids)), name)


# ---------------------------------------------------------------- AC-12


class FailedJobs(unittest.TestCase):
    def test_a_failed_clearing_or_saving_still_fails_the_round(self) -> None:
        # example: SPEC-005 AC-12 (docs/examples/specs)
        for name, script in LOOPS.items():
            pipeline = name == "ci-fix-loop.js"
            cleared = play(
                script,
                pr=pipeline,
                rules=[{"match": "loop_step.py start-review", "answers": [{"jobs": {"clear": 2}}]}],
            )
            self.assertEqual([], kinds(cleared, "reviewer"), name)
            self.assertEqual("blocked", cleared["result"]["status"], name)  # type: ignore[call-overload]
            self.assertGreaterEqual(len(fixers(cleared)), 3, name)
            # The fixer is given where the job's file is, not what the job printed.
            self.assertTrue(
                any(
                    re.search(r"\.devtool_kit/steps/\S+-start-review-\d-1/clear\.txt", f["prompt"])
                    for f in fixers(cleared)
                ),
                name,
            )

            unsaved = play(
                script,
                pr=pipeline,
                rules=[{"match": "loop_step.py save-reviews", "answers": [{"jobs": {"task-reviewer": 1}}]}],
            )
            self.assertGreaterEqual(len(kinds(unsaved, "reviewer")), 2, name)
            self.assertEqual("blocked", unsaved["result"]["status"], name)  # type: ignore[call-overload]
            self.assertGreaterEqual(len(fixers(unsaved)), 3, name)
            self.assertTrue(
                any(
                    re.search(r"\.devtool_kit/steps/\S+-save-reviews-\d-1/task-reviewer\.txt", f["prompt"])
                    for f in fixers(unsaved)
                ),
                name,
            )

    def test_a_sheet_that_cannot_be_read_ends_the_rounds_and_sends_no_fixer(self) -> None:
        # example: SPEC-005 AC-12 (docs/examples/specs)
        for name, script in LOOPS.items():
            pipeline = name == "ci-fix-loop.js"
            before = 1 if pipeline else 0  # the pipeline fix loop starts with one fix round
            unread_start = play(
                script,
                pr=pipeline,
                rules=[{"match": "loop_step.py start-review", "answers": [{"raw": "garbage"}]}],
            )
            self.assertEqual([], kinds(unread_start, "reviewer"), name)
            self.assertEqual(before, len(fixers(unread_start)), name)
            self.assertEqual(2, len(commands(unread_start, "loop_step.py start-review")), name)
            self.assertEqual("blocked", unread_start["result"]["status"], name)  # type: ignore[call-overload]

            unread_save = play(
                script,
                pr=pipeline,
                rules=[{"match": "loop_step.py save-reviews", "answers": [{"raw": "garbage"}]}],
            )
            self.assertEqual(1, len(kinds(unread_save, "reviewer")), name)
            self.assertEqual(before, len(fixers(unread_save)), name)
            self.assertEqual(2, len(commands(unread_save, "loop_step.py save-reviews")), name)
            self.assertEqual("blocked", unread_save["result"]["status"], name)  # type: ignore[call-overload]


# ---------------------------------------------------------------- AC-13


class Again(unittest.TestCase):
    def test_a_step_is_tried_again_unless_it_must_run_once(self) -> None:
        # example: SPEC-005 AC-13 (docs/examples/specs)
        for name, script in LOOPS.items():
            once, twice, never = unit(
                script,
                [
                    {
                        "call": "step",
                        "step": "finish",
                        "round": 0,
                        "expected": ["independent"],
                        "command": "x --id {id}",
                        "opts": {"once": True},
                        "replies": ["nothing", sheet_line("finish", good_jobs("independent"))],
                    },
                    {
                        "call": "step",
                        "step": "finish",
                        "round": 0,
                        "expected": ["independent"],
                        "command": "x --id {id}",
                        "replies": ["nothing", sheet_line("finish", good_jobs("independent"))],
                    },
                    {
                        "call": "step",
                        "step": "finish",
                        "round": 0,
                        "expected": ["independent"],
                        "command": "x --id {id}",
                        "replies": ["nothing"],
                    },
                ],
            )
            self.assertEqual((1, True), (len(once["seen"]), once["result"]["unreadable"]), name)
            self.assertEqual((2, False), (len(twice["seen"]), twice["result"]["unreadable"]), name)
            self.assertEqual("(again)", twice["seen"][1]["label"].rsplit(" ", 1)[1], name)
            self.assertNotEqual(twice["seen"][0]["id"], twice["seen"][1]["id"], name)
            self.assertEqual((2, True), (len(never["seen"]), never["result"]["unreadable"]), name)

    def test_the_loops_run_finish_and_the_push_once_and_stop_at_an_unread_prepare(self) -> None:
        # example: SPEC-005 AC-13 (docs/examples/specs)
        unread = {"answers": [{"raw": "garbage"}]}
        prepare = play(DEV, rules=[{"match": "loop_step.py prepare", **unread}])
        self.assertEqual(2, len(commands(prepare, "loop_step.py prepare")))
        self.assertEqual([], kinds(prepare, "agent"))
        self.assertEqual("blocked", prepare["result"]["status"])  # type: ignore[call-overload]
        self.assertIn("prepare", prepare["result"]["reason"])  # type: ignore[call-overload]

        # Read at the second attempt: the run goes on.
        again = play(
            DEV, rules=[{"match": "loop_step.py prepare", "answers": [{"raw": "garbage"}, {"jobs": {}}]}]
        )
        self.assertEqual(2, len(commands(again, "loop_step.py prepare")))
        self.assertEqual("pull request open", again["result"]["status"])  # type: ignore[call-overload]

        finish = play(DEV, rules=[{"match": "loop_step.py finish", **unread}])
        self.assertEqual(1, len(commands(finish, "loop_step.py finish")))
        self.assertEqual(0, len(commands(finish, "gh pr create")))
        self.assertEqual("could not be read", finish["result"]["independent_review"])  # type: ignore[call-overload]

        push = play(DEV, rules=[{"match": "gh pr create", **unread}])
        self.assertEqual(1, len(commands(push, "gh pr create")))
        self.assertEqual(1, len(commands(push, "loop_step.py finish")))

        # The reports step and the start of a review are tried twice.
        self.assertEqual(
            2,
            len(
                commands(
                    play(DEV, rules=[{"match": "loop_step.py start-review", **unread}]),
                    "loop_step.py start-review",
                )
            ),
        )


class Described(unittest.TestCase):
    def test_the_one_job_commands_are_in_the_text_the_loops_hand_out(self) -> None:
        # example: SPEC-005 AC-11 (docs/examples/specs)
        for script in LOOPS.values():
            text = script.read_text(encoding="utf-8")
            self.assertEqual(1, len(re.findall(r"async function runStep\(", text)))
            self.assertIn("${EXIT_MARK}[${id}]=", text)


if __name__ == "__main__":
    unittest.main()
