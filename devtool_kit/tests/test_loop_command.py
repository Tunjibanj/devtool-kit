"""Tests for loop_command.py: starting a command for the loop, and waiting for it to end.

An agent can act or stop; it cannot wait. These tests show that the script
does the waiting: `start` returns at once, `wait` returns only when the
command has ended, and a command that takes long is never cut off.

The last test runs the loop scripts' own step with a stand-in agent that does
exactly what the instructions say: command 1 once, then command 2 until it
stops saying "still running".

Run from the repository root:
    python3.12 devtool_kit/run_unittests.py
"""

from __future__ import annotations

import io
import json
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

KIT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(KIT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from repo_files import repo_file

import loop_command

LOOPS = ("dev-loop.js", "ci-fix-loop.js")

# A stand-in for the agent that follows the instructions to the letter. It reads the two
# commands out of what it is told, runs the first once, and runs the second again for as
# long as its last line says the work is still running.
HARNESS = r"""
const fs = require('fs'), { execSync } = require('child_process')
const [, , script, kit, casesText] = process.argv
const text = fs.readFileSync(script, 'utf8')
const cases = JSON.parse(casesText)
const start = text.indexOf('const EXIT_MARK = ')
const end = text.indexOf('\n}\n', text.indexOf('async function runStep(')) + 3
const MODELS = { routine: 'haiku' }, RUN_SCHEMA = {}, specId = 'SPEC-000'
const PY = `python3.12 ${kit}/`
let waits = 0, starts = 0, hold = '0.2'
const sh = command => execSync(command, { shell: '/bin/sh', encoding: 'utf8' })
const agent = async prompt => {
  const one = prompt.slice(prompt.indexOf('Command 1:\n') + 11, prompt.indexOf('\n\nCommand 2:\n'))
  const two = prompt.slice(prompt.indexOf('\n\nCommand 2:\n') + 13).trim()
  starts += 1
  sh(one)
  let printed = ''
  do {
    waits += 1
    printed = sh(`${two} --for ${hold}`)
  } while (printed.trim().split('\n').pop().startsWith('LOOP_STILL_RUNNING['))
  return { exit_code: -1, output: printed }
}
const run = eval(`(() => { ${text.slice(start, end)}; return run })()`)
;(async () => {
  const out = []
  for (const item of cases) {
    waits = 0; starts = 0
    const result = await run(item.command, item.label, 'Build')
    out.push({ ...result, waits, starts })
  }
  console.log(JSON.stringify(out))
})()
"""


class CommandCase(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.root, True)

    def call(self, *arguments: str, command: str | None = None) -> tuple[int, str]:
        output = io.StringIO()
        with redirect_stdout(output), mock.patch.object(sys, "stdin", io.StringIO(command or "")):
            code = loop_command.main(list(arguments), root=self.root)
        return code, output.getvalue()

    def folder(self, request_id: str) -> Path:
        return self.root / ".devtool_kit" / "commands" / request_id

    def finished(self, request_id: str, within: float = 20.0) -> None:
        deadline = time.monotonic() + within
        while not (self.folder(request_id) / "exit_code").is_file():
            self.assertLess(time.monotonic(), deadline, "the command did not end")
            time.sleep(0.05)


class StartAndWait(CommandCase):
    def test_start_returns_at_once_and_wait_returns_when_the_command_has_ended(self) -> None:
        began = time.monotonic()
        code, said = self.call("start", "--id", "a-1", command='sleep 2; echo done; echo "MARK=$?"\n')
        self.assertEqual((0, "LOOP_STARTED[a-1]\n"), (code, said))
        self.assertLess(time.monotonic() - began, 1.5, "start must not wait for the command")
        self.assertFalse((self.folder("a-1") / "exit_code").exists())

        # Asked while it runs, with a short hold: an honest "still running", not a result.
        code, said = self.call("wait", "--id", "a-1", "--for", "0.2")
        self.assertEqual((0, "LOOP_STILL_RUNNING[a-1]\n"), (code, said))

        # Asked with a long enough hold: it returns when the command ends, with what it printed.
        code, said = self.call("wait", "--id", "a-1", "--for", "30")
        self.assertEqual((0, "done\nMARK=0\n"), (code, said))
        self.assertGreaterEqual(time.monotonic() - began, 2.0)
        self.assertLess(time.monotonic() - began, 15.0, "wait returns as soon as the command ends")
        # Asking again gives the same answer.
        self.assertEqual((0, "done\nMARK=0\n"), self.call("wait", "--id", "a-1"))

    def test_a_long_command_is_never_cut_off(self) -> None:
        self.call("start", "--id", "long", command='sleep 3; echo finished; echo "MARK=$?"\n')
        answers = []
        for _ in range(60):
            answers.append(self.call("wait", "--id", "long", "--for", "0.3")[1])
            if not answers[-1].startswith("LOOP_STILL_RUNNING"):
                break
        self.assertGreater(len(answers), 3, "it was asked several times while the command ran")
        self.assertEqual({"LOOP_STILL_RUNNING[long]\n"}, set(answers[:-1]))
        self.assertEqual("finished\nMARK=0\n", answers[-1])

    def test_the_command_keeps_its_own_exit_code_lines_and_folder(self) -> None:
        self.put("note.txt", "kept\n")
        command = "cat note.txt\ncat > made.txt <<'REPORT'\nVerdict: PASS\nREPORT\ncat made.txt\n(exit 7); echo \"MARK=$?\"\n"
        self.call("start", "--id", "b-2", command=command)
        self.finished("b-2")
        # It ran in the folder it was started from, kept its several lines, and a command inside it
        # that failed is reported by the command's own line, not by this script.
        self.assertEqual((0, "kept\nVerdict: PASS\nMARK=7\n"), self.call("wait", "--id", "b-2"))
        self.assertEqual("Verdict: PASS\n", (self.root / "made.txt").read_text(encoding="utf-8"))
        self.assertEqual(command, (self.folder("b-2") / "command.sh").read_text(encoding="utf-8"))
        # Errors the command prints are part of its output.
        self.call("start", "--id", "b-3", command='ls /no/such/folder; echo "MARK=$?"\n')
        self.finished("b-3")
        said = self.call("wait", "--id", "b-3")[1]
        self.assertIn("No such file", said)
        self.assertRegex(said, r"MARK=[1-9]\d*\n$")

    def put(self, name: str, text: str) -> None:
        (self.root / name).write_text(text, encoding="utf-8")

    def test_only_the_end_of_a_long_output_is_printed(self) -> None:
        self.call("start", "--id", "big", command='seq 1 1000; echo "MARK=$?"\n')
        self.finished("big")
        lines = self.call("wait", "--id", "big")[1].split("\n")
        self.assertEqual("", lines[-1])
        self.assertEqual(150, len(lines) - 1)
        self.assertEqual(("852", "1000", "MARK=0"), (lines[0], lines[-3], lines[-2]))
        # All of it is still in the file.
        self.assertEqual(
            1001, len((self.folder("big") / "output").read_text(encoding="utf-8").strip().split("\n"))
        )

    def test_a_command_is_started_once_only_for_an_id(self) -> None:
        self.put("count.txt", "")
        command = 'echo x >> count.txt; echo "MARK=$?"\n'
        self.assertEqual(0, self.call("start", "--id", "once", command=command)[0])
        code, said = self.call("start", "--id", "once", command=command)
        self.assertEqual(1, code)
        self.assertEqual("LOOP_NOT_STARTED[once] a command with this id was already started\n", said)
        self.finished("once")
        time.sleep(0.3)
        self.assertEqual("x\n", (self.root / "count.txt").read_text(encoding="utf-8"))
        # Another id is another request.
        self.assertEqual(0, self.call("start", "--id", "once-2", command=command)[0])
        self.finished("once-2")
        self.assertEqual("x\nx\n", (self.root / "count.txt").read_text(encoding="utf-8"))

    def test_what_cannot_be_done_is_said_and_fails(self) -> None:
        self.assertEqual(
            (1, "LOOP_NOT_STARTED[none] no command with this id was started\n"),
            self.call("wait", "--id", "none"),
        )
        self.assertEqual(
            (1, "LOOP_NOT_STARTED[empty] no command was given on standard input\n"),
            self.call("start", "--id", "empty", command="  \n"),
        )
        self.assertFalse(self.folder("empty").exists())
        for bad in ("../up", "a/b", "..", "has space", "x;y"):
            code, said = self.call("start", "--id", bad, command="echo no\n")
            self.assertEqual(1, code, bad)
            self.assertIn("the id cannot name a folder", said)
        self.assertEqual([], [p.name for p in (self.root / ".devtool_kit").glob("commands/*")])

    def test_the_command_outlives_the_script_that_started_it(self) -> None:
        # Started by a real, separate run of the script, as an agent would start it.
        script = str(KIT / "loop_command.py")
        began = time.monotonic()
        result = subprocess.run(
            [sys.executable, script, "start", "--id", "apart"],
            input='sleep 1; echo still here; echo "MARK=$?"\n',
            cwd=self.root,
            capture_output=True,
            text=True,
            check=False,
            timeout=20,
        )
        self.assertEqual((0, "LOOP_STARTED[apart]\n"), (result.returncode, result.stdout))
        self.assertLess(time.monotonic() - began, 0.9, "the script ended while the command was still running")
        waited = subprocess.run(
            [sys.executable, script, "wait", "--id", "apart", "--for", "20"],
            cwd=self.root,
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
        self.assertEqual((0, "still here\nMARK=0\n"), (waited.returncode, waited.stdout))


class LoopStep(CommandCase):
    def test_the_loops_step_starts_once_and_waits_until_the_command_has_ended(self) -> None:
        harness = self.root / "harness.js"
        harness.write_text(HARNESS, encoding="utf-8")
        cases = [
            {"label": "quick", "command": "echo hello"},
            {"label": "slow", "command": "sleep 2; echo 3f2a9c1d5e7b4a6c8d0e1f2a3b4c5d6e7f8a9b0c"},
            {"label": "fails", "command": "sleep 1; echo boom; exit 7"},
            {
                "label": "several lines",
                "command": "cat > made.txt <<'REPORT'\nVerdict: PASS\nREPORT\ncat made.txt",
            },
        ]
        for name in LOOPS:
            for leftover in (self.root / ".devtool_kit", self.root / "made.txt"):
                shutil.rmtree(leftover, True) if leftover.is_dir() else leftover.unlink(missing_ok=True)
            result = subprocess.run(
                [
                    "node",
                    str(harness),
                    str(repo_file(f".claude/workflows/{name}")),
                    str(KIT),
                    json.dumps(cases),
                ],
                cwd=self.root,
                capture_output=True,
                text=True,
                check=False,
                timeout=120,
            )
            self.assertEqual(0, result.returncode, result.stderr)
            quick, slow, fails, several = json.loads(result.stdout)
            self.assertEqual(
                (0, "hello", False), (quick["exit_code"], quick["output"], quick["unknown"]), name
            )
            # The slow command was asked about many times, was started once, and its answer is whole.
            self.assertEqual((0, False, 1), (slow["exit_code"], slow["unknown"], slow["starts"]), name)
            self.assertEqual(
                "3f2a9c1d5e7b4a6c8d0e1f2a3b4c5d6e7f8a9b0c", slow["output"].strip().split("\n").pop(), name
            )
            self.assertGreater(slow["waits"], 3, name)
            # A command that fails after a while is a failure with its own exit code, not "could not tell".
            self.assertEqual(
                (7, "boom", False, 1),
                (fails["exit_code"], fails["output"], fails["unknown"], fails["starts"]),
                name,
            )
            self.assertEqual(
                (0, "Verdict: PASS", False),
                (several["exit_code"], several["output"], several["unknown"]),
                name,
            )

    def test_the_instructions_give_the_agent_an_action_not_a_wait(self) -> None:
        for name in LOOPS:
            text = repo_file(f".claude/workflows/{name}").read_text(encoding="utf-8")
            step = text[text.index("async function attemptOnce(") : text.index("async function run(")]
            self.assertIn(
                "`Command 1:\\n${PY}loop_command.py start --id ${id} <<'LOOP_COMMAND_END_${id}'", step, name
            )
            self.assertIn("`Command 2:\\n${PY}loop_command.py wait --id ${id}`", step, name)
            self.assertIn("Run it once only, never a second time.", step, name)
            self.assertIn("run command 2 again, ", step, name)
            # Nothing asks the agent to start something in the background and wait for news of it.
            for gone in ("run_in_background", "wait until you are told", "in the background"):
                self.assertNotIn(gone, text, f"{name}: {gone}")


if __name__ == "__main__":
    unittest.main()
