"""Tests for SPEC-003: evidence that a part passed its gates is kept and
reused while its files have not changed.

Each test works in a small git repository of its own, with two product parts
and gates that note in a log that they ran.

Run from the repository root:
    python3.12 devtool_kit/run_unittests.py
"""

from __future__ import annotations

import io
import json
import os
import re
import shutil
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

import repo_files
from repo_files import repo_file
from test_pr_report import ReportCase
from test_run_gates import gate

import ci_status
import evidence
import pr_report
import run_gates
import status

PYTHON = sys.executable
REUSABLE = (1, 2, 7, 8)

# What each gate of the small repository runs: it notes its name in a log, fails if
# told to, and can write test results or change a file, as a real gate might.
ACT = """
import os
import sys
from pathlib import Path

name, *options = sys.argv[1:]
with open("ran.log", "a", encoding="utf-8") as log:
    log.write(name + "\\n")
for option in options:
    kind, _, value = option.partition("=")
    if kind == "results":
        target = Path(".devtool_kit/test-results") / (value + ".xml")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            '<testsuite><testcase name="test_' + value + '_thing" classname="tests.test_' + value + '"/></testsuite>',
            encoding="utf-8",
        )
    elif kind == "touch":
        Path(value).write_text("changed while the gates were running\\n", encoding="utf-8")
    elif kind == "needs":
        sys.path.insert(0, os.environ["DEVTOOL_KIT_FOR_TESTS"])
        import check_criteria

        passed = [o.name for o in check_criteria.load_results(Path(".devtool_kit/test-results")) if o.status == "passed"]
        if value not in passed:
            print("no passing result for " + value)
            sys.exit(1)
if Path("fail-" + name).exists():
    print("told to fail")
    sys.exit(1)
"""

PARTS = """
[parts.alpha]
paths = ["alpha/"]
code_marker = "alpha/marker"
also_reads = ["shared/extra.txt"]

[parts.beta]
paths = ["beta/"]
code_marker = "beta/marker"

[parts.kit]
paths = ["devtool_kit/"]
code_marker = "kit-has-no-code-here"
also_reads = [".github/", ".claude/", "docs/specs/TEMPLATE.md"]
"""


def act(name: str, *options: str) -> str:
    return " ".join([PYTHON, "tools/act.py", name, *options])


class EvidenceCase(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.root)
        self.put("tools/act.py", ACT)
        # The gate that reads test results uses the real results reader.
        os.environ["DEVTOOL_KIT_FOR_TESTS"] = str(KIT)
        self.addCleanup(os.environ.pop, "DEVTOOL_KIT_FOR_TESTS", None)
        self.put(".gitignore", ".devtool_kit/\n*.log\nfail-*\nignored/\n")
        for part in ("alpha", "beta"):
            self.put(f"{part}/marker", "")
            self.put(f"{part}/code.py", f"# {part}\n")
        self.put("shared/extra.txt", "read by alpha's gates\n")
        self.put("devtool_kit/check.py", "# a check script\n")
        self.put(".github/workflows/ci.yml", "name: CI\n")
        self.put(".github/dependabot.yml", "version: 2\n")
        self.put(".claude/agents/reviewer.md", "instructions\n")
        self.put("docs/specs/TEMPLATE.md", "# template\n")
        self.put("docs/notes.md", "a document\n")
        self.config = self.root / "gates.toml"
        self.write_config()
        self.git("init", "-q", "-b", "main")
        self.commit("start")

    def write_config(self, **replace: str) -> None:
        blocks = []
        for part in ("alpha", "beta"):
            blocks += [
                gate(1, part, act(f"lint-{part}")),
                gate(2, part, act(f"types-{part}")),
                gate(5, part, act(f"deps-{part}")),
                gate(7, part, act(f"tests-{part}", f"results={part}")),
                gate(8, part, act(f"coverage-{part}")),
            ]
        blocks += [
            gate(3, command=act("secrets")),
            gate(4, command=act("security")),
            gate(6, command=act("specs")),
            gate(9, command=act("criteria", "needs=test_alpha_thing")),
            gate(10, command=act("gaps")),
        ]
        text = PARTS + "\n".join(blocks)
        for old, new in replace.items():
            self.assertIn(old, text)
            text = text.replace(old, new)
        self.config.write_text(text, encoding="utf-8")

    def put(self, relative: str, text: str) -> None:
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def git(self, *arguments: str) -> str:
        result = subprocess.run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *arguments],
            cwd=self.root,
            check=True,
            capture_output=True,
            text=True,
        )
        return result.stdout.strip()

    def commit(self, message: str) -> str:
        self.git("add", "-A")
        self.git("commit", "-q", "-m", message)
        return self.git("rev-parse", "HEAD")

    def gates(self, *arguments: str) -> tuple[int, str]:
        """Run the gates on the parts alpha and beta. The log of what ran starts empty each time."""
        (self.root / "ran.log").unlink(missing_ok=True)
        output = io.StringIO()
        with redirect_stdout(output):
            code = run_gates.main(
                [*arguments, "--parts", "alpha,beta", "--config", str(self.config)], root=self.root
            )
        return code, output.getvalue()

    def ran(self) -> list[str]:
        log = self.root / "ran.log"
        return log.read_text(encoding="utf-8").split() if log.is_file() else []

    def fingerprint(self, part: str = "alpha") -> str:
        config = run_gates.load_config(self.config)
        return evidence.fingerprint(self.root, config.parts[part].paths, config.parts[part].also_reads)

    def record(self, part: str = "alpha") -> Path:
        return self.root / ".devtool_kit" / "evidence" / part / "evidence.json"

    def saved(self, part: str = "alpha") -> dict[str, object]:
        data = json.loads(self.record(part).read_text(encoding="utf-8"))
        assert isinstance(data, dict)
        return data

    def rows(self) -> dict[tuple[int, str], dict[str, object]]:
        result = json.loads((self.root / ".devtool_kit" / "gates-last.json").read_text(encoding="utf-8"))
        return {(check["number"], check["part"]): check for check in result["checks"]}


