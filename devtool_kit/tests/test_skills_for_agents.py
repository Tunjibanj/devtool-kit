"""Tests for SPEC-007: each agent is given the skills its job needs.

The loop scripts and the agent files are read as text, since the workflow
runtime and the agents are not run from Python.

Run from the repository root:
    python3.12 devtool_kit/run_unittests.py
"""

from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from repo_files import repo_file

SKILLS = ".claude/skills/"
KARPATHY = f"{SKILLS}karpathy-guidelines/SKILL.md"
FASTAPI = f"{SKILLS}fastapi/SKILL.md"
SUPABASE = f"{SKILLS}supabase/SKILL.md"
POSTGRES = f"{SKILLS}supabase-postgres-best-practices/SKILL.md"
CLOUD_RUN = f"{SKILLS}cloud-run-basics/SKILL.md"
IAM = f"{SKILLS}cloud-run-basics/references/iam-security.md"

LOOPS = {"dev-loop.js": "buildRules", "ci-fix-loop.js": "fixRules"}
AGENTS = ("task", "security", "spec", "test", "payments")


def rule_items(name: str) -> list[str]:
    """The list items of a loop's rules, each joined onto one line."""
    text = repo_file(f".claude/workflows/{name}").read_text(encoding="utf-8")
    start = text.index(f"const {LOOPS[name]} = () => `")
    body = text[start:]
    body = body[: body.index("`\n\n")].replace("\\`", "`")  # a backtick in a template is escaped
    items: list[str] = []
    for line in body.split("\n"):
        if line.startswith("- "):
            items.append(line[2:].strip())
        elif items and line.startswith("  ") and line.strip():
            items[-1] += " " + line.strip()
    return items


def agent_text(role: str) -> str:
    return repo_file(f".claude/agents/{role}-reviewer.md").read_text(encoding="utf-8")


def agent_items(role: str) -> list[str]:
    items: list[str] = []
    for line in agent_text(role).split("\n"):
        if line.startswith("- "):
            items.append(line[2:].strip())
        elif items and line.startswith("  ") and line.strip():
            items[-1] += " " + line.strip()
    return items


def items_with(items: list[str], *needles: str) -> list[str]:
    return [i for i in items if all(n in i for n in needles)]


def without_paths(item: str) -> str:
    """An item with every skill path taken out, so a condition must be written in its own words."""
    return re.sub(r"\.claude/skills/[\w./-]+", "<skill>", item)


def items_with_condition(items: list[str], files: tuple[str, ...], condition: str) -> list[str]:
    """Items that name every file and, outside those paths, state the condition."""
    return [i for i in items_with(items, *files) if condition in without_paths(i)]


