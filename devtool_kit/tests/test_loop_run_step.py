"""Tests for the step by which the loop scripts run one command.

The step once had a time limit it never chose: the tool it used stopped
waiting after two minutes, the gates took four, and the cut-off was reported
as a failure. Five fixers were sent after code that was sound (design
decisions, section 49). So:

  - the loop sets no time limit; each gate has its own in gates.toml
  - pass or fail is read by the script from the command's own last line,
    never taken from what the agent says
  - a result that cannot be read is "could not tell", not "failed"

The step is JavaScript, so it is run here with node and a stand-in agent
that really runs the command it is handed.

Run from the repository root:
    python3.12 devtool_kit/run_unittests.py
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

KIT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(KIT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from repo_files import repo_file

LOOPS = {"dev-loop.js": 1, "ci-fix-loop.js": 3}  # the exit code each gives for "could not tell"

# Loads the step out of a loop script and runs it with a stand-in for the agent.
HARNESS = r"""
const fs = require('fs'), { execSync } = require('child_process')
const text = fs.readFileSync(process.argv[2], 'utf8')
const cases = JSON.parse(process.argv[3])
const start = text.indexOf('const EXIT_MARK = ')
const end = text.indexOf('\n}\n', text.indexOf('async function runStep(')) + 3
const MODELS = { routine: 'haiku' }, RUN_SCHEMA = {}, specId = 'SPEC-005', PY = 'python3.12 devtool_kit/'
let calls = 0, mode = 'real', seen = []
const agent = async (prompt, options) => {
  calls += 1
  seen.push({ label: options.label, model: options.model, waits: prompt.includes('loop_command.py wait --id') })
  // The command as the loop wrapped it, taken out of the instructions and run directly here.
  // (That the real start-and-wait script carries it is proven in test_loop_command.py.)
  const command = prompt.slice(prompt.indexOf('\n\n( ') + 2, prompt.indexOf('\nLOOP_COMMAND_END_'))
  if (mode === 'says-passed' || (mode === 'unreadable-once' && calls === 1)) return { exit_code: 0, output: 'I ran it and it passed.' }
  if (mode === 'no-answer') return null
  if (mode === 'remark-after') return { exit_code: 0, output: execSync(command, { shell: '/bin/sh', encoding: 'utf8' }) + 'All done.\nThe command finished without problems.\n' }
  if (mode === 'lies') return { exit_code: 0, output: execSync(command, { shell: '/bin/sh', encoding: 'utf8' }) }
  return { exit_code: 99, output: execSync(command, { shell: '/bin/sh', encoding: 'utf8' }) }
}
const run = eval(`(() => { ${text.slice(start, end)}; return run })()`)
;(async () => {
  const out = []
  for (const item of cases) {
    calls = 0; seen = []; mode = item.mode
    const result = await run(item.command, 'the step', 'Build')
    out.push({ ...result, calls, seen })
  }
  console.log(JSON.stringify(out))
})()
"""


def run_cases(script: Path, cases: list[dict[str, str]]) -> list[dict[str, object]]:
    with tempfile.TemporaryDirectory() as folder:
        harness = Path(folder) / "harness.js"
        harness.write_text(HARNESS, encoding="utf-8")
        result = subprocess.run(
            ["node", str(harness), str(script), json.dumps(cases)],
            capture_output=True,
            text=True,
            check=False,
            cwd=folder,
        )
    if result.returncode != 0:
        raise AssertionError(result.stderr)
    answer = json.loads(result.stdout)
    assert isinstance(answer, list)
    return answer


class RunStep(unittest.TestCase):
    def test_what_the_agent_says_after_the_result_is_not_part_of_the_output(self) -> None:
        # The loop reads the last line of a command's output as its answer: a commit, a branch.
        # An agent's remark after the result line once stayed in the output, so that "All done."
        # would have been used as a commit. Found by the independent review of SPEC-005.
        commit = "3f2a9c1d5e7b4a6c8d0e1f2a3b4c5d6e7f8a9b0c"
        for name in LOOPS:
            script = repo_file(f".claude/workflows/{name}")
            answered, failed, several = run_cases(
                script,
                [
                    {"mode": "remark-after", "command": f"echo {commit}"},
                    {"mode": "remark-after", "command": "echo some output; exit 4"},
                    {"mode": "remark-after", "command": f'printf "warning: something\\n{commit}\\n"'},
                ],
            )
            self.assertEqual(
                (0, commit, False), (answered["exit_code"], answered["output"], answered["unknown"]), name
            )
            self.assertEqual(commit, str(answered["output"]).strip().split("\n").pop(), name)
            self.assertEqual((4, "some output"), (failed["exit_code"], failed["output"]), name)
            self.assertEqual(commit, str(several["output"]).strip().split("\n").pop(), name)
            for case in (answered, failed, several):
                self.assertNotIn("All done.", str(case["output"]), name)
                self.assertNotIn("finished without problems", str(case["output"]), name)
                self.assertEqual(1, case["calls"], name)

    def test_pass_or_fail_is_the_commands_own_exit_code(self) -> None:
        for name in LOOPS:
            script = repo_file(f".claude/workflows/{name}")
            passed, failed, lines, written, lied = run_cases(
                script,
                [
                    {"mode": "real", "command": "echo hello"},
                    {"mode": "real", "command": "echo boom; exit 7"},
                    {"mode": "real", "command": 'printf "a\\nb\\n"; false'},
                    {
                        "mode": "real",
                        "command": "cat > note.txt <<'REPORT'\nVerdict: PASS\nREPORT\ncat note.txt",
                    },
                    # The agent says 0; the command says 5. The command is believed.
                    {"mode": "lies", "command": "echo done; exit 5"},
                ],
            )
            self.assertEqual(
                (0, "hello", False), (passed["exit_code"], passed["output"], passed["unknown"]), name
            )
            self.assertEqual((7, "boom"), (failed["exit_code"], failed["output"]), name)
            self.assertEqual((1, "a\nb"), (lines["exit_code"], lines["output"]), name)
            # A command that itself holds several lines, as the saving of a report does.
            self.assertEqual((0, "Verdict: PASS"), (written["exit_code"], written["output"]), name)
            self.assertEqual(5, lied["exit_code"], name)
            # In the real cases the stand-in answered 99; the script never took its word.
            for case in (passed, failed, lines, written):
                self.assertNotEqual(99, case["exit_code"], name)
                self.assertEqual(1, case["calls"], name)
            # The result line is taken off: callers read the last line of the output as their answer.
            self.assertNotIn("LOOP_EXIT_CODE", str(passed["output"]) + str(failed["output"]), name)

    def test_a_result_that_cannot_be_read_is_not_a_failure(self) -> None:
        for name, unknown_code in LOOPS.items():
            script = repo_file(f".claude/workflows/{name}")
            again, never, silent = run_cases(
                script,
                [
                    {"mode": "unreadable-once", "command": "echo ok"},
                    {"mode": "says-passed", "command": "echo ok; exit 3"},
                    {"mode": "no-answer", "command": "echo ok"},
                ],
            )
            # Read at the second try.
            self.assertEqual((0, False, 2), (again["exit_code"], again["unknown"], again["calls"]), name)
            tries = again["seen"]
            assert isinstance(tries, list)
            self.assertEqual(["the step", "the step (again)"], [entry["label"] for entry in tries], name)
            # An agent's word that it passed, with no result line, counts for nothing.
            for case in (never, silent):
                self.assertIs(True, case["unknown"], name)
                self.assertEqual(unknown_code, case["exit_code"], name)
                self.assertEqual(2, case["calls"], "tried once more, then given up")
                self.assertEqual("the result of the command could not be read", case["output"], name)

    def test_the_loop_sets_no_time_limit_and_does_not_send_a_fixer_after_an_unread_result(self) -> None:
        for name in LOOPS:
            script = repo_file(f".claude/workflows/{name}")
            text = script.read_text(encoding="utf-8")
            (case,) = run_cases(script, [{"mode": "real", "command": "echo hello"}])
            seen = case["seen"]
            assert isinstance(seen, list)
            # The command is started so that no limit cuts it off, on the light model.
            self.assertEqual([{"label": "the step", "model": "haiku", "waits": True}], seen, name)
            step = text[
                text.index("const EXIT_MARK = ") : text.index("\n}\n", text.index("async function runStep("))
                + 3
            ]
            # A script does the waiting; the agent repeats one call until the work has ended.
            self.assertIn("loop_command.py start --id ${id}", step, name)
            self.assertIn("loop_command.py wait --id ${id}", step, name)
            self.assertIn("run command 2 again, ", step, name)
            self.assertIn("as many times as it takes", step, name)
            # The one number in the step is the longest a single call may take, which is the
            # agent's tool's own limit. Nothing limits how long the command itself may run.
            self.assertEqual(1, step.count("(timeout 600000)"), name)
            self.assertEqual(1, len(re.findall(r"(?i)timeout", step)), name)
            self.assertNotRegex(step, r"(?i)\b\d+ (seconds|minutes)\b", name)
            # Nothing in the script takes the agent's own word for the exit code.
            self.assertNotIn("result.exit_code", text, name)
            self.assertEqual(1, text.count("async function run("), name)
            # At every place the gates are run, an unread result ends the rounds; it sends no fixer.
            gate_runs = [line for line in text.split("\n") if "const gates = await run(" in line]
            self.assertEqual(text.count("if (gates.unknown) {"), len(gate_runs), name)
            for chunk in text.split("if (gates.unknown) {")[1:]:
                block = chunk[: chunk.index("\n  }\n") if "\n  }\n" in chunk[:400] else chunk.index("}")]
                self.assertIn("could not be read, twice", block, name)
                self.assertIn("break", block, name)
                self.assertNotIn("continue", block, name)
        # Each gate keeps its own time limit, in the settings, where it can be raised.
        self.assertIn("timeout = 900", (KIT / "gates.toml").read_text(encoding="utf-8"))
        self.assertIn("DEFAULT_TIMEOUT = 600", (KIT / "run_gates.py").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
