#!/usr/bin/env python3
"""Check specs against the spec rules, including the tamper check.

Usage:
    python3 devtool_kit/check_spec.py                      # every spec in docs/specs
    python3 devtool_kit/check_spec.py docs/specs/SPEC-001-x.md
    python3 devtool_kit/check_spec.py --for-approval docs/specs/SPEC-001-x.md

Exit code 0 when every checked spec passes, 1 otherwise.

The rules are numbered; the numbers appear in the output:
    1  file name and spec number
    2  header complete and valid
    3  requirements exist
    4  sections required for the size are present and filled in
    5  minimum size
    6  acceptance criteria and test plan
    7  open questions
    8  approval block and fingerprint (tamper check)
    9  review records for an approved spec

Python 3.12, standard library only.
"""

from __future__ import annotations

import argparse
import hashlib
import re
import sys
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SPECS_DIR = REPO_ROOT / "docs" / "specs"
DEFAULT_REQUIREMENTS = REPO_ROOT / "docs" / "requirements" / "technical-requirements-mvp.md"

TEMPLATE_NAME = "TEMPLATE.md"
IGNORED_NAMES = {TEMPLATE_NAME, "README.md"}

FILE_NAME = re.compile(r"^(SPEC-\d{3})-[a-z0-9]+(?:-[a-z0-9]+)*\.md$")
SPEC_ID = re.compile(r"^SPEC-\d{3}$")
TEMPLATE_ID = "SPEC-000"

SIZES = ("full", "standard", "mini")
STATUSES = ("draft", "approved")
AREAS = (
    "payments",
    "sign-in",
    "permissions",
    "personal-data",
    "database-rules",
    "uploads",
)
TEST_KINDS = ("unit", "api", "database rule", "screen")
INDEPENDENT_REVIEW_VALUES = ("done", "not done", "not required")

SECTION_TITLES = {
    1: "Summary",
    2: "Out of scope",
    3: "Behaviour",
    4: "What can go wrong",
    5: "Acceptance criteria",
    6: "Test plan",
    7: "Open questions",
    8: "States and transitions",
    9: "Abuse and privacy",
}
REQUIRED_SECTIONS = {
    "mini": (1, 5, 6),
    "standard": (1, 2, 3, 4, 5, 6, 7),
    "full": (1, 2, 3, 4, 5, 6, 7, 8, 9),
}

SECTION_HEADING = re.compile(r"^## (\d+)\.\s+(.+?)\s*$")
ANY_LEVEL_TWO = re.compile(r"^## ")
CRITERION = re.compile(r"^- (AC-(\d+)):\s*(.*)$")
REQUIREMENT_ROW = re.compile(r"^\|\s*([A-Z]{2,5}\d+)\s*\|", re.MULTILINE)
HTML_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
MIN_REASON_LENGTH = 10


@dataclass
class Failure:
    rule: int
    message: str


@dataclass
class Spec:
    path: Path
    header_lines: list[str]
    header: dict[str, object]
    body: str
    sections: dict[int, tuple[str, str]] = field(default_factory=dict)


class SpecFormatError(Exception):
    """The file cannot be read as a spec at all."""


# --------------------------------------------------------------------------
# Reading a spec
# --------------------------------------------------------------------------


def _strip_comment(line: str) -> str:
    """Remove a trailing '# comment' from a header line."""
    match = re.search(r"(^|\s)#", line)
    return line[: match.start()] if match else line


def _parse_value(value: str) -> object:
    value = value.strip()
    if value.startswith("[") and value.endswith("]"):
        inner = value[1:-1].strip()
        if not inner:
            return []
        return [item.strip().strip("\"'") for item in inner.split(",") if item.strip()]
    return value.strip("\"'")


def split_header(text: str) -> tuple[list[str], str]:
    """Return the header lines (between the --- markers) and the body."""
    lines = text.replace("\r\n", "\n").split("\n")
    if not lines or lines[0].strip() != "---":
        raise SpecFormatError("the file does not start with a '---' header")
    for index in range(1, len(lines)):
        if lines[index].strip() == "---":
            return lines[1:index], "\n".join(lines[index + 1 :])
    raise SpecFormatError("the header is not closed with '---'")


