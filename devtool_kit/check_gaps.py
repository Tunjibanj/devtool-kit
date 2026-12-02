#!/usr/bin/env python3
"""The gap check: is anything missing in the bigger picture?

Nine checks. Five are about traceability, four about safety.

    1  a requirement with no spec          (progress until feature freeze, then fails)
    2  a spec that names no requirement
    3  an acceptance criterion with no passing test
    4  code that no spec points to
    5  an approved spec that no longer matches its approval
    6  an endpoint with no permission test
    7  a table with no access-rule test
    8  money code with no duplicate-request test
    9  an open lesson attached to the code being changed   (warns only)

"Code a spec points to" means code that a test tagged with that spec's
criteria exercises, directly or through other code, according to the map.

Checks 6 to 8 work the same way as acceptance criteria: a test says what it
covers with a tag in a comment, and the tagged test must pass.

    # access: GET /orders/{id}                who may call this endpoint
    # access-rule: orders                     the table's access rule, tested against the database directly
    # duplicate-request: api/app/refunds.py     the same request sent twice

An endpoint is a route declared in the API code, written as its method and the
path in its declaration. A table is one created in a database change file.
Money code is an API file the reviewer routing sends to the payments reviewer.

Usage:
    python3.12 devtool_kit/check_gaps.py
    python3.12 devtool_kit/check_gaps.py --changed-since main

Exit code 0 when nothing fails and every check is built, 1 when a check
fails, 2 when nothing fails but some checks are not built yet.

Python 3.12, standard library only.
"""

from __future__ import annotations

import argparse
import re
import sys
import tomllib
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

import check_criteria
import check_spec
import lessons
import map as code_map
import route_reviewers
import run_gates

REPO_ROOT = check_spec.REPO_ROOT
DEFAULT_SETTINGS = Path(__file__).resolve().parent / "gaps.toml"
PASS, FAIL, WARN, INFO, NOT_BUILT = "PASS", "FAIL", "WARN", "INFO", "NOT BUILT"
CODE_FILE = (".py", ".ts", ".tsx", ".js", ".jsx", ".sql")
CLAIM = re.compile(r"(?:#|//|--)\s*(access|access-rule|duplicate-request):\s*(.+?)\s*$")
ROUTE = re.compile(r"""@\w+\.(get|post|put|patch|delete)\(\s*["']([^"']+)["']""")
TABLE = re.compile(r"create\s+table\s+(?:if\s+not\s+exists\s+)?(?:\"?\w+\"?\.)?\"?(\w+)\"?", re.IGNORECASE)


@dataclass
class Result:
    number: int
    name: str
    status: str
    details: list[str]


def _specs(specs_dir: Path) -> list[check_spec.Spec]:
    found = []
    for path in check_spec.find_specs(specs_dir):
        try:
            found.append(check_spec.read_spec(path))
        except (check_spec.SpecFormatError, OSError, UnicodeDecodeError):
            continue
    return found


def requirements_without_spec(
    specs: list[check_spec.Spec], requirements: Path, settings: dict[str, Any], today: date
) -> Result:
    name = "A requirement with no spec"
    known = check_spec.load_requirement_ids(requirements)
    if known is None:
        return Result(1, name, FAIL, ["the technical requirements file was not found"])
    prefixes = tuple(settings.get("requirement_prefixes", ["FR"]))
    wanted = sorted((r for r in known if r.startswith(prefixes)), key=lambda r: (len(r), r))
    covered: set[str] = set()
    for spec in specs:
        named = spec.header.get("requirements")
        if isinstance(named, list):
            covered.update(str(item) for item in named)
    missing = [r for r in wanted if r not in covered]
    summary = f"{len(wanted) - len(missing)} of {len(wanted)} requirements have a spec"
    if not missing:
        return Result(1, name, PASS, [summary])
    freeze = date.fromisoformat(settings.get("feature_freeze", "2030-06-30"))
    detail = [summary, "without a spec: " + ", ".join(missing)]
    if today >= freeze:
        return Result(1, name, FAIL, detail)
    return Result(1, name, INFO, [*detail, f"this fails from the feature freeze on {freeze.isoformat()}"])


def specs_without_requirement(specs: list[check_spec.Spec]) -> Result:
    problems = []
    for spec in specs:
        value = spec.header.get("requirements")
        reason = str(spec.header.get("no_requirement_reason", "")).strip()
        named = isinstance(value, list) and value
        if not named and len(reason) < check_spec.MIN_REASON_LENGTH:
            problems.append(f"{spec.path.name} names no requirement and gives no reason")
    return Result(2, "A spec that names no requirement", FAIL if problems else PASS, problems)


