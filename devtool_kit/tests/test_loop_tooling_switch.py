"""Tests for the switch that lets the loop's builder change the tooling.

The CTO decided (design decisions, section 48) that the loop may build a spec
about the tooling while the tooling is still being built, and not afterwards.
The loop follows the guard's own setting, so there is one switch for both.

The loop scripts are run by the workflow runtime, not by Python, so these
tests read their text.

Run from the repository root:
    python3.12 devtool_kit/run_unittests.py
"""

from __future__ import annotations

import re
import sys
import tomllib
import unittest
from pathlib import Path

KIT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(KIT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from repo_files import repo_file

import guards
import loop_step

LOOPS = {
    "dev-loop.js": ("buildRules", "phase('Plan')"),
    "ci-fix-loop.js": ("fixRules", "for (let round = 0;"),
}
SETTING_LINE = re.compile(r'^tooling_changes\s*=\s*"allow"\s*$')


class Switch(unittest.TestCase):
    def test_the_loop_reads_the_guards_own_setting(self) -> None:
        settings = tomllib.loads((KIT / "guards.toml").read_text(encoding="utf-8"))
        self.assertIn(settings["tooling_changes"], ("allow", "ask"))
        # The guard reads that same setting.
        self.assertIn('"tooling_changes"', (KIT / "guards.py").read_text(encoding="utf-8"))
        self.assertIn(guards.tooling_decision(), (guards.ALLOW, guards.ASK))
        for name, (_, first_work) in LOOPS.items():
            text = repo_file(f".claude/workflows/{name}").read_text(encoding="utf-8")
            if name == "dev-loop.js":
                # The development loop reads it as one job of its first step (SPEC-005), which reads that file.
                read = "'prepare', 0, ['spec', 'branch', 'tooling', 'size'],"
                self.assertIn(
                    "grep -m1 '^tooling_changes'", (KIT / "loop_step.py").read_text(encoding="utf-8")
                )
                self.assertIn("guards.toml", (KIT / "loop_step.py").read_text(encoding="utf-8"))
            else:
                read = "await run(`grep -m1 '^tooling_changes' devtool_kit/guards.toml`"
            self.assertEqual(1, text.count(read), name)
            # Read before anything is built or fixed.
            self.assertLess(text.index(read), text.index(first_work), name)

    def test_only_a_clear_allow_opens_it(self) -> None:
        for name in LOOPS:
            text = repo_file(f".claude/workflows/{name}").read_text(encoding="utf-8")
            # Closed until shown otherwise, and opened in one place only.
            self.assertEqual(1, text.count("let toolingOpen = false"), name)
            self.assertEqual(2, len(re.findall(r"(?m)^\s*(?:let )?toolingOpen = ", text)), name)
            if name == "dev-loop.js":
                # The step cuts the setting out of its line; only an exact "allow" opens it.
                self.assertEqual(
                    1,
                    text.count(
                        "toolingOpen = preparedJob('tooling').exit_code === 0 && preparedJob('tooling').value === 'allow'"
                    ),
                    name,
                )
                self.assertEqual("allow", loop_step.tooling_value('tooling_changes = "allow"'))
                for line in ('tooling_changes = "allowed"', 'tooling_changes = "allow" # for now', "", "x"):
                    self.assertNotEqual("allow", loop_step.tooling_value(line), line)
                continue
            self.assertEqual(1, text.count("toolingOpen = toolingSetting.exit_code === 0 && "), name)
            self.assertIn(
                r"""/^tooling_changes\s*=\s*"allow"\s*$/.test(toolingSetting.output.trim().split('\n').pop())""",
                text,
                name,
            )
        # The same pattern, tried on what the setting's line can look like.
        self.assertRegex('tooling_changes = "allow"', SETTING_LINE)
        self.assertRegex('tooling_changes="allow"  ', SETTING_LINE)
        for line in (
            'tooling_changes = "ask"',
            'tooling_changes = "allowed"',
            'tooling_changes = "allow" # for now',
            "tooling_changes = allow",
            '# tooling_changes = "allow"',
            'other = "allow"',
            "",
        ):
            self.assertNotRegex(line, SETTING_LINE)

    def test_the_rule_given_to_the_builder_follows_the_switch(self) -> None:
        for name, (rules, _) in LOOPS.items():
            text = repo_file(f".claude/workflows/{name}").read_text(encoding="utf-8")
            self.assertIn(
                "const TOOLING_CLOSED = 'You may not change devtool_kit/, .claude/ or .github/.'", text, name
            )
            self.assertIn(
                "const toolingRule = () => (toolingOpen ? TOOLING_OPEN : TOOLING_CLOSED)", text, name
            )
            # Open is still narrow: only where the spec calls for it, never to ease a check.
            opened = text[text.index("const TOOLING_OPEN = ") : text.index("const toolingRule = ")]
            self.assertIn("only where the spec itself calls for it", opened, name)
            self.assertIn(
                "never to make a check, a gate, a guard, a reviewer or a test easier to pass", opened, name
            )
            # The rules are worked out when they are used, so they see the switch as it was read.
            self.assertEqual(1, text.count(f"const {rules} = () => `"), name)
            body = text[text.index(f"const {rules} = () => `") :]
            body = body[: body.index("`\n\n")]
            self.assertEqual(1, body.count("${toolingRule()}"), name)
            # No rule about the tooling is left written out, apart from the two constants.
            self.assertNotIn("devtool_kit/, .claude/", body, name)
            self.assertNotRegex(text, r"\$\{(BUILD_RULES|FIX_RULES)\}", name)
            self.assertGreaterEqual(text.count(f"${{{rules}()}}"), 1, name)
            # The spec itself stays closed to the builder, whatever the switch says.
            self.assertRegex(body, r"(or change the spec|may not change the spec)", name)


if __name__ == "__main__":
    unittest.main()