def parse_header(header_lines: list[str]) -> dict[str, object]:
    header: dict[str, object] = {}
    block: str | None = None
    for raw in header_lines:
        line = _strip_comment(raw).rstrip()
        if not line.strip():
            continue
        key, separator, value = line.strip().partition(":")
        if not separator:
            raise SpecFormatError(f"header line is not 'name: value': {raw.strip()!r}")
        key = key.strip()
        if line[0] in " \t":
            if block is None:
                raise SpecFormatError(f"unexpected indented header line: {raw.strip()!r}")
            nested = header[block]
            if not isinstance(nested, dict):
                raise SpecFormatError(f"unexpected indented header line: {raw.strip()!r}")
            nested[key] = str(_parse_value(value))
        elif key == "approval":
            header[key] = {}
            block = key
        else:
            header[key] = _parse_value(value)
            block = None
    return header


def parse_sections(body: str) -> dict[int, tuple[str, str]]:
    """Map section number to (title, text). Headings inside code fences are ignored."""
    sections: dict[int, tuple[str, str]] = {}
    number: int | None = None
    title = ""
    collected: list[str] = []
    in_fence = False

    def close() -> None:
        if number is not None:
            sections[number] = (title, "\n".join(collected))

    for line in body.split("\n"):
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
        if not in_fence and ANY_LEVEL_TWO.match(line):
            close()
            match = SECTION_HEADING.match(line)
            if match:
                number, title, collected = int(match.group(1)), match.group(2), []
            else:
                number, collected = None, []
            continue
        collected.append(line)
    close()
    return sections


def read_spec(path: Path) -> Spec:
    text = path.read_text(encoding="utf-8")
    header_lines, body = split_header(text)
    return Spec(
        path=path,
        header_lines=header_lines,
        header=parse_header(header_lines),
        body=body,
        sections=parse_sections(body),
    )


def _normalise(text: str) -> str:
    """Text with comments, blank lines and edge whitespace removed, for comparison."""
    text = HTML_COMMENT.sub("", text)
    return "\n".join(line.strip() for line in text.split("\n") if line.strip())


# --------------------------------------------------------------------------
# Fingerprint
# --------------------------------------------------------------------------


def fingerprint(path: Path) -> str:
    """Hash of everything in the spec except the status line and the approval block.

    Those two are the only parts the approval command writes, so an approved
    spec keeps its fingerprint until someone changes anything else.
    """
    header_lines, body = split_header(path.read_text(encoding="utf-8"))
    kept: list[str] = []
    in_approval = False
    for line in header_lines:
        if in_approval and line[:1] in (" ", "\t"):
            continue
        in_approval = False
        if line.startswith("approval:"):
            in_approval = True
            continue
        if line.startswith("status:"):
            continue
        kept.append(line.rstrip())
    body_lines = [line.rstrip() for line in body.split("\n")]
    canonical = "\n".join(kept) + "\n---\n" + "\n".join(body_lines).strip("\n") + "\n"
    return "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()


# --------------------------------------------------------------------------
# The rules
# --------------------------------------------------------------------------


def load_requirement_ids(requirements_file: Path) -> set[str] | None:
    if not requirements_file.is_file():
        return None
    return set(REQUIREMENT_ROW.findall(requirements_file.read_text(encoding="utf-8")))


def load_template_sections(specs_dir: Path) -> dict[int, str]:
    template = specs_dir / TEMPLATE_NAME
    if not template.is_file():
        return {}
    try:
        spec = read_spec(template)
    except SpecFormatError:
        return {}
    return {number: _normalise(text) for number, (_, text) in spec.sections.items()}


def check_name(spec: Spec) -> list[Failure]:
    failures: list[Failure] = []
    match = FILE_NAME.match(spec.path.name)
    if not match:
        failures.append(Failure(1, "file name must look like SPEC-001-short-name.md (lower case, hyphens)"))
    spec_id = spec.header.get("id")
    if not isinstance(spec_id, str) or not SPEC_ID.match(spec_id):
        failures.append(Failure(1, "header 'id' must look like SPEC-001"))
    elif spec_id == TEMPLATE_ID:
        failures.append(Failure(1, f"{TEMPLATE_ID} is reserved for the template"))
    elif match and match.group(1) != spec_id:
        failures.append(Failure(1, f"header id {spec_id} does not match the file name ({match.group(1)})"))
    return failures