class Fingerprint(EvidenceCase):
    def test_fingerprint_changes_with_the_part_what_it_reads_the_tooling_or_the_pipeline(self) -> None:
        # example: SPEC-003 AC-1 (docs/examples/specs)
        seen = {self.fingerprint()}
        self.assertRegex(self.fingerprint(), r"^sha256:[0-9a-f]{64}$")
        self.assertEqual(self.fingerprint(), self.fingerprint())

        def changed(what: str) -> None:
            value = self.fingerprint()
            self.assertNotIn(value, seen, what)
            seen.add(value)

        self.put("alpha/code.py", "# alpha, changed\n")
        changed("a file in the part's folder is changed")
        self.put("alpha/new.py", "# new\n")
        changed("a file is added")
        (self.root / "alpha" / "new.py").unlink()
        self.assertEqual(
            3, len(seen | {self.fingerprint()}), "removing the added file gives the value before it"
        )
        (self.root / "alpha" / "code.py").unlink()
        changed("a file is removed")
        self.put("alpha/code.py", "# alpha, changed\n")
        (self.root / "alpha" / "code.py").rename(self.root / "alpha" / "renamed.py")
        changed("a file is renamed, its content the same")
        self.put("shared/extra.txt", "changed\n")
        changed("a file listed as also_reads changes")
        self.put("devtool_kit/check.py", "# a check script, changed\n")
        changed("a file under devtool_kit/ changes")
        self.put("devtool_kit/more.toml", "x = 1\n")
        changed("a file is added under devtool_kit/")
        self.put(".github/workflows/ci.yml", "name: CI\n# changed\n")
        changed("the pipeline file changes")
        self.put("pyproject.toml", "[tool.mypy]\nstrict = false\n")
        changed("a settings file a tool looks for at the root appears")
        (self.root / "alpha" / "link").symlink_to("renamed.py")
        changed("a link is added")
        (self.root / "alpha" / "link").unlink()
        (self.root / "alpha" / "link").symlink_to("marker")
        changed("the link is pointed elsewhere")
        # The runner's own command prints exactly these values, one line for each part.
        output = io.StringIO()
        with redirect_stdout(output):
            code = run_gates.main(["fingerprint", "--config", str(self.config)], root=self.root)
        self.assertEqual(0, code)
        self.assertEqual(
            [f"{part} {self.fingerprint(part)}" for part in ("alpha", "beta", "kit")],
            output.getvalue().strip().split("\n"),
        )
        # Committing changes nothing: the value is of the files, not of their history.
        before = self.fingerprint()
        self.commit("all of it")
        self.assertEqual(before, self.fingerprint())

    def test_fingerprint_ignores_other_parts_documents_and_ignored_files(self) -> None:
        # example: SPEC-003 AC-2 (docs/examples/specs)
        before = self.fingerprint("alpha")
        self.put("beta/code.py", "# beta, changed\n")
        self.put("beta/new.py", "# new\n")
        self.put("docs/notes.md", "a document, changed\n")
        self.put("docs/specs/TEMPLATE.md", "# template, changed\n")
        self.put("shared/other.txt", "next to the listed file, not listed\n")
        self.put(".github/dependabot.yml", "version: 3\n")
        self.put(".claude/agents/reviewer.md", "changed\n")
        self.put("alpha/build.log", "ignored by git\n")
        self.put("ignored/anything.py", "ignored by git\n")
        self.put("README.md", "at the root\n")
        self.assertEqual(before, self.fingerprint("alpha"))

        # The tooling part's list, in the real settings.
        self.assertEqual((".github/", ".claude/", "docs/specs/TEMPLATE.md"), repo_files.listed())
        real = run_gates.load_config(run_gates.DEFAULT_CONFIG)
        self.assertEqual(
            (".github/", ".claude/", "docs/specs/TEMPLATE.md"), real.parts["devtool_kit"].also_reads
        )
        # The product's parts are connected, so each lists all the others: a change to one checks them all.
        product = ["api", "mobile", "admin", "web", "supabase"]
        self.assertEqual([*product, "devtool_kit"], list(real.parts))
        for name in product:
            self.assertEqual((f"{name}/",), real.parts[name].paths)
            self.assertEqual(
                tuple(f"{other}/" for other in product if other != name), real.parts[name].also_reads, name
            )
        # With that list, a change to the template or to any file in the two folders counts.
        seen = {self.fingerprint("kit")}
        for file in ("docs/specs/TEMPLATE.md", ".github/dependabot.yml", ".claude/agents/reviewer.md"):
            self.put(file, "changed again\n")
            self.assertNotIn(self.fingerprint("kit"), seen, file)
            seen.add(self.fingerprint("kit"))
        self.put(".claude/skills/new/SKILL.md", "a new file in a listed folder\n")
        self.assertNotIn(self.fingerprint("kit"), seen)
        latest = self.fingerprint("kit")
        self.put("docs/specs/SPEC-009-other.md", "another document\n")
        self.put("docs/notes.md", "changed once more\n")
        self.put("alpha/code.py", "# a product part\n")
        self.assertEqual(latest, self.fingerprint("kit"))


