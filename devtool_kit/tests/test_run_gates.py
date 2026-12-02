"""Tests for run_gates.py.

Run from the repository root:
    python3.12 -m unittest discover -s devtool_kit/tests -v
"""

from __future__ import annotations

import io
import json
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

KIT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(KIT))

import run_gates

PYTHON = sys.executable
OK = f'{PYTHON} -c "print(1)"'
BAD = f"{PYTHON} -c \"import sys; print('boom'); sys.exit(3)\""
SLOW = f'{PYTHON} -c "import time; time.sleep(5)"'

PARTS = """
[parts.api]
paths = ["api/"]
code_marker = "api/pyproject.toml"

[parts.mobile]
paths = ["mobile/"]
code_marker = "mobile/package.json"
"""


def gate(
    number: int,
    part: str = "repository",
    command: str | list[str] | None = OK,
    **extra: object,
) -> str:
    lines = ["[[gate]]", f"number = {number}", f'name = "{run_gates.GATES[number]}"', f'part = "{part}"']
    if command is None:
        lines.append('status = "not built"')
    elif isinstance(command, list):
        lines.append("command = [" + ", ".join(f"'''{item}'''" for item in command) + "]")
    else:
        lines.append(f"command = '''{command}'''")
    for key, value in extra.items():
        lines.append(f"{key} = {json.dumps(value)}")
    return "\n".join(lines) + "\n"


def all_gates(**overrides: str) -> str:
    """All ten gates for the repository, passing, unless overridden by number."""
    blocks = []
    for number in run_gates.GATES:
        blocks.append(overrides.get(f"g{number}", gate(number)))
    return PARTS + "\n".join(blocks)


class GateCase(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root)
        self.config_file = self.root / "gates.toml"

    def write(self, text: str) -> None:
        self.config_file.write_text(text, encoding="utf-8")

    def add_code(self, *parts: str) -> None:
        markers = {"api": "api/pyproject.toml", "mobile": "mobile/package.json"}
        for part in parts:
            marker = self.root / markers[part]
            marker.parent.mkdir(parents=True, exist_ok=True)
            marker.write_text("", encoding="utf-8")

    def run_main(self, *arguments: str) -> tuple[int, str]:
        output = io.StringIO()
        with redirect_stdout(output):
            code = run_gates.main([*arguments, "--config", str(self.config_file)], root=self.root)
        return code, output.getvalue()

    def saved(self) -> dict:
        return json.loads((self.root / run_gates.RESULT_FILE).read_text(encoding="utf-8"))


class Results(GateCase):
    def test_all_passing_is_pass(self) -> None:
        self.write(all_gates())
        code, output = self.run_main("full")
        self.assertEqual(0, code)
        self.assertIn("RESULT: PASS (10 checks)", output)

    def test_one_failure_is_fail_and_shows_the_tool_output(self) -> None:
        self.write(all_gates(g4=gate(4, command=BAD)))
        code, output = self.run_main("full")
        self.assertEqual(1, code)
        self.assertIn("RESULT: FAIL (1 of 10 checks failed)", output)
        self.assertIn("--- 4 Security scan (repository) ---", output)
        self.assertIn("boom", output)
        self.assertIn("exit code 3", output)

    def test_gate_not_built_is_incomplete_not_pass(self) -> None:
        self.write(all_gates(g10=gate(10, command=None, note="stage 6")))
        code, output = self.run_main("full")
        self.assertEqual(2, code)
        self.assertIn("RESULT: INCOMPLETE", output)
        self.assertIn("NOT BUILT   stage 6", output)

    def test_failure_outranks_not_built(self) -> None:
        self.write(all_gates(g4=gate(4, command=BAD), g10=gate(10, command=None)))
        code, _ = self.run_main("full")
        self.assertEqual(1, code)

    def test_missing_tool_is_a_failure(self) -> None:
        self.write(all_gates(g3=gate(3, command="no-such-scanner-xyz --all")))
        code, output = self.run_main("full")
        self.assertEqual(1, code)
        self.assertIn("tool not installed: no-such-scanner-xyz", output)

    def test_timeout_is_a_failure(self) -> None:
        self.write(all_gates(g7=gate(7, command=SLOW, timeout=1)))
        code, output = self.run_main("full")
        self.assertEqual(1, code)
        self.assertIn("timed out after 1 seconds", output)

    def test_later_gates_still_run_after_a_failure(self) -> None:
        self.write(all_gates(g1=gate(1, command=BAD)))
        _, output = self.run_main("full")
        self.assertIn("10  Map gap check", output)


