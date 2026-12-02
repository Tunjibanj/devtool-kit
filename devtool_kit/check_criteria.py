#!/usr/bin/env python3
"""Check that every acceptance criterion of every approved spec has a passing test.

A test says which criterion it proves with a tag in a comment or docstring:

    def test_cancel_twice_is_harmless():
        # proves: SPEC-012 AC-3
        ...

    it('refuses an order that has shipped', () => {
      // proves: SPEC-012 AC-4
    })

One tag may name several criteria of the same spec: "proves: SPEC-012 AC-3 AC-4".
The tag belongs to the test it sits inside (it is indented further than the
test's first line), or, if it sits between tests, to the next test below it.

The check fails when:
    - a criterion of an approved spec has no tagged test
    - a tagged test is missing from the test results, or did not pass
    - a tag names a spec or criterion that does not exist

Test results are read from JUnit XML files (default: .devtool_kit/test-results/).
Run the tests first; this script does not run them.

Usage:
    python3.12 devtool_kit/check_criteria.py

Exit code 0 when every criterion is proven, 1 otherwise.

Python 3.12, standard library only.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from xml.etree import ElementTree

sys.path.insert(0, str(Path(__file__).resolve().parent))

import check_spec

REPO_ROOT = check_spec.REPO_ROOT
DEFAULT_RESULTS_DIR = Path(".devtool_kit") / "test-results"

TAG = re.compile(r"proves:\s*(SPEC-\d{3})((?:[\s,]+AC-\d+)+)")
CRITERION_ID = re.compile(r"AC-\d+")

TEST_FILE = re.compile(r"(^|/)(test_[^/]+\.py|[^/]+_test\.py|[^/]+\.(test|spec)\.[jt]sx?)$")
TEST_DEFINITIONS = (
    re.compile(r"^\s*(?:async\s+)?def\s+(test\w*)\s*\("),  # Python
    re.compile(r"""^\s*(?:it|test)(?:\.\w+)*\(\s*(['"`])(.+?)\1"""),  # JavaScript, TypeScript
)

PASSED, FAILED, SKIPPED = "passed", "failed", "skipped"


@dataclass(frozen=True)
class TaggedTest:
    file: str
    line: int
    name: str
    spec: str
    criterion: str


@dataclass
class Report:
    proven: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)


# --------------------------------------------------------------------------
# Finding tags
# --------------------------------------------------------------------------


def list_files(root: Path) -> list[str]:
    """Files in the repository: tracked, plus untracked ones that are not ignored."""
    result = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard"],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode == 0:
        return [line for line in result.stdout.splitlines() if line]
    return [
        str(path.relative_to(root)) for path in root.rglob("*") if path.is_file() and ".git" not in path.parts
    ]


def _test_name(line: str) -> str | None:
    for pattern in TEST_DEFINITIONS:
        match = pattern.match(line)
        if match:
            return match.group(match.lastindex or 1)
    return None


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip())


def _owner(lines: list[str], names: list[str | None], index: int) -> str | None:
    """The test a tag on line `index` belongs to.

    A tag indented further than the nearest test definition above it sits
    inside that test. Otherwise it sits between tests and belongs to the next
    test below it.
    """
    if names[index]:
        return names[index]
    above = next((i for i in range(index - 1, -1, -1) if names[i]), None)
    if above is not None and _indent(lines[index]) > _indent(lines[above]):
        return names[above]
    return next((names[i] for i in range(index + 1, len(lines)) if names[i]), None)


def find_tags(root: Path, files: list[str]) -> tuple[list[TaggedTest], list[str]]:
    """Tags found in test files, and tags that could not be tied to a test."""
    tagged: list[TaggedTest] = []
    orphans: list[str] = []
    for file in files:
        if not TEST_FILE.search(file):
            continue
        try:
            lines = (root / file).read_text(encoding="utf-8").split("\n")
        except (OSError, UnicodeDecodeError):
            continue
        names = [_test_name(line) for line in lines]
        for index, line in enumerate(lines):
            for match in TAG.finditer(line):
                owner = _owner(lines, names, index)
                if owner is None:
                    orphans.append(f"{file}:{index + 1}: tag is not attached to any test")
                    continue
                for criterion in CRITERION_ID.findall(match.group(2)):
                    tagged.append(
                        TaggedTest(
                            file=file,
                            line=index + 1,
                            name=owner,
                            spec=match.group(1),
                            criterion=criterion,
                        )
                    )
    return tagged, orphans


# --------------------------------------------------------------------------
# Test results
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Outcome:
    name: str
    classname: str
    status: str