class Connected(unittest.TestCase):
    """A change to one part checks every part connected to it (design decisions, section 46)."""

    def setUp(self) -> None:
        self.config = run_gates.load_config(run_gates.DEFAULT_CONFIG)
        self.product = ["api", "mobile", "admin", "web", "supabase"]

    def test_a_change_to_any_product_part_checks_every_product_part(self) -> None:
        for name in self.product:
            self.assertEqual(self.product, run_gates.parts_for_files(self.config, [f"{name}/src/x.py"]), name)
        # The tooling is not product code: it is left alone, and it leaves the product alone.
        self.assertEqual(
            ["devtool_kit"], run_gates.parts_for_files(self.config, ["devtool_kit/run_gates.py"])
        )
        self.assertEqual(["devtool_kit"], run_gates.parts_for_files(self.config, [".claude/agents/x.md"]))
        self.assertEqual(["devtool_kit"], run_gates.parts_for_files(self.config, [".github/dependabot.yml"]))
        # A document touches no part.
        self.assertEqual([], run_gates.parts_for_files(self.config, ["docs/lessons.md", "README.md"]))

    def test_every_product_part_has_the_same_fingerprint_inputs(self) -> None:
        for name in self.product:
            part = self.config.parts[name]
            self.assertEqual({f"{other}/" for other in self.product}, {*part.paths, *part.also_reads}, name)


class ConnectedParts(EvidenceCase):
    def test_a_change_to_one_part_reruns_the_part_that_reads_it(self) -> None:
        self.write_config(**{'paths = ["beta/"]\n': 'paths = ["beta/"]\nalso_reads = ["alpha/"]\n'})
        self.gates("full")
        self.put("alpha/code.py", "# alpha, changed\n")
        self.gates("full")
        self.assertIn("tests-alpha", self.ran())
        self.assertIn("tests-beta", self.ran(), "beta reads alpha, so it is checked again")
        # The other way round it is not: alpha does not read beta in this small repository.
        self.put("beta/code.py", "# beta, changed\n")
        self.gates("full")
        self.assertIn("tests-beta", self.ran())
        self.assertNotIn("tests-alpha", self.ran())