def criteria_without_test(root: Path, specs_dir: Path) -> Result:
    report = check_criteria.check(root, specs_dir, root / check_criteria.DEFAULT_RESULTS_DIR)
    return Result(
        3,
        "An acceptance criterion with no passing test",
        FAIL if report.problems else PASS,
        report.problems or [f"{len(report.proven)} criteria proven"],
    )


def code_without_spec(
    root: Path, specs_dir: Path, settings: dict[str, Any], graph: dict[str, Any] | None
) -> Result:
    name = "Code that no spec points to"
    if graph is None:
        return Result(4, name, FAIL, ["the code map is not available"])
    exempt = tuple(entry["path"] for entry in settings.get("exempt", []))
    files = [
        file
        for file in check_criteria.list_files(root)
        if file.endswith(CODE_FILE)
        and not check_criteria.TEST_FILE.search(file)
        and "/tests/" not in file
        and not file.startswith(exempt)
    ]
    if not files:
        return Result(4, name, PASS, ["no code outside the exempt paths yet"])
    approved, _ = check_criteria.approved_criteria(specs_dir)
    tagged, _ = check_criteria.find_tags(root, check_criteria.list_files(root))
    tests = {test.file for test in tagged if test.spec in approved}
    covered = code_map.reachable_from(graph, tests)
    missing = sorted(file for file in files if file not in covered)
    if missing:
        return Result(
            4, name, FAIL, [f"{file}: no test tagged with an approved spec exercises it" for file in missing]
        )
    return Result(4, name, PASS, [f"{len(files)} code file(s), each exercised by a spec's tests"])


def approvals_intact(specs_dir: Path, requirements: Path) -> Result:
    known = check_spec.load_requirement_ids(requirements)
    template = check_spec.load_template_sections(specs_dir)
    problems = []
    for path in check_spec.find_specs(specs_dir):
        for failure in check_spec.check_spec(path, known_ids=known, template_sections=template):
            if failure.rule in (8, 9):
                problems.append(f"{path.name}: {failure.message}")
    return Result(
        5, "An approved spec that no longer matches its approval", FAIL if problems else PASS, problems
    )


def lessons_on_changed_code(root: Path, changed: list[str] | None) -> Result:
    name = "An open lesson attached to the code being changed"
    if changed is None:
        return Result(9, name, INFO, ["no --changed-since given, so not checked"])
    _, open_lessons = lessons.read(root / "docs" / "lessons.md")
    hits = []
    for lesson in open_lessons:
        where = lesson.get("where", "")
        for file in changed:
            folder = file.rsplit("/", 1)[0] if "/" in file else ""
            if file in where or (folder and f"{folder}/" in where):
                hits.append(f"{lesson['id']} {lesson['title']} (touches {file})")
                break
    return Result(9, name, WARN if hits else PASS, hits)


def _is_test(file: str) -> bool:
    return bool(check_criteria.TEST_FILE.search(file)) or "/tests/" in file or "/__tests__/" in file


def find_claims(root: Path, files: list[str]) -> dict[tuple[str, str], list[check_criteria.TaggedTest]]:
    """Tests that say they cover an endpoint, a table or a money file."""
    claims: dict[tuple[str, str], list[check_criteria.TaggedTest]] = {}
    for file in files:
        if not _is_test(file):
            continue
        try:
            lines = (root / file).read_text(encoding="utf-8").split("\n")
        except (OSError, UnicodeDecodeError):
            continue
        names = [check_criteria._test_name(line) for line in lines]
        for index, line in enumerate(lines):
            match = CLAIM.search(line)
            owner = check_criteria._owner(lines, names, index) if match else None
            if match and owner:
                subject = " ".join(match.group(2).split())
                test = check_criteria.TaggedTest(file=file, line=index + 1, name=owner, spec="", criterion="")
                claims.setdefault((match.group(1), subject.lower()), []).append(test)
    return claims


def _read(root: Path, file: str) -> str:
    try:
        return (root / file).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return ""


def covered_by_passing_test(
    number: int, name: str, kind: str, subjects: list[str], root: Path, files: list[str], none_yet: str
) -> Result:
    if not subjects:
        return Result(number, name, PASS, [none_yet])
    claims = find_claims(root, files)
    outcomes = check_criteria.load_results(root / check_criteria.DEFAULT_RESULTS_DIR)
    problems: list[str] = []
    for subject in subjects:
        tests = claims.get((kind, subject.lower()), [])
        if not tests:
            problems.append(f"{subject}: no test is tagged '{kind}: {subject}'")
            continue
        for test in tests:
            results = check_criteria.outcomes_for(test, outcomes)
            if not results:
                problems.append(f"{subject}: {test.name} ({test.file}) is not in the test results")
            elif any(result.status != check_criteria.PASSED for result in results):
                problems.append(f"{subject}: {test.name} ({test.file}) did not pass")
    if problems:
        return Result(number, name, FAIL, problems)
    return Result(number, name, PASS, [f"{len(subjects)} covered"])