def check_header(spec: Spec) -> list[Failure]:
    failures: list[Failure] = []
    header = spec.header

    title = header.get("title")
    if not isinstance(title, str) or not title.strip():
        failures.append(Failure(2, "header 'title' is missing"))
    elif title.strip() == "Short name of the change":
        failures.append(Failure(2, "header 'title' still has the template text"))

    size = header.get("size")
    if size not in SIZES:
        failures.append(Failure(2, f"header 'size' must be one of: {', '.join(SIZES)}"))

    status = header.get("status")
    if status not in STATUSES:
        failures.append(Failure(2, f"header 'status' must be one of: {', '.join(STATUSES)}"))

    feature = header.get("feature")
    if not isinstance(feature, str) or not feature.strip():
        failures.append(Failure(2, "header 'feature' is missing (write \"none\" if there is none)"))
    elif feature.startswith("Name of the feature"):
        failures.append(Failure(2, "header 'feature' still has the template text"))

    areas = header.get("areas")
    if not isinstance(areas, list):
        failures.append(Failure(2, "header 'areas' must be a list, for example [] or [payments]"))
    else:
        unknown = [area for area in areas if area not in AREAS]
        if unknown:
            failures.append(
                Failure(
                    2,
                    f"unknown area(s): {', '.join(unknown)}. Allowed: {', '.join(AREAS)}",
                )
            )

    if "requirements" not in header:
        failures.append(Failure(2, "header 'requirements' is missing"))
    if "approval" not in header:
        failures.append(Failure(2, "header 'approval' block is missing"))
    return failures


def check_requirements(spec: Spec, known_ids: set[str] | None) -> list[Failure]:
    value = spec.header.get("requirements")
    if value is None:
        return []
    if isinstance(value, str):
        if value.strip().lower() != "none":
            return [Failure(3, "header 'requirements' must be a list such as [FR7], or the word none")]
        reason = spec.header.get("no_requirement_reason")
        if not isinstance(reason, str) or len(reason.strip()) < MIN_REASON_LENGTH:
            return [
                Failure(
                    3,
                    "requirements is none, so the header needs a line 'no_requirement_reason: <why>'",
                )
            ]
        return []
    if not isinstance(value, list) or not value:
        return [Failure(3, "header 'requirements' is empty; list the ids or write none")]
    if known_ids is None:
        return [Failure(3, "the technical requirements file was not found, so ids cannot be checked")]
    missing = [str(item) for item in value if item not in known_ids]
    if missing:
        return [Failure(3, f"not in the technical requirements: {', '.join(missing)}")]
    return []


def check_sections(spec: Spec, template_sections: dict[int, str]) -> list[Failure]:
    failures: list[Failure] = []
    size = spec.header.get("size")
    required = REQUIRED_SECTIONS.get(size, ()) if isinstance(size, str) else ()

    for number in required:
        if number not in spec.sections:
            failures.append(
                Failure(4, f"section {number} ({SECTION_TITLES[number]}) is required for size {size}")
            )

    for number, (title, text) in sorted(spec.sections.items()):
        expected = SECTION_TITLES.get(number)
        if expected is None:
            failures.append(Failure(4, f"section {number} is not part of the spec layout"))
            continue
        if title.strip().lower() != expected.lower():
            failures.append(Failure(4, f"section {number} must be titled '{expected}'"))
        content = _normalise(text)
        if not content:
            failures.append(Failure(4, f"section {number} ({expected}) is empty"))
        elif content == template_sections.get(number):
            failures.append(Failure(4, f"section {number} ({expected}) still has the template text"))
    return failures


def check_minimum_size(spec: Spec) -> list[Failure]:
    areas = spec.header.get("areas")
    size = spec.header.get("size")
    if isinstance(areas, list) and areas and size in SIZES and size != "full":
        return [
            Failure(
                5,
                f"areas listed ({', '.join(str(a) for a in areas)}), so the size must be full, not {size}",
            )
        ]
    return []