class SeveralCommands(GateCase):
    def test_all_commands_of_a_gate_must_pass(self) -> None:
        self.write(all_gates(g3=gate(3, command=[OK, OK])))
        code, _ = self.run_main("full")
        self.assertEqual(0, code)

    def test_second_command_failing_fails_the_gate(self) -> None:
        self.write(all_gates(g3=gate(3, command=[OK, BAD])))
        code, output = self.run_main("full")
        self.assertEqual(1, code)
        self.assertIn("--- 3 Secret scan (repository) ---", output)
        self.assertIn("boom", output)

    def test_empty_command_list_is_refused(self) -> None:
        self.write(all_gates(g3=gate(3, command=[])))
        code, output = self.run_main("full")
        self.assertEqual(1, code)
        self.assertIn("settings error", output)


class PartlyBuilt(GateCase):
    PARTLY = f'{PYTHON} -c "import sys; sys.exit(2)"'

    def test_a_check_that_reports_itself_partly_built_is_incomplete(self) -> None:
        self.write(
            all_gates(g10=gate(10, command=self.PARTLY, incomplete_exit_code=2, note="3 of 9 to come"))
        )
        code, output = self.run_main("full")
        self.assertEqual(2, code)
        self.assertIn("NOT BUILT   3 of 9 to come", output)
        self.assertIn("RESULT: INCOMPLETE", output)

    def test_without_the_setting_the_same_exit_code_is_a_failure(self) -> None:
        self.write(all_gates(g10=gate(10, command=self.PARTLY)))
        code, _ = self.run_main("full")
        self.assertEqual(1, code)

    def test_a_real_failure_still_fails(self) -> None:
        self.write(all_gates(g10=gate(10, command=BAD, incomplete_exit_code=2)))
        code, _ = self.run_main("full")
        self.assertEqual(1, code)


class Sets(GateCase):
    def test_fast_runs_only_the_fast_gates_in_order(self) -> None:
        self.write(all_gates())
        code, _ = self.run_main("fast")
        self.assertEqual(0, code)
        self.assertEqual([1, 2, 3, 6, 7], [check["number"] for check in self.saved()["checks"]])

    def test_full_runs_all_ten_in_order(self) -> None:
        self.write(all_gates())
        self.run_main("full")
        self.assertEqual(list(range(1, 11)), [check["number"] for check in self.saved()["checks"]])

    def test_a_failing_full_only_gate_does_not_affect_fast(self) -> None:
        self.write(all_gates(g4=gate(4, command=BAD)))
        code, _ = self.run_main("fast")
        self.assertEqual(0, code)