class Reuse(EvidenceCase):
    def test_matching_evidence_is_reused_and_the_gates_do_not_run(self) -> None:
        # example: SPEC-003 AC-3 (docs/examples/specs)
        code, _ = self.gates("full")
        self.assertEqual(0, code)
        self.assertEqual(15, len(self.ran()))
        commit = self.git("rev-parse", "HEAD")

        code, printed = self.gates("full")
        self.assertEqual(0, code, printed)
        ran = self.ran()
        for part in ("alpha", "beta"):
            for name in ("lint", "types", "tests", "coverage"):
                self.assertNotIn(f"{name}-{part}", ran)
        rows = self.rows()
        for part in ("alpha", "beta"):
            for number in REUSABLE:
                row = rows[(number, part)]
                self.assertEqual("REUSED", row["status"], (number, part))
                self.assertEqual(commit, row["reused_from"])
                self.assertEqual(f"evidence from commit {commit[:10]}", row["detail"])
        self.assertIn("RESULT: PASS (15 checks)", printed)
        self.assertIn("Reused: 8 of 15 checks", printed)
        result = json.loads((self.root / ".devtool_kit" / "gates-last.json").read_text(encoding="utf-8"))
        self.assertEqual("PASS", result["result"])

    def test_evidence_for_other_files_or_fewer_gates_is_not_reused(self) -> None:
        # example: SPEC-003 AC-4 (docs/examples/specs)
        self.gates("full")
        self.put("alpha/code.py", "# alpha, changed\n")
        self.gates("full")
        ran = self.ran()
        for name in ("lint-alpha", "types-alpha", "tests-alpha", "coverage-alpha"):
            self.assertIn(name, ran)
        self.assertNotIn("lint-beta", ran, "beta did not change, so it is still reused")
        self.assertEqual("PASS", self.rows()[(1, "alpha")]["status"])
        self.assertEqual("REUSED", self.rows()[(1, "beta")]["status"])

        # Evidence from a fast run covers the fast gates only, so a full run runs the part.
        shutil.rmtree(self.root / ".devtool_kit" / "evidence")
        self.gates("fast")
        self.assertEqual({"1": "PASS", "2": "PASS", "7": "PASS"}, self.saved()["gates"])
        self.gates("full")
        ran = self.ran()
        for name in ("lint-alpha", "types-alpha", "tests-alpha", "coverage-alpha", "lint-beta"):
            self.assertIn(name, ran)
        # Evidence from a full run serves a fast run.
        self.assertEqual({"1": "PASS", "2": "PASS", "7": "PASS", "8": "PASS"}, self.saved()["gates"])
        self.gates("fast")
        self.assertEqual(["secrets", "specs"], self.ran())
        self.assertEqual("REUSED", self.rows()[(7, "alpha")]["status"])

    def test_evidence_is_saved_only_when_every_gate_ran_and_passed(self) -> None:
        # example: SPEC-003 AC-5 (docs/examples/specs)
        self.assertFalse(self.record().exists())
        self.gates("full")
        folder = self.record().parent
        self.assertEqual(
            ["evidence.json", "test-results.xml"], sorted(path.name for path in folder.iterdir())
        )
        self.assertEqual(
            {
                "part": "alpha",
                "fingerprint": self.fingerprint(),
                "commit": self.git("rev-parse", "HEAD"),
                "uncommitted_changes": False,
                "gates": {"1": "PASS", "2": "PASS", "7": "PASS", "8": "PASS"},
            },
            self.saved(),
        )
        # A run that reuses the evidence does not rewrite it.
        written = self.record().stat().st_mtime_ns
        self.gates("full")
        self.assertEqual(written, self.record().stat().st_mtime_ns)

        # One record for each part: a new run replaces it.
        self.put("alpha/code.py", "# alpha, changed and not committed\n")
        self.gates("full")
        self.assertEqual(
            ["evidence.json", "test-results.xml"], sorted(path.name for path in folder.iterdir())
        )
        self.assertEqual(self.fingerprint(), self.saved()["fingerprint"])
        self.assertIs(True, self.saved()["uncommitted_changes"])

        # A gate that is not built leaves nothing saved.
        shutil.rmtree(folder)
        self.write_config(**{gate(2, "alpha", act("types-alpha")): gate(2, "alpha", None)})
        self.gates("full")
        self.assertFalse(self.record().exists())
        self.assertTrue(self.record("beta").exists())
        self.write_config()

        # A file of the part changes while its gates run: no evidence.
        self.write_config(**{act("types-alpha"): act("types-alpha", "touch=alpha/code.py")})
        self.put("alpha/code.py", "# alpha, before the run\n")
        code, _ = self.gates("full")
        self.assertEqual(0, code)
        self.assertIn("coverage-alpha", self.ran())
        self.assertFalse(self.record().exists())

    def test_a_failed_gate_removes_the_parts_evidence(self) -> None:
        # example: SPEC-003 AC-6 (docs/examples/specs)
        self.gates("full")
        self.assertTrue(self.record().exists())
        self.put("fail-lint-alpha", "")
        code, _ = self.gates("full", "--fresh")
        self.assertEqual(1, code)
        self.assertFalse(self.record().exists())
        self.assertFalse(self.record().parent.exists())
        self.assertTrue(self.record("beta").exists(), "beta passed, so its evidence stays")
        (self.root / "fail-lint-alpha").unlink()

        # Also when another of the part's gates is not built, so that nothing could be reused or saved.
        self.gates("full")
        self.assertTrue(self.record().exists())
        self.write_config(**{gate(2, "alpha", act("types-alpha")): gate(2, "alpha", None)})
        self.put("fail-lint-alpha", "")
        self.gates("full")
        self.assertFalse(self.record().exists())
        (self.root / "fail-lint-alpha").unlink()
        self.write_config()

        # The dependency scan alone neither removes evidence nor prevents it being saved.
        self.put("fail-deps-alpha", "")
        code, printed = self.gates("full")
        self.assertEqual(1, code, printed)
        self.assertIn("RESULT: FAIL (1 of 15 checks failed)", printed)
        self.assertEqual("FAIL", self.rows()[(5, "alpha")]["status"])
        self.assertTrue(self.record().exists(), "saved although the dependency scan failed")
        self.assertNotIn("5", dict(self.saved())["gates"].keys())
        code, _ = self.gates("full")
        self.assertEqual(1, code)
        self.assertEqual("REUSED", self.rows()[(1, "alpha")]["status"])
        self.assertTrue(self.record().exists(), "kept although the dependency scan failed again")

    def test_reused_evidence_restores_the_test_results_for_the_criteria_check(self) -> None:
        # example: SPEC-003 AC-7 (docs/examples/specs)
        self.gates("full")
        results = self.root / ".devtool_kit" / "test-results"
        shutil.rmtree(results)
        code, printed = self.gates("full")
        self.assertEqual(0, code, printed)
        self.assertNotIn("tests-alpha", self.ran())
        self.assertTrue((results / "alpha.xml").is_file())
        self.assertTrue((results / "beta.xml").is_file())
        # The criteria gate of this run read a passing result for alpha's test.
        self.assertIn("criteria", self.ran())
        self.assertEqual("PASS", self.rows()[(9, "repository")]["status"])
        # And it fails when that result is truly absent, so the pass above means something.
        self.put("fail-tests-alpha", "")
        shutil.rmtree(results)
        self.write_config(**{act("tests-alpha", "results=alpha"): act("tests-alpha")})
        self.gates("full", "--fresh")
        self.assertEqual("FAIL", self.rows()[(9, "repository")]["status"])

    def test_unreadable_or_incomplete_evidence_is_ignored(self) -> None:
        # example: SPEC-003 AC-8 (docs/examples/specs)
        self.gates("full")
        good = self.record().read_text(encoding="utf-8")
        results = self.record().parent / "test-results.xml"
        good_results = results.read_text(encoding="utf-8")

        def assert_ignored(what: str) -> None:
            self.gates("full", "--no-save")
            self.assertIn("lint-alpha", self.ran(), what)
            self.assertEqual("PASS", self.rows()[(1, "alpha")]["status"], what)
            self.record().write_text(good, encoding="utf-8")
            results.write_text(good_results, encoding="utf-8")

        def with_record(**changes: object) -> None:
            data = json.loads(good)
            data.update(changes)
            self.record().write_text(json.dumps(data), encoding="utf-8")

        self.record().write_text("{ this is not JSON", encoding="utf-8")
        assert_ignored("not valid JSON")
        self.record().write_text("[]", encoding="utf-8")
        assert_ignored("not a record")
        with_record(gates={"1": "PASS", "2": "PASS", "7": "PASS"})
        assert_ignored("lacks a gate result")
        results.unlink()
        assert_ignored("lacks its test results file")
        for bad in ("FAIL", "NOT BUILT", "REUSED", "pass", "", None, True):
            with_record(gates={"1": "PASS", "2": bad, "7": "PASS", "8": "PASS"})
            assert_ignored(f"records {bad!r} for a gate it covers")
        results.write_text("these are not test results", encoding="utf-8")
        assert_ignored("test results that cannot be read")
        results.write_text("<testsuite></testsuite>", encoding="utf-8")
        assert_ignored("test results with no test in them")
        with_record(part="beta")
        assert_ignored("names another part")
        with_record(fingerprint="sha256:" + "0" * 64)
        assert_ignored("names another fingerprint")
        with_record(gates={"1": "PASS", "2": "PASS", "5": "PASS", "7": "PASS", "8": "PASS"})
        assert_ignored("claims to cover the dependency scan")
        with_record(commit=None)
        assert_ignored("has no commit")
        with_record(uncommitted_changes="no")
        assert_ignored("does not say whether there were uncommitted changes")

        # Untouched, it is reused: the cases above failed for the reason given.
        self.gates("full", "--no-save")
        self.assertNotIn("lint-alpha", self.ran())

    def test_fresh_runs_everything_and_no_save_leaves_evidence_alone(self) -> None:
        # example: SPEC-003 AC-9 (docs/examples/specs)
        self.gates("full")
        code, printed = self.gates("full", "--fresh")
        self.assertEqual(0, code)
        self.assertEqual(15, len(self.ran()))
        self.assertNotIn("REUSED", printed)
        shutil.rmtree(self.root / ".devtool_kit" / "evidence")
        self.gates("full", "--fresh")
        self.assertTrue(self.record().exists(), "a fresh run saves evidence afterwards")

        # --no-save: reuses what is there, saves nothing new, removes nothing.
        self.gates("full", "--no-save")
        self.assertEqual("REUSED", self.rows()[(1, "alpha")]["status"])
        shutil.rmtree(self.root / ".devtool_kit" / "evidence")
        code, _ = self.gates("full", "--no-save")
        self.assertEqual(0, code)
        self.assertEqual(15, len(self.ran()))
        self.assertFalse((self.root / ".devtool_kit" / "evidence").exists())
        self.gates("full")
        before = self.record().read_text(encoding="utf-8")
        self.put("fail-lint-alpha", "")
        code, _ = self.gates("full", "--fresh", "--no-save")
        self.assertEqual(1, code)
        self.assertEqual(before, self.record().read_text(encoding="utf-8"), "a failure removes nothing")

    def test_whole_repository_gates_and_the_dependency_scan_always_run(self) -> None:
        # example: SPEC-003 AC-10 (docs/examples/specs)
        self.gates("full")
        self.gates("full")
        self.assertEqual(
            ["deps-alpha", "deps-beta", "secrets", "security", "specs", "criteria", "gaps"], self.ran()
        )
        rows = self.rows()
        for number in (3, 4, 6, 9, 10):
            self.assertEqual("PASS", rows[(number, "repository")]["status"])
        for part in ("alpha", "beta"):
            self.assertEqual("PASS", rows[(5, part)]["status"])
        # The parts come first, each run or reused; then the repository's gates.
        self.gates("full", "--fresh")
        ran = self.ran()
        self.assertLess(ran.index("coverage-beta"), ran.index("secrets"))
        # A fast run does not run the dependency scan, reused or not.
        self.gates("fast")
        self.assertEqual(["secrets", "specs"], self.ran())
        self.gates("fast", "--fresh")
        self.assertNotIn("deps-alpha", self.ran())
        self.assertNotIn((5, "alpha"), self.rows())