def load_results(results_dir: Path) -> list[Outcome]:
    outcomes: list[Outcome] = []
    if not results_dir.is_dir():
        return outcomes
    for path in sorted(results_dir.glob("*.xml")):
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        # Results files are written by our own test runs. A file that declares
        # a document type or entities is not one of ours and is not parsed,
        # which rules out entity-expansion and external-entity tricks.
        if "<!DOCTYPE" in text or "<!ENTITY" in text:
            continue
        try:
            # The one accepted exception to the XML-parsing rule of both scanners; see above.
            # nosemgrep: python.lang.security.use-defused-xml-parse.use-defused-xml-parse
            root = ElementTree.fromstring(text)  # noqa: S314
        except ElementTree.ParseError:
            continue
        for case in root.iter("testcase"):
            children = {child.tag for child in case}
            if children & {"failure", "error"}:
                status = FAILED
            elif "skipped" in children:
                status = SKIPPED
            else:
                status = PASSED
            outcomes.append(
                Outcome(
                    name=case.get("name", ""),
                    classname=f"{case.get('classname', '')} {case.get('file', '')}",
                    status=status,
                )
            )
    return outcomes


def outcomes_for(test: TaggedTest, outcomes: list[Outcome]) -> list[Outcome]:
    """Results belonging to a tagged test, including its parametrised runs."""
    matches = [
        outcome
        for outcome in outcomes
        if outcome.name == test.name
        or outcome.name.startswith(test.name + "[")
        or outcome.name.endswith(" " + test.name)
    ]
    stem = Path(test.file).name.split(".")[0]
    same_file = [outcome for outcome in matches if stem in outcome.classname]
    return same_file or matches


# --------------------------------------------------------------------------
# The check
# --------------------------------------------------------------------------


def approved_criteria(specs_dir: Path) -> tuple[dict[str, list[str]], set[str]]:
    """Criteria per approved spec, and the ids of all specs that exist."""
    approved: dict[str, list[str]] = {}
    known: set[str] = set()
    for path in check_spec.find_specs(specs_dir):
        try:
            spec = check_spec.read_spec(path)
        except (check_spec.SpecFormatError, OSError, UnicodeDecodeError):
            continue
        spec_id = spec.header.get("id")
        if not isinstance(spec_id, str):
            continue
        known.add(spec_id)
        if spec.header.get("status") != "approved" or 5 not in spec.sections:
            continue
        approved[spec_id] = [
            match.group(1)
            for line in spec.sections[5][1].split("\n")
            if (match := check_spec.CRITERION.match(line.strip()))
        ]
    return approved, known


def check(root: Path, specs_dir: Path, results_dir: Path) -> Report:
    report = Report()
    approved, known = approved_criteria(specs_dir)
    tagged, orphans = find_tags(root, list_files(root))
    outcomes = load_results(results_dir)
    report.problems += orphans

    for test in tagged:
        where = f"{test.file}:{test.line}"
        if test.spec not in known:
            report.problems.append(f"{where}: tag names {test.spec}, which does not exist")
        elif test.spec in approved and test.criterion not in approved[test.spec]:
            report.problems.append(
                f"{where}: tag names {test.spec} {test.criterion}, which is not a criterion of that spec"
            )

    for spec_id in sorted(approved):
        for criterion in approved[spec_id]:
            label = f"{spec_id} {criterion}"
            tests = [t for t in tagged if t.spec == spec_id and t.criterion == criterion]
            if not tests:
                report.problems.append(f"{label}: no test is tagged as proving it")
                continue
            failures: list[str] = []
            for test in tests:
                results = outcomes_for(test, outcomes)
                if not results:
                    failures.append(f"{test.name} ({test.file}) is not in the test results")
                elif any(result.status != PASSED for result in results):
                    worst = FAILED if any(r.status == FAILED for r in results) else SKIPPED
                    failures.append(f"{test.name} ({test.file}) {worst}")
            if failures:
                report.problems += [f"{label}: {failure}" for failure in failures]
            else:
                names = ", ".join(sorted({test.name for test in tests}))
                report.proven.append(f"{label}: {names}")
    return report


def main(argv: list[str] | None = None, *, root: Path = REPO_ROOT) -> int:
    parser = argparse.ArgumentParser(
        description="Check that every acceptance criterion of every approved spec has a passing test."
    )
    parser.add_argument("--specs-dir", type=Path, default=None)
    parser.add_argument("--results-dir", type=Path, default=None)
    args = parser.parse_args(argv)

    specs_dir = args.specs_dir or (root / "docs" / "specs")
    results_dir = args.results_dir or (root / DEFAULT_RESULTS_DIR)
    report = check(root, specs_dir, results_dir)

    for line in report.proven:
        print(f"PROVEN  {line}")
    for line in report.problems:
        print(f"FAIL    {line}")
    if not report.proven and not report.problems:
        print("No approved specs, so there are no criteria to prove.")
    total = len(report.proven)
    print(f"\n{total} criteria proven, {len(report.problems)} problem(s).")
    return 1 if report.problems else 0


if __name__ == "__main__":
    sys.exit(main())