def _table_rows(text: str) -> list[list[str]]:
    rows: list[list[str]] = []
    for line in text.split("\n"):
        line = line.strip()
        if not line.startswith("|"):
            continue
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        if all(re.fullmatch(r":?-{3,}:?", cell) for cell in cells if cell) and any(cells):
            continue
        rows.append(cells)
    return rows


def check_criteria(spec: Spec) -> list[Failure]:
    failures: list[Failure] = []
    if 5 not in spec.sections:
        return failures  # already reported by rule 4

    criteria: list[tuple[str, int, str]] = []
    for line in spec.sections[5][1].split("\n"):
        match = CRITERION.match(line.strip())
        if match:
            criteria.append((match.group(1), int(match.group(2)), match.group(3).strip()))

    if not criteria:
        return [Failure(6, "no acceptance criteria found (lines like '- AC-1: ...')")]

    numbers = [number for _, number, _ in criteria]
    if numbers != list(range(1, len(numbers) + 1)):
        failures.append(
            Failure(6, "acceptance criteria must be numbered AC-1, AC-2, ... with no gaps or repeats")
        )
    for name, _, text in criteria:
        if not text:
            failures.append(Failure(6, f"{name} has no text"))

    if 6 not in spec.sections:
        return failures  # already reported by rule 4

    planned: dict[str, list[str]] = {}
    for cells in _table_rows(spec.sections[6][1]):
        if cells and re.fullmatch(r"AC-\d+", cells[0]):
            planned[cells[0]] = cells

    for name in dict.fromkeys(name for name, _, _ in criteria):
        row = planned.get(name)
        if row is None:
            failures.append(Failure(6, f"{name} is missing from the test plan table"))
            continue
        test = row[1] if len(row) > 1 else ""
        kind = row[2].lower() if len(row) > 2 else ""
        if not test:
            failures.append(Failure(6, f"{name} has no test named in the test plan"))
        if kind not in TEST_KINDS:
            failures.append(Failure(6, f"{name} needs a test kind: one of {', '.join(TEST_KINDS)}"))
    known = {name for name, _, _ in criteria}
    for name in planned:
        if name not in known:
            failures.append(Failure(6, f"the test plan names {name}, which is not a criterion"))
    return failures


def check_open_questions(spec: Spec, for_approval: bool) -> list[Failure]:
    if not for_approval and spec.header.get("status") != "approved":
        return []
    if 7 not in spec.sections:
        return []  # mini specs may leave the section out
    content = _normalise(spec.sections[7][1]).rstrip(".").lower()
    if content != "none":
        return [Failure(7, "open questions remain; section 7 must read 'None' before approval")]
    return []


def check_approval(spec: Spec) -> list[Failure]:
    approval = spec.header.get("approval")
    if not isinstance(approval, dict):
        return []  # already reported by rule 2
    status = spec.header.get("status")
    filled = {key: value for key, value in approval.items() if str(value).strip()}

    if status == "draft":
        if filled:
            return [Failure(8, "the approval block is filled in but the status is draft")]
        return []
    if status != "approved":
        return []

    failures: list[Failure] = []
    for key in ("approved_by", "approved_on", "fingerprint"):
        if key not in filled:
            failures.append(Failure(8, f"status is approved but approval '{key}' is empty"))
    if "approved_on" in filled:
        try:
            date.fromisoformat(str(filled["approved_on"]))
        except ValueError:
            failures.append(Failure(8, "approval 'approved_on' must be a date such as 2026-11-26"))
    if "fingerprint" in filled and filled["fingerprint"] != fingerprint(spec.path):
        failures.append(
            Failure(
                8,
                "the spec was changed after approval (fingerprint does not match); it must be approved again",
            )
        )
    independent = filled.get("independent_review")
    size = spec.header.get("size")
    if independent not in INDEPENDENT_REVIEW_VALUES:
        failures.append(
            Failure(
                8,
                "approval 'independent_review' must be one of: " + ", ".join(INDEPENDENT_REVIEW_VALUES),
            )
        )
    elif size == "mini" and independent != "not required":
        failures.append(Failure(8, "a mini spec's independent_review must be 'not required'"))
    elif size in ("standard", "full") and independent == "not required":
        failures.append(Failure(8, f"a {size} spec's independent_review must be 'done' or 'not done'"))
    return failures