class Committed(EvidenceCase):
    """Saved results that someone committed must never be believed."""

    def test_a_run_refuses_to_start_while_git_tracks_saved_results(self) -> None:
        self.gates("full")
        forged = self.saved()
        self.assertEqual(self.fingerprint(), forged["fingerprint"])
        # The folder is ignored, but a file can be added by force. This one says "passed".
        record = ".devtool_kit/evidence/alpha/evidence.json"
        self.git("add", "--force", record)
        self.commit("commit a record that says alpha passed")
        self.put("fail-lint-alpha", "")
        for arguments in (("full",), ("fast",), ("full", "--fresh"), ("full", "--no-save")):
            code, printed = self.gates(*arguments)
            self.assertEqual(1, code, arguments)
            self.assertEqual([], self.ran(), "no gate runs, so none can be reused")
            self.assertEqual(
                f"RESULT: FAIL (git tracks saved results, which must never be committed: {record})",
                printed.strip(),
            )
        # Test results are saved results too.
        results = ".devtool_kit/test-results/alpha.xml"
        self.git("rm", "-q", "--cached", record)
        self.git("add", "--force", results)
        self.commit("commit test results instead")
        code, printed = self.gates("full")
        self.assertEqual(1, code)
        self.assertIn(results, printed)
        # Once nothing is tracked there, the run goes ahead, and finds the real failure.
        self.git("rm", "-q", "--cached", results)
        self.commit("remove it")
        code, _ = self.gates("full", "--fresh")
        self.assertEqual(1, code)
        self.assertEqual("FAIL", self.rows()[(1, "alpha")]["status"])
        self.assertEqual([], evidence.tracked_results(self.root))

    def test_the_report_lists_a_commit_that_touched_the_saved_results(self) -> None:
        self.git("checkout", "-q", "-b", "feature/x")
        record = ".devtool_kit/evidence/alpha/evidence.json"
        self.put(record, "{}")
        self.git("add", "--force", record)
        added = self.commit("plant a record")[:7]
        listed = [
            line for line in pr_report.attention_section(self.root, "main") if "altered the tooling" in line
        ]
        self.assertEqual(1, len(listed))
        self.assertIn(f"`{added} plant a record`", listed[0])


