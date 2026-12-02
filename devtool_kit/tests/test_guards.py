"""Tests for guards.py.

Run from the repository root:
    python3.12 devtool_kit/run_unittests.py
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

KIT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(KIT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_check_spec import SpecCase, build

import guards

# A folder that is no repository: these checks read the command's text, not the repository.
NOT_A_REPOSITORY = Path(tempfile.gettempdir())

ALLOW, ASK, DENY = guards.ALLOW, guards.ASK, guards.DENY
# Sample text for the suppression tests is assembled here, so that this file
# does not itself contain the comments the guards and scanners look for.
HUSH = {
    "semgrep": "# no" + "semgrep: some.rule",
    "noqa": "x = 1  # no" + "qa",
    "types": "x = f()  # type" + ": ignore",
    "skip": "@pytest.mark." + "skip",
    "jest": "it." + "skip('later', () => {})",
    "ts": "// @ts-" + "ignore",
}


class Strict:
    """Run a test with tooling changes set to ask, whatever guards.toml says today."""

    def setUp(self) -> None:
        super().setUp()  # type: ignore[misc]
        patcher = mock.patch.object(guards, "tooling_decision", return_value=guards.ASK)
        patcher.start()
        self.addCleanup(patcher.stop)  # type: ignore[attr-defined]
        remote = mock.patch.object(guards, "remote_has_main", return_value=True)
        remote.start()
        self.addCleanup(remote.stop)  # type: ignore[attr-defined]


class EditCase(Strict, SpecCase):
    def setUp(self) -> None:
        super().setUp()
        self.repo = self.root / "repo"
        (self.repo / "docs" / "specs").mkdir(parents=True)

    def file(self, relative: str, text: str) -> Path:
        path = self.repo / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def edit(self, relative: str, old: str, new: str, **extra: object) -> str:
        tool_input = {"file_path": str(self.repo / relative), "old_string": old, "new_string": new}
        tool_input.update(extra)
        return guards.decide_edit(tool_input, self.repo)[0]

    def write_tool(self, relative: str, content: str) -> str:
        return guards.decide_edit({"file_path": str(self.repo / relative), "content": content}, self.repo)[0]


class SpecApproval(EditCase):
    SPEC = "docs/specs/SPEC-001-cancel-an-order.md"

    def test_editing_the_body_of_a_draft_is_allowed(self) -> None:
        self.file(self.SPEC, build())
        self.assertEqual(ALLOW, self.edit(self.SPEC, "frees the time slot", "releases the time slot"))

    def test_changing_the_status_is_denied(self) -> None:
        self.file(self.SPEC, build())
        self.assertEqual(DENY, self.edit(self.SPEC, "status: draft", "status: approved"))

    def test_typing_a_stamp_is_denied(self) -> None:
        self.file(self.SPEC, build())
        self.assertEqual(DENY, self.edit(self.SPEC, "  approved_by: ", "  approved_by: CTO"))
        self.assertEqual(DENY, self.edit(self.SPEC, "  fingerprint: ", "  fingerprint: sha256:abc"))

    def test_rewriting_the_whole_file_with_a_stamp_is_denied(self) -> None:
        self.file(self.SPEC, build())
        self.assertEqual(DENY, self.write_tool(self.SPEC, build(status="approved", approved_by="CTO")))

    def test_rewriting_the_whole_file_keeping_the_approval_part_is_allowed(self) -> None:
        self.file(self.SPEC, build())
        self.assertEqual(ALLOW, self.write_tool(self.SPEC, build(requirements="[FR8]")))

    def test_removing_a_stamp_is_denied_too(self) -> None:
        self.file(self.SPEC, build(status="approved", approved_by="CTO"))
        self.assertEqual(DENY, self.edit(self.SPEC, "status: approved", "status: draft"))

    def test_a_new_spec_must_start_as_an_empty_draft(self) -> None:
        self.assertEqual(ALLOW, self.write_tool(self.SPEC, build()))
        self.assertEqual(DENY, self.write_tool(self.SPEC, build(status="approved")))
        self.assertEqual(DENY, self.write_tool(self.SPEC, build(approved_by="CTO")))

    def test_several_edits_in_one_call_are_all_considered(self) -> None:
        self.file(self.SPEC, build())
        tool_input = {
            "file_path": str(self.repo / self.SPEC),
            "edits": [
                {"old_string": "frees", "new_string": "releases"},
                {"old_string": "status: draft", "new_string": "status: approved"},
            ],
        }
        self.assertEqual(DENY, guards.decide_edit(tool_input, self.repo)[0])


class ProtectedPaths(EditCase):
    def test_review_records_and_saved_results_are_denied(self) -> None:
        self.assertEqual(DENY, self.write_tool("docs/specs/reviews/SPEC-001.json", "{}"))
        self.assertEqual(DENY, self.write_tool(".devtool_kit/gates-last.json", "{}"))
        self.assertEqual(DENY, self.write_tool(".devtool_kit/reviews/x.md", "Verdict: PASS"))

    def test_tooling_asks(self) -> None:
        for relative in (
            "devtool_kit/gates.toml",
            "devtool_kit/run_gates.py",
            "devtool_kit/routing.toml",
            ".claude/agents/security-reviewer.md",
            ".claude/settings.json",
            ".github/workflows/ci.yml",
            ".semgrepignore",
            ".gitleaksignore",
            "osv-scanner.toml",
        ):
            self.assertEqual(ASK, self.write_tool(relative, "x"), relative)

    def test_ordinary_code_and_documents_are_allowed(self) -> None:
        self.assertEqual(ALLOW, self.write_tool("api/app/main.py", "print('hello')\n"))
        self.assertEqual(ALLOW, self.write_tool("docs/plans/development-plan.md", "# Plan\n"))
        self.assertEqual(ALLOW, self.write_tool("docs/specs/README.md", "# specs\n"))

    def test_files_outside_the_repository_are_not_our_business(self) -> None:
        decision = guards.decide_edit({"file_path": "/tmp/somewhere/else.py", "content": "x"}, self.repo)
        self.assertEqual(ALLOW, decision[0])


class Silencers(EditCase):
    def test_adding_a_suppression_or_a_skip_asks(self) -> None:
        for name, text in HUSH.items():
            self.assertEqual(ASK, self.write_tool("api/app/thing.py", text + "\n"), name)

    def test_keeping_an_existing_one_is_allowed(self) -> None:
        self.file("api/app/thing.py", HUSH["noqa"] + "\ny = 2\n")
        self.assertEqual(ALLOW, self.edit("api/app/thing.py", "y = 2", "y = 3"))

    def test_removing_one_is_allowed(self) -> None:
        self.file("api/app/thing.py", HUSH["noqa"] + "\n")
        self.assertEqual(ALLOW, self.edit("api/app/thing.py", HUSH["noqa"], "x = 1"))

    def test_adding_a_second_one_asks(self) -> None:
        self.file("api/app/thing.py", HUSH["noqa"] + "\ny = 2\n")
        self.assertEqual(ASK, self.edit("api/app/thing.py", "y = 2", "y = 2  # no" + "qa"))


GOOD_PYPROJECT = """
[tool.mypy]
strict = true

