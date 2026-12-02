"""Tests for SPEC-005, a change to product code needs an approved spec.

Run from the repository root:
    python3.12 devtool_kit/run_unittests.py
"""

from __future__ import annotations

import io
import os
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

KIT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(KIT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_check_spec import build

import check_change_has_spec

TAG_PREFIX = "# proves: "
TAG_APPROVED = TAG_PREFIX + "SPEC-001 AC-1"
DEPENDENCY_FILES = (
    "pyproject.toml",
    "uv.lock",
    "package.json",
    "package-lock.json",
    "pnpm-lock.yaml",
    "yarn.lock",
)


OLD_TEST = "def test_old():\n    " + TAG_PREFIX + "SPEC-001 AC-2\n    pass\n"


class RepoCase(unittest.TestCase):
    """A small git repository: main holds two specs (one approved, one draft)."""

    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root)
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.email", "t@example.com")
        self.git("config", "user.name", "t")
        self.git("config", "commit.gpgsign", "false")
        self.write("docs/specs/SPEC-001-a.md", build(spec_id="SPEC-001", status="approved"))
        self.write("docs/specs/SPEC-002-b.md", build(spec_id="SPEC-002", status="draft"))
        self.write("api/app/old.py", "x = 1\n")
        self.write("api/app/keep.py", "k = 1\n")
        self.write("api/tests/test_old.py", OLD_TEST)
        self.commit("start")
        self.git("checkout", "-q", "-b", "feature")

    def git(self, *args: str) -> str:
        done = subprocess.run(["git", *args], cwd=self.root, capture_output=True, text=True, check=True)
        return done.stdout

    def write(self, name: str, text: str) -> None:
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def commit(self, message: str = "change") -> None:
        self.git("add", "-A")
        self.git("commit", "-q", "-m", message)

    def run_check(self, actor: str | None = None) -> tuple[int, str]:
        env = {k: v for k, v in os.environ.items() if k != "GITHUB_ACTOR"}
        if actor is not None:
            env["GITHUB_ACTOR"] = actor
        out = io.StringIO()
        with mock.patch.dict(os.environ, env, clear=True), redirect_stdout(out):
            code = check_change_has_spec.main([], root=self.root)
        return code, out.getvalue()


class ProductCode(RepoCase):
    def test_product_code_without_a_spec_fails(self) -> None:
        # example: SPEC-005 AC-1 (docs/examples/specs)
        self.write("api/app/new.py", "y = 1\n")
        code, out = self.run_check()
        self.assertEqual(1, code)  # new, not tracked
        self.assertIn("api/app/new.py", out)

        self.git("add", "-A")
        self.commit()
        code, out = self.run_check()
        self.assertEqual(1, code)  # committed
        self.assertIn("api/app/new.py", out)

        self.write("api/app/old.py", "x = 2\n")
        code, out = self.run_check()
        self.assertEqual(1, code)  # altered, not committed
        self.assertIn("api/app/old.py", out)

        self.commit()
        self.git("rm", "-q", "api/app/old.py")
        self.commit()
        code, out = self.run_check()
        self.assertEqual(1, code)  # removed
        self.assertIn("api/app/old.py", out)

        self.git("mv", "api/app/keep.py", "api/app/moved.py")
        self.commit()
        code, out = self.run_check()
        self.assertEqual(1, code)  # renamed: both names count
        self.assertIn("api/app/moved.py", out)
        self.assertIn("api/app/keep.py", out)

    def test_a_new_test_tagged_for_an_approved_spec_passes(self) -> None:
        # example: SPEC-005 AC-2 (docs/examples/specs)
        self.write("api/app/new.py", "y = 1\n")
        self.write("api/tests/test_new.py", f"def test_new():\n    {TAG_APPROVED}\n    pass\n")
        self.assertEqual(0, self.run_check()[0])  # untracked
        self.commit()
        self.assertEqual(0, self.run_check()[0])  # committed

    def test_a_tag_that_does_not_count_does_not_pass(self) -> None:
        # example: SPEC-005 AC-2 (docs/examples/specs)
        self.write("api/app/new.py", "y = 1\n")
        cases = {
            "draft spec": TAG_PREFIX + "SPEC-002 AC-1",
            "no such spec": "# proves: " + "SPEC-009 AC-1",
            "no such criterion": "# proves: " + "SPEC-001 AC-99",
        }
        for label, tag in cases.items():
            self.write("api/tests/test_new.py", f"def test_new():\n    {tag}\n    pass\n")
            self.assertEqual(1, self.run_check()[0], label)
        # a tag already on main, in an unchanged line of a test file
        self.write("api/tests/test_new.py", "def test_new():\n    pass\n")
        self.write("api/tests/test_old.py", OLD_TEST + "\n\n")
        self.assertEqual(1, self.run_check()[0])
        # a tag added in a product file, and one in a document
        self.write("api/tests/test_old.py", OLD_TEST)
        self.write("api/app/new.py", f"y = 1\n{TAG_APPROVED}\n")
        self.write("docs/notes.md", f"{TAG_APPROVED}\n")
        code, out = self.run_check()
        self.assertEqual(1, code)
        self.assertIn("api/app/new.py", out)

    def test_a_tag_added_to_an_existing_test_file_counts(self) -> None:
        # example: SPEC-005 AC-2 (docs/examples/specs)
        self.write("api/app/new.py", "y = 1\n")
        self.write(
            "api/tests/test_old.py",
            OLD_TEST + "\n\ndef test_b():\n    " + TAG_APPROVED + "\n    pass\n",
        )
        self.assertEqual(0, self.run_check()[0])