class Skills(unittest.TestCase):
    def test_builders_are_told_which_skills_to_read(self) -> None:
        # example: SPEC-007 AC-1 (docs/examples/specs)
        wanted = (
            ((KARPATHY,), "Before writing code"),
            ((FASTAPI,), "changing a file in `api/`"),
            ((SUPABASE, POSTGRES), "changing a file in `supabase/`"),
            ((CLOUD_RUN,), "Cloud Run"),
        )
        for name in LOOPS:
            items = rule_items(name)
            for files, condition in wanted:
                found = items_with_condition(items, files, condition)
                self.assertEqual(1, len(found), f"{name}: {files} {condition}")
            asks = items_with(items, "could_not_do", "ask", "not report the work as done")
            self.assertEqual(1, len(asks), name)

    def test_skills_are_guidance_only_for_builders(self) -> None:
        # example: SPEC-007 AC-1 (docs/examples/specs)
        for name in LOOPS:
            found = items_with(
                rule_items(name),
                "guidance only",
                "the spec win",
                "hosted Supabase project",
                "MCP",
                "migration files in `supabase/`",
                "local stack",
            )
            self.assertEqual(1, len(found), name)
            self.assertNotIn(SKILLS, found[0], name)

    def test_builders_have_the_five_rules_for_less_code(self) -> None:
        # example: SPEC-007 AC-2 (docs/examples/specs)
        starts = (
            "Use what already exists",
            "In a bug fix, find every place",
            "Code that is moved or merged keeps",
            "Never cut, to make the change smaller",
            "A shortcut with a known limit",
        )
        for name in LOOPS:
            items = rule_items(name)
            positions = []
            for start in starts:
                found = [n for n, i in enumerate(items) if i.startswith(start)]
                self.assertEqual(1, len(found), f"{name}: {start}")
                positions.append(found[0])
            self.assertEqual(sorted(positions), positions, name)
            self.assertIn("`shortcut: <the limit>, <when to upgrade>`", items[positions[4]], name)
            first = items[positions[0]]
            self.assertLess(first.index("this project's own code"), first.index("standard library"), name)
            self.assertLess(first.index("standard library"), first.index("already depends on"), name)

    def test_the_task_reviewer_preloads_the_guidelines(self) -> None:
        # example: SPEC-007 AC-3 (docs/examples/specs)
        text = agent_text("task")
        head = text.split("\n---\n", 1)[0]
        self.assertEqual(1, len(re.findall(r"(?m)^skills:\s*$", head)))
        listed = re.search(r"(?m)^skills:\s*\n((?:\s+- .*\n?)+)", head)
        assert listed is not None
        self.assertEqual(
            ["karpathy-guidelines"], [x.strip()[2:].strip() for x in listed.group(1).splitlines()]
        )
        self.assertEqual(
            1,
            len(items_with_condition(agent_items("task"), (FASTAPI,), "the change is in `api/`")),
        )

    def test_the_security_reviewer_reads_the_skills_for_its_areas(self) -> None:
        # example: SPEC-007 AC-4 (docs/examples/specs)
        items = agent_items("security")
        self.assertEqual(1, len(items_with_condition(items, (SUPABASE,), "the change is in `supabase/`")))
        self.assertEqual(1, len(items_with_condition(items, (IAM,), "Cloud Run")))
        self.assertEqual(1, len(items_with(items, "dependency-risk audit", "library")))

    def test_the_spec_reviewer_reads_cloud_run_for_deployment_specs(self) -> None:
        # example: SPEC-007 AC-5 (docs/examples/specs)
        self.assertEqual(1, len(items_with_condition(agent_items("spec"), (CLOUD_RUN,), "Cloud Run")))

    def test_no_agent_gains_a_tool_and_every_named_skill_exists(self) -> None:
        # example: SPEC-007 AC-6 (docs/examples/specs)
        for role in AGENTS:
            text = agent_text(role)
            head = text.split("\n---\n", 1)[0]
            self.assertIn("tools: Read, Grep, Glob\n", head, role)
            self.assertEqual(role == "task", "\nskills:" in head, role)
        for role in ("test", "payments"):
            self.assertNotIn(SKILLS, agent_text(role), role)
        # Only the Karpathy guidelines ship with the kit; the stack skills are suggested, read if installed.
        self.assertTrue(repo_file(KARPATHY).is_file(), KARPATHY)

    def test_a_builder_that_stops_with_a_reason_reaches_the_cto(self) -> None:
        # example: SPEC-007 AC-7 (docs/examples/specs)
        text = repo_file(".claude/workflows/dev-loop.js").read_text(encoding="utf-8")
        helper = "const stoppedWith = result => (result && !result.done && result.could_not_do) || ''"
        self.assertEqual(1, text.count(helper))
        # Builder of a task: stops at once, the reason in full, before the next round.
        builder = text[text.index("if (!built || !built.done) {") :]
        builder = builder[: builder.index("    // Gate: the fast set.")]
        self.assertIn("const stopped = stoppedWith(built)", builder)
        self.assertIn("the builder stopped and did not finish: ${stopped}", builder)
        self.assertIn("entry.failed = stopped ?", builder)
        self.assertIn("history.push(entry)", builder)
        # The break is guarded by the reason; a builder with no reason still reaches continue.
        self.assertEqual(1, builder.count("break"))
        self.assertRegex(builder, r"if \(stopped\) break\n\s*continue\n")
        self.assertLess(builder.index("history.push(entry)"), builder.index("if (stopped) break"))
        # A task that did not pass has its blocked report written from that history.
        self.assertRegex(
            text, r"else \{\n\s*blocked\.push\(task\.id\)\n\s*await writeBlocked\(task, history\)"
        )
        # Fixer of the whole change.
        whole = text[text.index("const fixed = await agent(") :]
        whole = whole[: whole.index("const entry = {")]
        self.assertIn("const stopped = stoppedWith(fixed)", whole)
        self.assertRegex(whole, r"(?s)if \(stopped\) \{.*?wholeHistory\.push\(\{.*?\}\)\n\s*break\n\s*\}")
        self.assertIn("the fixer stopped and did not finish: ${stopped}", whole)
        self.assertIn("detail: stopped", whole)
        self.assertEqual(1, whole.count("break"))
        # The stop reaches the blocked report of the whole change.
        self.assertRegex(text, r"if \(!ready\) \{\n\s*await writeBlocked\(wholeTask, wholeHistory\)")
        # The helper is used in exactly those two places, besides its definition.
        self.assertEqual(2, text.count("stoppedWith("))


if __name__ == "__main__":
    unittest.main()