class Shown(EvidenceCase):
    def test_reused_checks_are_shown_with_their_commit(self) -> None:
        # example: SPEC-003 AC-11 (docs/examples/specs)
        self.gates("full")
        commit = self.git("rev-parse", "HEAD")
        self.put("beta/code.py", "# beta, changed and not committed\n")
        self.gates("full")  # beta's evidence is now saved with uncommitted changes
        _, printed = self.gates("full")

        clean = f"evidence from commit {commit[:10]}"
        dirty = f"{clean}, saved with uncommitted changes"
        self.assertRegex(printed, rf"(?m)^ 1  Formatting and lint\s+alpha\s+REUSED   {re.escape(clean)}$")
        self.assertRegex(printed, rf"(?m)^ 1  Formatting and lint\s+beta\s+REUSED   {re.escape(dirty)}$")
        self.assertRegex(printed, r"(?m)^ 5  Dependency scan\s+alpha\s+PASS$")

        rows = self.rows()
        self.assertEqual(
            ("REUSED", commit, False),
            tuple(rows[(7, "alpha")][key] for key in ("status", "reused_from", "reused_uncommitted")),
        )
        self.assertEqual(
            ("REUSED", commit, True),
            tuple(rows[(7, "beta")][key] for key in ("status", "reused_from", "reused_uncommitted")),
        )
        self.assertEqual(
            ("PASS", "", False),
            tuple(rows[(5, "alpha")][k] for k in ("status", "reused_from", "reused_uncommitted")),
        )

        lines, _ = pr_report.gates_section(self.root)
        self.assertIn(f"| 7 | Tests | alpha | REUSED ({clean}) |", lines)
        self.assertIn(f"| 7 | Tests | beta | REUSED ({dirty}) |", lines)
        self.assertIn("| 5 | Dependency scan | alpha | PASS |", lines)
        # Even a record that lost its wording still says where the result came from.
        path = self.root / ".devtool_kit" / "gates-last.json"
        result = json.loads(path.read_text(encoding="utf-8"))
        for check in result["checks"]:
            check["detail"] = ""
        path.write_text(json.dumps(result), encoding="utf-8")
        lines, _ = pr_report.gates_section(self.root)
        self.assertIn(f"| 7 | Tests | beta | REUSED ({dirty}) |", lines)

    def test_pipeline_status_reader_handles_reused_checks(self) -> None:
        # example: SPEC-003 AC-12 (docs/examples/specs)
        self.gates("full")
        self.put("fail-deps-beta", "")
        code, printed = self.gates("full")
        self.assertEqual(1, code)
        log = "\n".join(
            f"gates\tRun the ten gates\t2026-11-27T10:00:00.0000000Z {line}" for line in printed.split("\n")
        )
        summary = ci_status.summarise(log, {"number": 7, "headRefName": "feature/x", "headRefOid": "abc"})

        failed = summary[
            summary.index("## Gates that failed") : summary.index("## Checks reused, not run again")
        ]
        self.assertEqual(1, failed.count("\n- "))
        self.assertRegex(failed, r"- 5  Dependency scan\s+beta\s+FAIL   exit code 1")
        self.assertNotIn("REUSED", failed)
        self.assertIn("RESULT: FAIL (1 of 15 checks failed)", failed)

        reused = summary[summary.index("## Checks reused, not run again") :].split("\n\n")[1]
        self.assertEqual(8, len(reused.split("\n")), reused)
        for part in ("alpha", "beta"):
            for name in ("Formatting and lint", "Type checking", "Tests", "Coverage at least 80%"):
                self.assertRegex(
                    reused, rf"- \d+  {re.escape(name)}\s+{part}\s+REUSED   evidence from commit"
                )


class Pipeline(unittest.TestCase):
    def setUp(self) -> None:
        self.text = repo_file(".github/workflows/ci.yml").read_text(encoding="utf-8")
        self.parts = list(run_gates.load_config(run_gates.DEFAULT_CONFIG).parts)

    def step(self, name: str) -> str:
        start = self.text.index(f"      - name: {name}\n")
        end = self.text.find("\n      - name: ", start + 1)
        return self.text[start : end if end != -1 else len(self.text)]

    def test_pipeline_reuses_from_main_only_and_runs_fresh_weekly(self) -> None:
        # example: SPEC-003 AC-13 (docs/examples/specs)
        self.assertEqual(["api", "mobile", "admin", "web", "supabase", "devtool_kit"], self.parts)
        # The key comes from the runner's own fingerprint command.
        fingerprints = self.step("Work out each part's fingerprint")
        self.assertIn("id: fingerprints", fingerprints)
        self.assertIn(
            'python3.12 devtool_kit/run_gates.py fingerprint > "$RUNNER_TEMP/fingerprints.txt"', fingerprints
        )
        self.assertIn(
            "          while read -r part value; do\n"
            '            echo "${part}=${value}" >> "$GITHUB_OUTPUT"\n'
            '          done < "$RUNNER_TEMP/fingerprints.txt"\n',
            fingerprints,
        )
        self.assertIn("set -euo pipefail", fingerprints)
        # What that command prints is one line for each part, its name and its fingerprint.
        output = io.StringIO()
        with redirect_stdout(output):
            self.assertEqual(0, run_gates.main(["fingerprint"]))
        printed = [line.split(" ") for line in output.getvalue().strip().split("\n")]
        self.assertEqual(self.parts, [line[0] for line in printed])
        values = dict(printed)
        for value in values.values():
            self.assertRegex(value, r"^sha256:[0-9a-f]{64}$")
        # The product's parts read the same files; the tooling reads others.
        self.assertEqual(1, len({values[name] for name in self.parts if name != "devtool_kit"}))
        self.assertNotEqual(values["api"], values["devtool_kit"])
        for part in self.parts:
            key = f"key: evidence-{part}-${{{{ steps.fingerprints.outputs.{part} }}}}"
            restore = self.step(f"Restore evidence ({part})")
            self.assertIn(
                f"uses: actions/cache/restore@{'55cc8345863c7cc4c66a329aec7e433d2d1c52a9'}", restore
            )
            self.assertIn(f"path: .devtool_kit/evidence/{part}\n", restore)
            self.assertIn(key, restore)
            save = self.step(f"Save evidence ({part})")
            self.assertIn("uses: actions/cache/save@55cc8345863c7cc4c66a329aec7e433d2d1c52a9", save)
            self.assertIn(f"path: .devtool_kit/evidence/{part}\n", save)
            self.assertIn(key, save)
            # Saved only on main, never for a pull request.
            self.assertEqual(
                [
                    "        if: >-",
                    "          !cancelled() && github.event_name != 'pull_request' && github.ref == 'refs/heads/main'",
                    f"          && steps.restore_{part}.outputs.cache-hit != 'true'",
                    f"          && hashFiles('.devtool_kit/evidence/{part}/evidence.json') != ''",
                ],
                save.split("\n")[1:5],
            )
            # Nothing but the path and the exact key is given to either step.
            for step in (restore, save):
                given = step[step.index("        with:\n") :].strip().split("\n")
                self.assertEqual(3, len(given), given)
            self.assertLess(self.text.index(restore), self.text.index("- name: Run the ten gates"))
            self.assertLess(self.text.index("- name: Run the ten gates"), self.text.index(save))
        # No fallback key anywhere, and no way of saving but those steps.
        self.assertNotIn("restore-keys", self.text)
        self.assertEqual(len(self.parts), self.text.count("uses: actions/cache/save@"))
        self.assertEqual(len(self.parts), self.text.count("uses: actions/cache/restore@"))
        self.assertNotRegex(self.text, r"uses: actions/cache@")

        # The run starts with no saved results: nothing in the checked-out code can stand in for them.
        empty = self.step("Start with no saved results")
        self.assertIn("        run: rm -rf .devtool_kit\n", empty)
        self.assertLess(self.text.index("uses: actions/checkout@"), self.text.index(empty))
        self.assertLess(self.text.index(empty), self.text.index("- name: Work out each part's fingerprint"))
        self.assertEqual(1, self.text.count("rm -rf"))

        # Pull requests save nothing; the weekly run and a run by hand reuse nothing.
        run = self.step("Run the ten gates")
        self.assertIn('pull_request) mode="--no-save" ;;', run)
        self.assertIn('schedule | workflow_dispatch) mode="--fresh" ;;', run)
        self.assertIn('*) mode="" ;;', run)
        self.assertIn('python3.12 devtool_kit/run_gates.py full "${mode}"', run)
        self.assertRegex(self.text, r'(?m)^  schedule:\n    - cron: "\d+ \d+ \* \* [0-6]"')
        self.assertRegex(self.text, r"(?m)^  workflow_dispatch:")
        self.assertRegex(self.text, r"(?m)^  pull_request:\n  push:\n    branches: \[main\]\n")

        # Read-only, and nothing deletes a cache entry.
        self.assertEqual(
            ["permissions:\n  contents: read\n"], re.findall(r"(?m)^permissions:\n(?:  .*\n)+", self.text)
        )
        self.assertEqual(1, self.text.count("permissions:"))
        for word in (
            "gh cache",
            "actions/cache/delete",
            "DELETE",
            "caches/",
            "gh api",
            "GITHUB_TOKEN",
            "secrets.",
        ):
            self.assertNotIn(word, self.text, word)

        # Every outside action is pinned to a full commit id.
        uses = re.findall(r"(?m)^\s*(?:-\s*)?uses:\s*(\S+)", self.text)
        self.assertEqual(self.text.count("uses:"), len(uses))
        self.assertEqual(15, len(uses))
        for action in uses:
            self.assertRegex(action, r"^[\w.-]+/[\w./-]+@[0-9a-f]{40}$", action)