class Exempt(RepoCase):
    def test_documents_and_tooling_need_no_spec(self) -> None:
        # example: SPEC-005 AC-3 (docs/examples/specs)
        self.write("docs/guide.md", "hello\n")
        self.write("README.md", "hello\n")
        self.write("devtool_kit/tool.py", "z = 1\n")
        self.write(".claude/agents/a.md", "x\n")
        self.write(".github/workflows/ci.yml", "x\n")
        self.write("CLAUDE.md", "x\n")
        code, out = self.run_check()
        self.assertEqual(0, code, out)
        self.write("newfolder/thing.txt", "x\n")
        code, out = self.run_check()
        self.assertEqual(1, code)
        self.assertIn("newfolder/thing.txt", out)

    def test_dependency_files_alone_need_no_spec(self) -> None:
        # example: SPEC-005 AC-4 (docs/examples/specs)
        for name in DEPENDENCY_FILES:
            self.write(f"api/{name}", "x\n")
        self.write("web/package.json", "{}\n")
        self.assertEqual(0, self.run_check("dependabot[bot]")[0])
        self.assertEqual(1, self.run_check()[0])
        self.assertEqual(1, self.run_check("someone")[0])
        self.assertEqual(1, self.run_check("dependabot")[0])
        self.write("api/app/other.py", "x\n")
        code, out = self.run_check("dependabot[bot]")
        self.assertEqual(1, code)
        self.assertIn("api/app/other.py", out)


class Measuring(RepoCase):
    def test_the_change_is_measured_against_main_and_fails_when_it_cannot_be(self) -> None:
        # example: SPEC-005 AC-5 (docs/examples/specs)
        # Work merged to main after the branch began is not part of the change.
        self.git("checkout", "-q", "main")
        self.write("api/app/merged_later.py", "m = 1\n")
        self.commit("later")
        self.git("checkout", "-q", "feature")
        self.write("docs/a.md", "x\n")
        code, out = self.run_check()
        self.assertEqual(0, code, out)

        # origin/main wins over main when it exists. Put it ahead of main, at a
        # commit that holds product code, so the choice changes the result.
        self.write("api/app/f1.py", "f = 1\n")
        self.commit("f1")
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.write("api/app/new.py", "y = 1\n")
        code, out = self.run_check()
        self.assertEqual(1, code)
        self.assertIn("new.py", out)
        self.assertNotIn("f1.py", out)
        self.assertNotIn("merged_later", out)

    def test_main_with_nothing_changed_passes_and_uncommitted_code_fails(self) -> None:
        # example: SPEC-005 AC-5 (docs/examples/specs)
        self.git("checkout", "-q", "main")
        self.assertEqual(0, self.run_check()[0])
        self.write("api/app/new.py", "y = 1\n")
        code, out = self.run_check()
        self.assertEqual(1, code)
        self.assertIn("api/app/new.py", out)
        self.write("api/tests/test_new.py", f"def test_new():\n    {TAG_APPROVED}\n    pass\n")
        self.assertEqual(0, self.run_check()[0])

    def test_no_main_fails_and_says_why(self) -> None:
        # example: SPEC-005 AC-5 (docs/examples/specs)
        self.git("branch", "-q", "-m", "main", "trunk")
        code, out = self.run_check()
        self.assertEqual(1, code)
        self.assertIn("neither origin/main nor main can be found", out)

    def test_git_that_cannot_be_asked_fails(self) -> None:
        # example: SPEC-005 AC-5 (docs/examples/specs)
        out = io.StringIO()
        with redirect_stdout(out):
            code = check_change_has_spec.main([], root=Path(tempfile.gettempdir()) / "no-such-folder-005")
        self.assertEqual(1, code)
        self.assertIn("FAIL", out.getvalue())

    def test_unreadable_routing_settings_fail(self) -> None:
        # example: SPEC-005 AC-5 (docs/examples/specs)
        self.write("docs/a.md", "x\n")
        broken = self.root / "broken.toml"
        broken.write_text("always = [", encoding="utf-8")
        out = io.StringIO()
        with redirect_stdout(out):
            code = check_change_has_spec.main(["--config", str(broken)], root=self.root)
        self.assertEqual(1, code)
        self.assertIn("routing", out.getvalue())

    def test_a_folder_that_is_not_a_repository_fails(self) -> None:
        # example: SPEC-005 AC-5 (docs/examples/specs)
        empty = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, empty)
        out = io.StringIO()
        with redirect_stdout(out):
            code = check_change_has_spec.main([], root=empty)
        self.assertEqual(1, code)
        self.assertIn("FAIL", out.getvalue())


class Gate(unittest.TestCase):
    def test_the_spec_gate_runs_the_check(self) -> None:
        # example: SPEC-005 AC-6 (docs/examples/specs)
        settings = tomllib.loads((KIT / "gates.toml").read_text(encoding="utf-8"))
        (gate,) = [g for g in settings["gate"] if g["number"] == 6]
        self.assertEqual(
            [
                "python3.12 devtool_kit/check_spec.py",
                "python3.12 devtool_kit/check_line_limits.py",
                "python3.12 devtool_kit/check_change_has_spec.py",
            ],
            gate["command"],
        )


if __name__ == "__main__":
    unittest.main()
