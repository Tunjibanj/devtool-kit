#!/usr/bin/env python3
"""Run the devtool_kit tests and save the results as a JUnit XML file.

The standard unittest runner cannot write a results file. check_criteria.py
needs one to see which tests passed, so this runs the same tests and writes
.devtool_kit/test-results/devtool_kit.xml.

Usage:
    python3.12 devtool_kit/run_unittests.py

Exit code 0 when every test passes, 1 otherwise.

Python 3.12, standard library only.
"""

from __future__ import annotations

import argparse
import sys
import unittest
from pathlib import Path
from xml.etree import ElementTree

KIT = Path(__file__).resolve().parent
REPO_ROOT = KIT.parent
DEFAULT_OUTPUT = REPO_ROOT / ".devtool_kit" / "test-results" / "devtool_kit.xml"


class RecordingResult(unittest.TextTestResult):
    """A normal test result that also remembers every test that passed."""

    def __init__(self, *args: object, **kwargs: object) -> None:
        super().__init__(*args, **kwargs)  # type: ignore[arg-type]
        self.passed: list[unittest.TestCase] = []

    def addSuccess(self, test: unittest.TestCase) -> None:
        super().addSuccess(test)
        self.passed.append(test)


def _case(parent: ElementTree.Element, test: unittest.TestCase) -> ElementTree.Element:
    test_id = test.id()
    classname, _, name = test_id.rpartition(".")
    return ElementTree.SubElement(parent, "testcase", name=name, classname=classname)


def write_results(result: RecordingResult, output: Path) -> None:
    suite = ElementTree.Element(
        "testsuite",
        name="devtool_kit",
        tests=str(result.testsRun),
        failures=str(len(result.failures)),
        errors=str(len(result.errors)),
        skipped=str(len(result.skipped)),
    )
    for test in result.passed:
        _case(suite, test)
    for test, trace in result.failures:
        ElementTree.SubElement(_case(suite, test), "failure").text = trace
    for test, trace in result.errors:
        ElementTree.SubElement(_case(suite, test), "error").text = trace
    for test, reason in result.skipped:
        ElementTree.SubElement(_case(suite, test), "skipped", message=reason)
    for test, _trace in result.expectedFailures:
        _case(suite, test)
    for test in result.unexpectedSuccesses:
        ElementTree.SubElement(_case(suite, test), "failure").text = "unexpected success"

    output.parent.mkdir(parents=True, exist_ok=True)
    ElementTree.ElementTree(suite).write(output, encoding="utf-8", xml_declaration=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the devtool_kit tests.")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--tests", type=Path, default=KIT / "tests")
    args = parser.parse_args(argv)

    # A loader of our own, with the top folder stated: the shared default loader
    # remembers the folder of an earlier run, and Python versions differ in how
    # they treat that (3.12.3 fails where 3.12.12 does not).
    suite = unittest.TestLoader().discover(str(args.tests), top_level_dir=str(args.tests))
    runner = unittest.TextTestRunner(resultclass=RecordingResult, verbosity=1)
    result = runner.run(suite)
    if not isinstance(result, RecordingResult):
        raise TypeError("the test runner did not use the recording result")
    write_results(result, args.output)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main())