[tool.coverage.run]
source = ["app"]

[tool.coverage.report]
fail_under = 80

[tool.ruff]
line-length = 110

[tool.ruff.lint]
select = ["E", "F", "S"]

[tool.ruff.lint.per-file-ignores]
"tests/*" = ["S101"]
"""


class QualitySettings(EditCase):
    FILE = "api/pyproject.toml"

    def after(self, addition: str, replace: tuple[str, str] | None = None) -> str:
        text = GOOD_PYPROJECT.replace(*replace) if replace else GOOD_PYPROJECT
        return self.write_tool(self.FILE, text + addition)

    def test_a_sound_configuration_is_allowed(self) -> None:
        self.assertEqual(ALLOW, self.write_tool(self.FILE, GOOD_PYPROJECT))

    def test_asserts_in_tests_is_the_one_exception_that_needs_no_confirmation(self) -> None:
        self.assertEqual(set(), guards.config_weakenings(GOOD_PYPROJECT, "pyproject.toml"))

    def test_leaving_code_out_of_coverage_asks(self) -> None:
        self.assertEqual(
            ASK, self.after("", ('source = ["app"]', 'source = ["app"]\nomit = ["app/hard.py"]'))
        )
        self.assertEqual(
            ASK, self.after("", ("fail_under = 80", 'fail_under = 80\nexclude_also = ["def .*"]'))
        )

    def test_lowering_the_coverage_floor_asks(self) -> None:
        self.assertEqual(ASK, self.after("", ("fail_under = 80", "fail_under = 60")))
        self.assertEqual(ALLOW, self.after("", ("fail_under = 80", "fail_under = 90")))

    def test_excusing_code_from_type_checking_asks(self) -> None:
        self.assertEqual(
            ASK, self.after('\n[[tool.mypy.overrides]]\nmodule = "app.x"\nignore_errors = true\n')
        )
        self.assertEqual(ASK, self.after("", ("strict = true", 'strict = true\nexclude = ["app/x.py"]')))
        self.assertEqual(ASK, self.after("", ("strict = true", "strict = false")))

    def test_undoing_part_of_strict_type_checking_asks(self) -> None:
        self.assertEqual(
            ASK, self.after("", ("strict = true", "strict = true\ndisallow_untyped_defs = false"))
        )
        self.assertEqual(
            ASK, self.after("", ("strict = true", 'strict = true\ndisable_error_code = ["arg-type"]'))
        )
        self.assertEqual(
            ALLOW, self.after("", ("strict = true", "strict = true\nwarn_unused_ignores = true"))
        )

    def test_leaving_files_out_of_linting_asks(self) -> None:
        self.assertEqual(
            ASK, self.after("", ("line-length = 110", 'line-length = 110\nextend-exclude = ["app/x.py"]'))
        )

    def test_switching_a_lint_rule_off_asks(self) -> None:
        self.assertEqual(
            ASK, self.after("", ('select = ["E", "F", "S"]', 'select = ["E", "F", "S"]\nignore = ["S105"]'))
        )
        self.assertEqual(
            ASK, self.after("", ('"tests/*" = ["S101"]', '"tests/*" = ["S101"]\n"app/*" = ["S101"]'))
        )
        self.assertEqual(ASK, self.after("", ('"tests/*" = ["S101"]', '"tests/*" = ["S101", "S105"]')))

    def test_only_a_new_weakening_asks(self) -> None:
        self.file(self.FILE, GOOD_PYPROJECT.replace("fail_under = 80", "fail_under = 60"))
        unchanged = GOOD_PYPROJECT.replace("fail_under = 80", "fail_under = 60") + "\n# a comment\n"
        self.assertEqual(ALLOW, self.write_tool(self.FILE, unchanged))

    def test_the_reason_names_what_was_weakened(self) -> None:
        text = GOOD_PYPROJECT.replace('source = ["app"]', 'source = ["app"]\nomit = ["app/hard.py"]')
        reason = guards.decide_edit({"file_path": str(self.repo / self.FILE), "content": text}, self.repo)[1]
        self.assertIn("left out of the coverage measurement", reason)

    def test_ruff_toml_is_checked_too(self) -> None:
        self.assertEqual(ASK, self.write_tool("web/ruff.toml", '[lint]\nignore = ["E501"]\n'))


class FirstUpload(unittest.TestCase):
    """Pushing main is refused, except the first upload to an empty repository."""

    def decide(self, command: str, remote: bool | None) -> str:
        with mock.patch.object(guards, "remote_has_main", return_value=remote):
            return guards.decide_bash(command, NOT_A_REPOSITORY, "main")[0]

    def test_first_upload_to_an_empty_repository_is_allowed(self) -> None:
        self.assertEqual(ALLOW, self.decide("git push origin main", remote=False))

    def test_once_the_remote_has_main_it_is_refused(self) -> None:
        self.assertEqual(DENY, self.decide("git push origin main", remote=True))

    def test_if_the_remote_cannot_be_reached_it_is_refused(self) -> None:
        self.assertEqual(DENY, self.decide("git push origin main", remote=None))

    def test_a_force_push_is_refused_even_as_a_first_upload(self) -> None:
        self.assertEqual(DENY, self.decide("git push --force origin main", remote=False))


class Shell(Strict, unittest.TestCase):
    def decide(self, command: str, branch: str = "feature/order") -> str:
        return guards.decide_bash(command, NOT_A_REPOSITORY, branch)[0]

    def test_pushing_a_feature_branch_is_allowed(self) -> None:
        self.assertEqual(ALLOW, self.decide("git push -u origin feature/order"))
        self.assertEqual(ALLOW, self.decide("git push"))

    def test_pushing_to_main_is_denied(self) -> None:
        self.assertEqual(DENY, self.decide("git push origin main"))
        self.assertEqual(DENY, self.decide("git push origin HEAD:main"))
        self.assertEqual(DENY, self.decide("git push", branch="main"))
        self.assertEqual(DENY, self.decide("cd api && git push origin master"))

    def test_a_push_is_judged_by_its_own_words_not_by_what_follows_it(self) -> None:
        # The loop's own last step: push the feature branch, then open a pull request into main.
        loop = (
            'git push -u origin tooling/apply-lessons && gh pr create --base main --title "SPEC-006: x" '
            "--body-file report.md"
        )
        self.assertEqual(ALLOW, self.decide(loop, branch="tooling/apply-lessons"))
        # The same, as the loop hands it over: inside the text given to the start-and-wait script.
        wrapped = (
            "python3.12 devtool_kit/loop_command.py start --id a-1 <<'LOOP_COMMAND_END_a-1'\n\n( "
            + loop
            + '\n); echo "LOOP_EXIT_CODE[a-1]=$?"\nLOOP_COMMAND_END_a-1'
        )
        self.assertEqual(ALLOW, self.decide(wrapped, branch="tooling/apply-lessons"))
        for harmless in (
            "git push -u origin feature/x; gh pr edit 7 --base main",
            "git push origin feature/x | cat; echo merged into main",
            "git push origin feature/x\ngit log main..HEAD",
            "git fetch origin main && git push origin feature/x",
            "rm -f old.txt && git push origin feature/x",
        ):
            self.assertEqual(ALLOW, self.decide(harmless), harmless)

    def test_a_push_to_main_is_denied_wherever_it_stands_in_the_line(self) -> None:
        for bad in (
            "echo ready && git push origin main",
            "git push origin feature/x && git push origin main",
            "git push origin feature/x; git push origin HEAD:master",
            "gh pr create --base feature/x && git push origin main",
            "git push origin feature/x\ngit push origin main",
            "git push \\\n  origin main",
            "git -C api push origin main",
        ):
            self.assertEqual(DENY, self.decide(bad), bad)
        # On main itself, a bare push is a push to main, whatever else is on the line.
        self.assertEqual(DENY, self.decide("git push && gh pr create --base feature/x", branch="main"))
        # A force is refused in any of the pushes, and only a push can be a force-push.
        self.assertEqual(DENY, self.decide("git push origin feature/x && git push -f origin feature/y"))
        self.assertEqual(DENY, self.decide("echo hi; git push --force-with-lease origin feature/x"))
        self.assertEqual(ALLOW, self.decide("git branch -f old new"))

    def test_force_push_is_denied(self) -> None:
        self.assertEqual(DENY, self.decide("git push --force origin feature/order"))
        self.assertEqual(DENY, self.decide("git push -f"))
        self.assertEqual(DENY, self.decide("git push --force-with-lease"))

    def test_merging_and_approving_pull_requests_is_denied(self) -> None:
        self.assertEqual(DENY, self.decide("gh pr merge 12 --squash"))
        self.assertEqual(DENY, self.decide("gh api -X PUT repos/o/r/pulls/12/merge"))
        self.assertEqual(DENY, self.decide("gh pr review 12 --approve"))

    def test_opening_and_reading_pull_requests_is_allowed(self) -> None:
        self.assertEqual(ALLOW, self.decide("gh pr create --title x --body-file report.md"))
        self.assertEqual(ALLOW, self.decide("gh pr view 12 --json state"))
        self.assertEqual(ALLOW, self.decide("gh pr review 12 --comment -b note"))

    def test_the_merge_command_always_asks_and_its_check_does_not(self) -> None:
        self.assertEqual(ASK, self.decide("python3.12 devtool_kit/merge_" + "pr.py merge 12"))
        self.assertEqual(ALLOW, self.decide("python3.12 devtool_kit/merge_" + "pr.py check 12"))

    def test_bypassing_git_hooks_is_denied(self) -> None:
        self.assertEqual(DENY, self.decide("git commit --no-verify -m x"))
        self.assertEqual(DENY, self.decide("git config core.hooksPath /dev/null"))

    def test_our_own_scripts_run_freely(self) -> None:
        for command in (
            "python3.12 devtool_kit/run_gates.py full",
            "python3.12 devtool_kit/check_spec.py docs/specs/SPEC-001-x.md",
            "python3.12 devtool_kit/review_records.py add docs/specs/SPEC-001-x.md --report-file /tmp/r.txt",
            "python3.12 devtool_kit/independent_review.py spec docs/specs/SPEC-001-x.md",
            "python3.12 -m unittest discover -s devtool_kit/tests",
            "cd /repo && python3.12 devtool_kit/run_unittests.py 2>&1 | tail -5",
        ):
            self.assertEqual(ALLOW, self.decide(command), command)

    def test_reading_and_committing_tooling_is_allowed(self) -> None:
        self.assertEqual(ALLOW, self.decide("git add devtool_kit/ .claude/ && git commit -m x"))
        self.assertEqual(ALLOW, self.decide("git diff main -- devtool_kit/gates.toml"))
        self.assertEqual(ALLOW, self.decide("cat devtool_kit/gates.toml | head -5"))

    def test_writing_tooling_from_the_shell_asks(self) -> None:
        for command in (
            "sed -i '' 's/PASS/FAIL/' devtool_kit/run_gates.py",
            "echo 'x' > devtool_kit/gates.toml",
            "rm .claude/agents/security-reviewer.md",
            "python3 -c \"open('devtool_kit/gates.toml','w').write('')\"",
            "git checkout main -- devtool_kit/routing.toml",
            "cp /tmp/ci.yml .github/workflows/ci.yml",
            "sed -i '' 's/draft/approved/' docs/specs/SPEC-001-x.md",
        ):
            self.assertEqual(ASK, self.decide(command), command)

    def test_writing_records_from_the_shell_is_denied(self) -> None:
        self.assertEqual(DENY, self.decide("echo '{}' > docs/specs/reviews/SPEC-001.json"))
        self.assertEqual(DENY, self.decide("rm -rf .devtool_kit/reviews"))
        self.assertEqual(
            DENY, self.decide("python3.12 devtool_kit/run_gates.py full > .devtool_kit/gates-last.json")
        )

    def test_ordinary_commands_are_allowed(self) -> None:
        for command in (
            "ls -la",
            "uv run pytest api/tests",
            "npm test",
            "rm -rf api/.pytest_cache",
            "git status",
            "ls devtool_kit 2>/dev/null",
        ):
            self.assertEqual(ALLOW, self.decide(command), command)


class UnderDevelopment(SpecCase):
    """While guards.toml says allow, tooling changes go ahead; nothing else is relaxed."""

    def setUp(self) -> None:
        super().setUp()
        patcher = mock.patch.object(guards, "tooling_decision", return_value=guards.ALLOW)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.repo = self.root / "repo"
        (self.repo / "docs" / "specs").mkdir(parents=True)

    def write_tool(self, relative: str, content: str) -> str:
        return guards.decide_edit({"file_path": str(self.repo / relative), "content": content}, self.repo)[0]

    def shell(self, command: str) -> str:
        return guards.decide_bash(command, self.repo, "feature/x")[0]

    def test_tooling_changes_are_allowed(self) -> None:
        self.assertEqual(ALLOW, self.write_tool("devtool_kit/gates.toml", "x"))
        self.assertEqual(ALLOW, self.write_tool(".claude/agents/task-reviewer.md", "x"))
        self.assertEqual(ALLOW, self.shell("sed -i '' 's/a/b/' devtool_kit/run_gates.py"))

    def test_everything_else_is_guarded_as_before(self) -> None:
        self.assertEqual(DENY, self.write_tool("docs/specs/reviews/SPEC-001.json", "{}"))
        self.assertEqual(DENY, self.write_tool("docs/specs/SPEC-001-x.md", build(status="approved")))
        self.assertEqual(ASK, self.write_tool("api/app/x.py", HUSH["noqa"] + "\n"))
        self.assertEqual(ASK, self.write_tool("devtool_kit/x.py", HUSH["skip"] + "\n"))
        self.assertEqual(DENY, self.shell("gh pr merge 1"))
        self.assertEqual(DENY, self.shell("git push origin main"))
        self.assertEqual(ASK, self.shell("sed -i '' 's/draft/approved/' docs/specs/SPEC-001-x.md"))


class ToolingSetting(SpecCase):
    def setting(self, text: str | None) -> str:
        path = self.root / "guards.toml"
        if text is not None:
            path.write_text(text, encoding="utf-8")
        return guards.tooling_decision(path)

    def test_only_the_word_allow_allows(self) -> None:
        self.assertEqual(ALLOW, self.setting('tooling_changes = "allow"\n'))
        self.assertEqual(ASK, self.setting('tooling_changes = "ask"\n'))
        self.assertEqual(ASK, self.setting('tooling_changes = "yes"\n'))
        self.assertEqual(ASK, self.setting("tooling_changes = true\n"))

    def test_missing_or_broken_settings_mean_ask(self) -> None:
        self.assertEqual(ASK, self.setting(None))
        self.assertEqual(ASK, self.setting("this is not toml ==="))


class HookProtocol(unittest.TestCase):
    def call(self, event: object) -> str:
        result = subprocess.run(
            [sys.executable, str(KIT / "guards.py")],
            input=event if isinstance(event, str) else json.dumps(event),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(0, result.returncode, result.stderr)
        return result.stdout.strip()

    def test_allow_prints_nothing(self) -> None:
        self.assertEqual("", self.call({"tool_name": "Bash", "tool_input": {"command": "ls"}}))
        self.assertEqual("", self.call({"tool_name": "Read", "tool_input": {"file_path": "x"}}))

    def test_deny_and_ask_use_the_hook_format(self) -> None:
        denied = json.loads(self.call({"tool_name": "Bash", "tool_input": {"command": "gh pr merge 3"}}))
        self.assertEqual("deny", denied["hookSpecificOutput"]["permissionDecision"])
        self.assertEqual("PreToolUse", denied["hookSpecificOutput"]["hookEventName"])
        # A product file in a repository of its own, so that the only reason to ask is the silencer.
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            event = {"tool_name": "Write", "tool_input": {"file_path": str(root / "api" / "x.py")}}
            event["tool_input"]["content"] = "x = 1\n"
            self.assertEqual(ALLOW, guards.decide(event, root)[0])
            event["tool_input"]["content"] = HUSH["noqa"]
            decision, reason = guards.decide(event, root)
        self.assertEqual("ask", decision)
        asked = json.loads(guards.respond(decision, reason))
        self.assertEqual("ask", asked["hookSpecificOutput"]["permissionDecision"])
        self.assertEqual("PreToolUse", asked["hookSpecificOutput"]["hookEventName"])

    def test_a_broken_request_is_denied_not_waved_through(self) -> None:
        denied = json.loads(self.call("this is not json"))
        self.assertEqual("deny", denied["hookSpecificOutput"]["permissionDecision"])


if __name__ == "__main__":
    unittest.main()