class SessionStatus(ReportCase):
    def test_session_status_shows_the_latest_run_on_main(self) -> None:
        # example: SPEC-003 AC-14 (docs/examples/specs)
        runs = [
            {"conclusion": "failure", "status": "completed", "event": "push", "headSha": "a" * 40},
            {"conclusion": "success", "status": "completed", "event": "pull_request", "headSha": "b" * 40},
            {"conclusion": "success", "status": "completed", "event": "schedule", "headSha": "c" * 40},
            {
                "conclusion": "failure",
                "status": "completed",
                "event": "workflow_dispatch",
                "headSha": "d" * 40,
            },
        ]
        self.assertEqual(
            [
                "Pipeline on main: FAILED (commit aaaaaaaaaa)",
                "Last fresh pipeline run: passed (commit cccccccccc)",
            ],
            status.pipeline_lines(json.dumps(runs)),
        )
        self.assertEqual(
            [
                "Pipeline on main: passed (commit bbbbbbbbbb)",
                "Last fresh pipeline run: FAILED (commit dddddddddd)",
            ],
            status.pipeline_lines(json.dumps([runs[1], runs[3], runs[2]])),
        )
        running = {"conclusion": "", "status": "in_progress", "event": "push", "headSha": "e" * 40}
        self.assertEqual(
            [
                "Pipeline on main: still running (commit eeeeeeeeee)",
                "Last fresh pipeline run: none among the latest runs",
            ],
            status.pipeline_lines(json.dumps([running, runs[1]])),
        )
        self.assertEqual(["Pipeline on main: no run yet"], status.pipeline_lines("[]"))
        unknown = ["Pipeline on main: GitHub could not be asked, so its result is not known"]
        for answer in (None, "", "not JSON", "{}", '["text"]'):
            self.assertEqual(unknown, status.pipeline_lines(answer), answer)

        # In the status itself: the answer when there is one, and plain words when there is none.
        text = status.status(self.repo, github=json.dumps(runs))
        self.assertIn("Pipeline on main: FAILED (commit aaaaaaaaaa)\nLast fresh pipeline run: passed", text)
        self.assertIn(unknown[0], status.status(self.repo, github=None))
        # The question itself, with a stand-in for the gh command.
        answered = subprocess.CompletedProcess([], 0, stdout=json.dumps(runs), stderr="")
        with mock.patch.object(status.subprocess, "run", return_value=answered) as asked:
            self.assertEqual(json.dumps(runs), status.ask_github(self.repo))
        command = asked.call_args_list[0].args[0]
        self.assertEqual(["gh", "run", "list", "--workflow", "ci.yml", "--branch", "main"], command[:7])
        self.assertEqual("conclusion,status,event,headSha", command[command.index("--json") + 1])
        refused = subprocess.CompletedProcess([], 1, stdout="", stderr="not logged in")
        with mock.patch.object(status.subprocess, "run", return_value=refused):
            self.assertIsNone(status.ask_github(self.repo))
        for failure in (OSError("gh is not installed"), subprocess.TimeoutExpired("gh", 15)):
            with mock.patch.object(status.subprocess, "run", side_effect=failure):
                self.assertIsNone(status.ask_github(self.repo))
        # And the status asks by itself when it is not handed an answer.
        with mock.patch.object(status, "ask_github", return_value=json.dumps(runs)) as asked:
            self.assertIn("Pipeline on main: FAILED (commit aaaaaaaaaa)", status.status(self.repo))
        self.assertEqual(1, asked.call_count)
        with mock.patch.object(status, "ask_github", return_value=None):
            self.assertIn(unknown[0], status.status(self.repo))