class Parts(GateCase):
    def test_part_without_code_is_reported_and_not_run(self) -> None:
        self.write(all_gates(g7=gate(7, part="api", command=BAD)))
        code, output = self.run_main("full")
        self.assertEqual(0, code)
        self.assertIn("NOTHING TO CHECK", output)
        self.assertEqual(["api", "mobile"], self.saved()["parts_without_code"])

    def test_part_with_code_runs_its_gates(self) -> None:
        self.add_code("api")
        self.write(all_gates(g7=gate(7, part="api", command=BAD)))
        code, output = self.run_main("full")
        self.assertEqual(1, code)
        self.assertIn("--- 7 Tests (api) ---", output)

    def test_part_with_code_but_no_gate_fails(self) -> None:
        """A new part cannot be added without its gates."""
        self.add_code("api", "mobile")
        self.write(all_gates(g7=gate(7, part="api")))
        code, output = self.run_main("full")
        self.assertEqual(1, code)
        self.assertIn("not configured for this part", output)
        row = next(c for c in self.saved()["checks"] if c["status"] == "FAIL")
        self.assertEqual((7, "mobile"), (row["number"], row["part"]))

    def test_parts_option_limits_the_run(self) -> None:
        self.add_code("api", "mobile")
        self.write(all_gates(g7=gate(7, part="api") + gate(7, part="mobile", command=BAD)))
        code, _ = self.run_main("full", "--parts", "api")
        self.assertEqual(0, code)

    def test_unknown_part_is_refused(self) -> None:
        self.write(all_gates())
        code, output = self.run_main("full", "--parts", "billing")
        self.assertEqual(1, code)
        self.assertIn("unknown part(s): billing", output)

    def test_parts_for_changed_files(self) -> None:
        self.write(all_gates())
        config = run_gates.load_config(self.config_file)
        self.assertEqual(["api"], run_gates.parts_for_files(config, ["api/app/main.py", "README.md"]))
        self.assertEqual([], run_gates.parts_for_files(config, ["docs/specs/SPEC-001-x.md"]))
        self.assertEqual(["api", "mobile"], run_gates.parts_for_files(config, ["mobile/App.tsx", "api/x.py"]))


class Settings(GateCase):
    def assert_settings_error(self, text: str, expected: str) -> None:
        self.write(text)
        code, output = self.run_main("full")
        self.assertEqual(1, code)
        self.assertIn("settings error", output)
        self.assertIn(expected, output)

    def test_a_gate_cannot_be_left_out(self) -> None:
        self.assert_settings_error(all_gates(g3=""), "missing: 3 (Secret scan)")

    def test_a_gate_cannot_be_renamed(self) -> None:
        renamed = gate(3).replace("Secret scan", "Secret scan (optional)")
        self.assert_settings_error(all_gates(g3=renamed), "'name' must be exactly")

    def test_command_and_status_together_are_refused(self) -> None:
        both = gate(3) + 'status = "not built"\n'
        self.assert_settings_error(all_gates(g3=both), "give either 'command' or 'status'")

    def test_only_not_built_is_an_allowed_status(self) -> None:
        skipped = gate(3, command=None).replace("not built", "skip")
        self.assert_settings_error(all_gates(g3=skipped), "the only status allowed")

    def test_unknown_part_in_a_gate(self) -> None:
        self.assert_settings_error(all_gates(g7=gate(7, part="billing")), "unknown part")

    def test_duplicate_entry(self) -> None:
        self.assert_settings_error(all_gates(g3=gate(3) + gate(3)), "listed twice")

    def test_missing_settings_file(self) -> None:
        code, output = self.run_main("full")
        self.assertEqual(1, code)
        self.assertIn("settings file not found", output)


class SavedResult(GateCase):
    def test_result_file_records_the_run(self) -> None:
        self.write(all_gates(g4=gate(4, command=BAD)))
        self.run_main("full")
        saved = self.saved()
        self.assertEqual("full", saved["set"])
        self.assertEqual("FAIL", saved["result"])
        failed = [check for check in saved["checks"] if check["status"] == "FAIL"]
        self.assertEqual(1, len(failed))
        self.assertIn("boom", failed[0]["output"])


class RealSettings(unittest.TestCase):
    def test_the_repository_settings_load(self) -> None:
        config = run_gates.load_config(run_gates.DEFAULT_CONFIG)
        self.assertEqual(set(run_gates.GATES), {entry.number for entry in config.entries})
        self.assertIn("devtool_kit", config.parts)

    def test_fast_set_matches_the_decision_record(self) -> None:
        self.assertEqual({1, 2, 3, 6, 7}, set(run_gates.FAST_GATES))


if __name__ == "__main__":
    unittest.main()