def check_review_records(spec: Spec) -> list[Failure]:
    """An approved spec must have its reviews on record for the approved text."""
    if spec.header.get("status") != "approved":
        return []
    approval = spec.header.get("approval")
    if not isinstance(approval, dict):
        return []
    import review_records  # imported here: review_records itself imports this module

    try:
        screening = review_records.latest(spec.path, review_records.SPEC_REVIEWER)
        independent = review_records.latest(spec.path, review_records.INDEPENDENT)
    except review_records.RecordError as error:
        return [Failure(9, str(error))]

    failures: list[Failure] = []
    if screening is None or screening.get("outcome") != review_records.READY:
        failures.append(Failure(9, "no record that the spec reviewer found this exact text ready"))
    if approval.get("independent_review") == "done" and (
        independent is None or independent.get("outcome") != review_records.DONE
    ):
        failures.append(
            Failure(9, "the stamp says the independent review was done, but there is no record of it")
        )
    return failures


def check_spec(
    path: Path,
    *,
    known_ids: set[str] | None,
    template_sections: dict[int, str],
    for_approval: bool = False,
) -> list[Failure]:
    try:
        spec = read_spec(path)
    except SpecFormatError as error:
        return [Failure(2, str(error))]
    except (OSError, UnicodeDecodeError) as error:
        return [Failure(2, f"the file cannot be read: {error}")]

    failures: list[Failure] = []
    failures += check_name(spec)
    failures += check_header(spec)
    failures += check_requirements(spec, known_ids)
    failures += check_sections(spec, template_sections)
    failures += check_minimum_size(spec)
    failures += check_criteria(spec)
    failures += check_open_questions(spec, for_approval)
    failures += check_approval(spec)
    failures += check_review_records(spec)
    return failures


def find_specs(specs_dir: Path) -> list[Path]:
    """Every markdown file in the specs folder except the template and the README."""
    if not specs_dir.is_dir():
        return []
    return sorted(path for path in specs_dir.glob("*.md") if path.name not in IGNORED_NAMES)


def check_unique_ids(paths: list[Path]) -> dict[Path, list[Failure]]:
    seen: dict[str, Path] = {}
    failures: dict[Path, list[Failure]] = {}
    for path in paths:
        match = FILE_NAME.match(path.name)
        if not match:
            continue
        spec_id = match.group(1)
        if spec_id in seen:
            failures.setdefault(path, []).append(
                Failure(1, f"{spec_id} is already used by {seen[spec_id].name}")
            )
        else:
            seen[spec_id] = path
    return failures


# --------------------------------------------------------------------------
# Command line
# --------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check specs against the spec rules.")
    parser.add_argument("paths", nargs="*", type=Path, help="spec files (default: all specs)")
    parser.add_argument(
        "--for-approval",
        action="store_true",
        help="strict check used before approval: open questions must be 'None'",
    )
    parser.add_argument("--specs-dir", type=Path, default=DEFAULT_SPECS_DIR)
    parser.add_argument("--requirements", type=Path, default=DEFAULT_REQUIREMENTS)
    args = parser.parse_args(argv)

    all_specs = find_specs(args.specs_dir)
    targets = [path.resolve() for path in args.paths] if args.paths else all_specs
    if not targets:
        print("No specs to check.")
        return 0

    known_ids = load_requirement_ids(args.requirements)
    template_sections = load_template_sections(args.specs_dir)
    duplicate_failures = check_unique_ids(all_specs)

    failed = 0
    for path in targets:
        if not path.is_file():
            print(f"FAIL  {path.name}")
            print("      [rule 1] the file does not exist")
            failed += 1
            continue
        failures = check_spec(
            path,
            known_ids=known_ids,
            template_sections=template_sections,
            for_approval=args.for_approval,
        )
        failures += duplicate_failures.get(path, [])
        if failures:
            failed += 1
            print(f"FAIL  {path.name}")
            for failure in sorted(failures, key=lambda item: item.rule):
                print(f"      [rule {failure.rule}] {failure.message}")
        else:
            print(f"PASS  {path.name}")

    total = len(targets)
    print(f"\n{total - failed} of {total} spec(s) passed.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