class OutsideFiles(unittest.TestCase):
    def test_tooling_tests_read_outside_files_only_from_the_list(self) -> None:
        # example: SPEC-003 AC-15 (docs/examples/specs)
        places = (".github/", ".claude/", "docs/specs/TEMPLATE.md")
        self.assertEqual(places, repo_files.listed())
        for file in (
            ".github/dependabot.yml",
            ".github/workflows/ci.yml",
            ".claude/workflows/dev-loop.js",
            ".claude/agents/task-reviewer.md",
            "docs/specs/TEMPLATE.md",
        ):
            self.assertTrue(repo_files.allowed(file, places), file)
            self.assertTrue(repo_file(file).as_posix().endswith("/" + file), file)
            self.assertTrue(repo_file(file).is_file(), file)
        for file in (
            "docs/specs/SPEC-001-api-health-endpoint.md",
            "docs/specs/TEMPLATE.md.bak",
            "docs/specs/",
            "docs/lessons.md",
            "api/app/main.py",
            "README.md",
            "CLAUDE.md",
            ".githubx/file",
            ".claude",
            ".github/../api/app/main.py",
            "/etc/hosts",
            "",
        ):
            self.assertFalse(repo_files.allowed(file, places), file)
            with self.assertRaises(LookupError, msg=file):
                repo_file(file)
        # A folder is listed with its closing slash; without it, only that one name is meant.
        self.assertFalse(repo_files.allowed("docs/specs/TEMPLATE.md/inside", places))

        # No test file refers to the repository root in any other way.
        root_reference = re.compile(r"KIT\.parent|\bparents\[|\bREPO_ROOT\b")
        tests = sorted(Path(__file__).resolve().parent.rglob("*.py"))
        self.assertGreater(len(tests), 15)
        offenders = [
            f"{path.name}:{number}"
            for path in tests
            if path.name != "repo_files.py"
            for number, line in enumerate(path.read_text(encoding="utf-8").split("\n"), 1)
            if root_reference.search(line) and "root_reference = re.compile" not in line
        ]
        self.assertEqual([], offenders)
        # The check sees each of the three forms, opened or not.
        # (Written in two halves, so that these lines are not themselves such a reference.)
        for line in (
            "X = KIT" + '.parent / "api"',
            "path = Path(__file__).resolve().par" + "ents[2]",
            "guards.decide_bash(command, guards.REPO" + "_ROOT)",
            "unused = str(check_spec.REPO" + '_ROOT / "x")',
        ):
            self.assertRegex(line, root_reference)
        self.assertNotRegex('KIT / "gates.toml"', root_reference)
        # The helper keeps the root to itself.
        self.assertFalse(hasattr(repo_files, "ROOT"))


class Report(ReportCase):
    def test_report_lists_tooling_commits_even_when_undone(self) -> None:
        # example: SPEC-003 AC-16 (docs/examples/specs)
        self.assertFalse(
            any("altered the tooling" in line for line in pr_report.attention_section(self.repo, "main"))
        )
        self.put(".github/workflows/ci.yml", "name: CI\n# altered for one run\n")
        self.commit("alter the pipeline")
        altered = self.git("rev-parse", "--short", "HEAD")
        (self.repo / ".github" / "workflows" / "ci.yml").unlink()
        self.commit("undo it")
        undone = self.git("rev-parse", "--short", "HEAD")
        self.put("devtool_kit/extra.py", "# a tooling file\n")
        self.commit("add a tooling file")
        added = self.git("rev-parse", "--short", "HEAD")
        self.put("api/app/more.py", "x = 1\n")
        self.commit("product code only")

        # The pipeline file is in no final diff, and both its commits are still listed.
        names = self.git("diff", "--name-only", "main...HEAD").split()
        self.assertNotIn(".github/workflows/ci.yml", names)
        listed = [
            line for line in pr_report.attention_section(self.repo, "main") if "altered the tooling" in line
        ]
        self.assertEqual(
            [
                "Commits that altered the tooling or the pipeline: "
                f"`{added} add a tooling file`; `{undone} undo it`; `{altered} alter the pipeline`"
            ],
            listed,
        )
        self.save_gates()
        _, text = self.build_report()
        self.assertIn(f"- {listed[0]}", text)


class Loop(unittest.TestCase):
    def test_loop_runs_the_gates_fresh_before_a_pull_request(self) -> None:
        # example: SPEC-003 AC-17 (docs/examples/specs)
        lines = repo_file(".claude/workflows/dev-loop.js").read_text(encoding="utf-8").split("\n")
        full = [
            number
            for number, line in enumerate(lines)
            if "run_gates.py full" in line and not line.lstrip().startswith("//")
        ]
        self.assertEqual(1, len(full))
        self.assertIn("await run(`${PY}run_gates.py full --fresh`,", lines[full[0]])
        # It is the run of the final review, before the pull request is opened.
        self.assertLess(lines.index("phase('Finish')"), full[0])
        self.assertLess(full[0], lines.index("phase('Pull request')"))
        # The fast gates after each task do reuse: that is where the saving is.
        fast = [line for line in lines if "run_gates.py fast" in line]
        self.assertEqual(1, len(fast))
        self.assertNotIn("--fresh", fast[0])


if __name__ == "__main__":
    unittest.main()