def endpoints(root: Path, files: list[str]) -> list[str]:
    found: list[str] = []
    for file in files:
        if file.startswith("api/") and file.endswith(".py") and not _is_test(file):
            for method, path in ROUTE.findall(_read(root, file)):
                entry = f"{method.upper()} {path}"
                if entry not in found:
                    found.append(entry)
    return found


def tables(root: Path, files: list[str]) -> list[str]:
    found: list[str] = []
    for file in files:
        if file.startswith("supabase/") and file.endswith(".sql"):
            for table in TABLE.findall(_read(root, file)):
                if table.lower() not in found:
                    found.append(table.lower())
    return found


def money_files(files: list[str], routing: route_reviewers.Routing | None) -> list[str]:
    if routing is None:
        return []
    patterns = tuple(p for rule in routing.rules if rule.area == "payments" for p in rule.paths)
    return [
        file
        for file in files
        if file.startswith("api/")
        and file.endswith(".py")
        and not _is_test(file)
        and not file.endswith("__init__.py")
        and route_reviewers._matches(file, patterns)
    ]


def check(
    root: Path,
    *,
    specs_dir: Path,
    requirements: Path,
    settings: dict[str, Any],
    changed: list[str] | None,
    today: date,
    graph: dict[str, Any] | None,
) -> list[Result]:
    specs = _specs(specs_dir)
    results = [
        requirements_without_spec(specs, requirements, settings, today),
        specs_without_requirement(specs),
        criteria_without_test(root, specs_dir),
        code_without_spec(root, specs_dir, settings, graph),
        approvals_intact(specs_dir, requirements),
    ]
    files = check_criteria.list_files(root)
    try:
        routing: route_reviewers.Routing | None = route_reviewers.load_routing(route_reviewers.DEFAULT_CONFIG)
    except route_reviewers.RoutingError:
        routing = None
    results += [
        covered_by_passing_test(
            6,
            "An endpoint with no permission test",
            "access",
            endpoints(root, files),
            root,
            files,
            "no endpoints yet",
        ),
        covered_by_passing_test(
            7,
            "A table with no access-rule test",
            "access-rule",
            tables(root, files),
            root,
            files,
            "no tables yet",
        ),
        covered_by_passing_test(
            8,
            "Money code with no duplicate-request test",
            "duplicate-request",
            money_files(files, routing),
            root,
            files,
            "no money code yet",
        ),
    ]
    results.append(lessons_on_changed_code(root, changed))
    return results


def exit_code(results: list[Result]) -> int:
    if any(result.status == FAIL for result in results):
        return 1
    return 2 if any(result.status == NOT_BUILT for result in results) else 0


def main(argv: list[str] | None = None, *, root: Path = REPO_ROOT) -> int:
    parser = argparse.ArgumentParser(description="The gap check.")
    parser.add_argument("--changed-since", metavar="REF")
    parser.add_argument("--settings", type=Path, default=DEFAULT_SETTINGS)
    parser.add_argument("--specs-dir", type=Path, default=None)
    parser.add_argument("--requirements", type=Path, default=None)
    parser.add_argument("--today", type=date.fromisoformat, default=None, help=argparse.SUPPRESS)
    parser.add_argument("--no-map", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)

    settings = tomllib.loads(args.settings.read_text(encoding="utf-8"))
    graph = None
    if not args.no_map:
        try:
            code_map.refresh(root)
            graph = code_map.load(root)
        except code_map.MapError as error:
            print(f"(the code map could not be built: {error})")
    changed = run_gates.changed_files(root, args.changed_since) if args.changed_since else None
    results = check(
        root,
        specs_dir=args.specs_dir or (root / "docs" / "specs"),
        requirements=args.requirements or (root / "docs" / "requirements" / "technical-requirements-mvp.md"),
        settings=settings,
        changed=changed,
        today=args.today or date.today(),
        graph=graph,
    )
    for result in results:
        print(f"{result.status:<9} {result.number}  {result.name}")
        for line in result.details:
            print(f"             {line}")
    code = exit_code(results)
    print(
        "\nRESULT: "
        + {0: "PASS", 1: "FAIL", 2: "INCOMPLETE (nothing failed, but some checks are not built yet)"}[code]
    )
    return code


if __name__ == "__main__":
    sys.exit(main())
