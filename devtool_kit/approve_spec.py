#!/usr/bin/env python3
"""Approve a spec: run the strict check, then write the approval stamp.

Usage:
    python3.12 devtool_kit/approve_spec.py docs/specs/SPEC-001-short-name.md
    python3.12 devtool_kit/approve_spec.py --without-independent-review docs/specs/SPEC-001-short-name.md

Before stamping, the reviews must be on record for the exact text being
approved (see review_records.py): the spec reviewer must have found it ready,
and for Full and Standard specs the independent review by the second model
must have been done. If the second model was unavailable, the CTO may approve
with --without-independent-review; the stamp then says "not done".

The stamp records who approved, the date, and a fingerprint of the spec text.
check_spec.py fails any approved spec whose text no longer matches its
fingerprint, so a spec edited after approval must be approved again.

This command is run only on the CTO's instruction. The repository settings
make every run ask for confirmation first.

Exit code 0 when the spec is approved (or already was), 1 when it is refused.

Python 3.12, standard library only.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import check_spec
import review_records

APPROVAL_KEYS = ("approved_by", "approved_on", "fingerprint", "independent_review")
# A stale stamp or stale review records are what a new approval replaces.
STALE_APPROVAL_RULES = (8, 9)


def git_user_name(repo: Path) -> str | None:
    try:
        result = subprocess.run(
            ["git", "-C", str(repo), "config", "user.name"],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return None
    name = result.stdout.strip()
    return name or None


def write_stamp(
    text: str, *, approved_by: str, approved_on: str, fingerprint: str, independent_review: str
) -> str:
    """Return the spec text with status set to approved and the stamp filled in.

    Only the status line and the approval block are touched; these are exactly
    the parts the fingerprint leaves out.
    """
    values = {
        "approved_by": approved_by,
        "approved_on": approved_on,
        "fingerprint": fingerprint,
        "independent_review": independent_review,
    }
    lines = text.replace("\r\n", "\n").split("\n")
    end = next(i for i in range(1, len(lines)) if lines[i].strip() == "---")

    result: list[str] = [lines[0]]
    in_approval = False
    status_written = False
    stamp_written = False
    for line in lines[1:end]:
        if in_approval and line[:1] in (" ", "\t"):
            continue  # old stamp lines are replaced below
        in_approval = False
        if line.startswith("status:"):
            result.append("status: approved")
            status_written = True
        elif line.startswith("approval:"):
            result.append(line)
            result.extend(f"  {key}: {values[key]}" for key in APPROVAL_KEYS)
            in_approval = True
            stamp_written = True
        else:
            result.append(line)
    if not status_written or not stamp_written:
        raise check_spec.SpecFormatError("the header has no status line or no approval block")
    return "\n".join(result + lines[end:])


def review_evidence(path: Path, without_independent_review: bool) -> tuple[str, list[str]]:
    """What the stamp should say about the independent review, and what is missing."""
    missing: list[str] = []
    size = check_spec.read_spec(path).header.get("size")
    try:
        screening = review_records.latest(path, review_records.SPEC_REVIEWER)
        independent = review_records.latest(path, review_records.INDEPENDENT)
    except review_records.RecordError as error:
        return "", [str(error)]

    if screening is None:
        missing.append("the spec reviewer has not reviewed this exact text")
    elif screening.get("outcome") != review_records.READY:
        missing.append("the spec reviewer's verdict on this text is NOT READY")

    if size == "mini":
        return "not required", missing
    if independent is not None and independent.get("outcome") == review_records.DONE:
        return "done", missing
    if without_independent_review:
        return "not done", missing
    missing.append(
        "the independent review has not been done for this exact text "
        "(the CTO may approve anyway with --without-independent-review)"
    )
    return "", missing


def approve(
    path: Path,
    *,
    specs_dir: Path,
    requirements: Path,
    approved_by: str,
    today: date | None = None,
    without_independent_review: bool = False,
) -> tuple[bool, list[str]]:
    """Approve the spec at `path`. Returns (approved, lines to print)."""
    known_ids = check_spec.load_requirement_ids(requirements)
    template_sections = check_spec.load_template_sections(specs_dir)

    def run_check() -> list[check_spec.Failure]:
        failures = check_spec.check_spec(
            path,
            known_ids=known_ids,
            template_sections=template_sections,
            for_approval=True,
        )
        duplicates = check_spec.check_unique_ids(check_spec.find_specs(specs_dir))
        return failures + duplicates.get(path, [])

    before = run_check()
    if not before:
        spec = check_spec.read_spec(path)
        if spec.header.get("status") == "approved":
            return True, [f"ALREADY APPROVED  {path.name} (unchanged since approval)"]

    # A stale or missing stamp is what this command repairs; anything else refuses.
    blocking = [failure for failure in before if failure.rule not in STALE_APPROVAL_RULES]
    if blocking:
        lines = [f"REFUSED  {path.name}"]
        lines += [
            f"      [rule {failure.rule}] {failure.message}"
            for failure in sorted(blocking, key=lambda item: item.rule)
        ]
        return False, lines

    independent_review, missing = review_evidence(path, without_independent_review)
    if missing:
        return False, [f"REFUSED  {path.name}"] + [f"      [reviews] {line}" for line in missing]

    original = path.read_text(encoding="utf-8")
    stamped = write_stamp(
        original,
        approved_by=approved_by,
        approved_on=(today or date.today()).isoformat(),
        fingerprint=check_spec.fingerprint(path),
        independent_review=independent_review,
    )
    path.write_text(stamped, encoding="utf-8")

    after = run_check()
    if after:
        path.write_text(original, encoding="utf-8")
        lines = [f"REFUSED  {path.name} (the stamped spec did not pass; nothing was changed)"]
        lines += [f"      [rule {failure.rule}] {failure.message}" for failure in after]
        return False, lines

    spec = check_spec.read_spec(path)
    approval = spec.header["approval"]
    if not isinstance(approval, dict):
        raise check_spec.SpecFormatError("the approval block is missing")
    criteria = sum(1 for line in spec.sections[5][1].split("\n") if check_spec.CRITERION.match(line.strip()))
    return True, [
        f"APPROVED  {path.name}",
        f"      size: {spec.header['size']}   criteria: {criteria}   "
        f"by: {approval['approved_by']}   on: {approval['approved_on']}",
        f"      fingerprint: {approval['fingerprint']}",
        f"      independent review: {approval['independent_review']}",
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Approve a spec and write its stamp.")
    parser.add_argument("path", type=Path, help="the spec file to approve")
    parser.add_argument("--specs-dir", type=Path, default=None)
    parser.add_argument("--requirements", type=Path, default=check_spec.DEFAULT_REQUIREMENTS)
    parser.add_argument(
        "--without-independent-review",
        action="store_true",
        help="approve although the second model's review is not on record; the stamp says so",
    )
    args = parser.parse_args(argv)

    path = args.path.resolve()
    if not path.is_file():
        print(f"REFUSED  {args.path} (the file does not exist)")
        return 1
    if path.name in check_spec.IGNORED_NAMES:
        print(f"REFUSED  {path.name} (not a spec)")
        return 1

    approved_by = git_user_name(check_spec.REPO_ROOT)
    if not approved_by:
        print("REFUSED  no git user name is set, so the approver cannot be recorded")
        return 1

    specs_dir = (args.specs_dir or path.parent).resolve()
    approved, lines = approve(
        path,
        specs_dir=specs_dir,
        requirements=args.requirements,
        approved_by=approved_by,
        without_independent_review=args.without_independent_review,
    )
    print("\n".join(lines))
    return 0 if approved else 1


if __name__ == "__main__":
    sys.exit(main())
