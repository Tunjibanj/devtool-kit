#!/usr/bin/env python3
"""Evidence that a part of the repository passed its gates, kept for reuse.

A part whose files have not changed is not checked again: the gate runner
reuses the evidence of the run that last checked exactly those files. What
ties evidence to files is a fingerprint of their content, never a date.

Three rules hold the whole of it:
  - valid:   evidence counts only if it can be read in full, names this part
             and this fingerprint, and records a pass for every gate it covers
  - tied to: the part's own folders, what its gates read elsewhere, the check
             scripts and the pipeline file
  - dies:    when any of those files changes, the fingerprint changes and the
             evidence is simply never found again; nothing has to delete it

The dependency scan is never covered: its answer depends on the public list
of known holes, which changes while the files stay the same.

Python 3.12, standard library only.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

import check_criteria

EVIDENCE_DIR = Path(".devtool_kit") / "evidence"
RESULTS_DIR = Path(".devtool_kit") / "test-results"
RECORD = "evidence.json"
RESULTS = "test-results.xml"
# Read by every part's gates: the check scripts with their settings, and the
# pipeline file, which pins the version of every tool.
ALWAYS_READ = (
    "devtool_kit/",
    ".github/workflows/ci.yml",
    # Settings files a tool looks for by itself in the folder it runs from, or above it.
    # None need exist: one that appears changes every part's fingerprint.
    "pyproject.toml",
    "setup.cfg",
    "tox.ini",
    "mypy.ini",
    ".mypy.ini",
    ".coveragerc",
    "ruff.toml",
    ".ruff.toml",
    "pytest.ini",
    ".python-version",
    "uv.lock",
    "uv.toml",
    "package.json",
    "tsconfig.json",
)
WORK_DIR = ".devtool_kit"
NEVER_REUSED = frozenset({5})
TESTS_GATE = 7
PASSED = "PASS"


class EvidenceError(Exception):
    """The fingerprint could not be worked out, so nothing is reused or saved."""


@dataclass(frozen=True)
class Evidence:
    part: str
    fingerprint: str
    commit: str
    uncommitted_changes: bool
    gates: frozenset[int]


def _git(root: Path, *arguments: str) -> str:
    result = subprocess.run(["git", *arguments], cwd=root, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise EvidenceError(f"git failed ({' '.join(arguments[:2])}): {result.stderr.strip()}")
    return result.stdout


def fingerprint(root: Path, paths: tuple[str, ...], also_reads: tuple[str, ...] = ()) -> str:
    """One value for the exact content and path of every file a part's gates read.

    The files are those git tracks, or would track, so ignored files are left
    out. A file that has been deleted is left out too, which changes the value.
    """
    places = [*paths, *also_reads, *ALWAYS_READ]
    listed = _git(root, "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", *places)
    digest = hashlib.sha256()
    for name in sorted({name for name in listed.split("\0") if name}):
        path = root / name
        if path.is_symlink():
            # A link is its target: pointing it elsewhere is a change.
            digest.update(name.encode("utf-8", "surrogateescape") + b"\0link\0")
            digest.update(str(path.readlink()).encode("utf-8", "surrogateescape"))
            continue
        if not path.is_file():
            continue
        try:
            content = path.read_bytes()
        except OSError as error:
            raise EvidenceError(f"{name} cannot be read: {error}") from error
        digest.update(name.encode("utf-8", "surrogateescape"))
        digest.update(b"\0")
        digest.update(hashlib.sha256(content).digest())
    return "sha256:" + digest.hexdigest()


def tracked_results(root: Path) -> list[str]:
    """Files under the saved-results folder that git tracks. There must be none.

    The folder is ignored by git, but a file can still be added by force. A
    committed record would be found by the next run and believed, so a run
    refuses to start while any exists. If git cannot be asked, that is said
    as one entry, so that the run stops too.
    """
    inside = subprocess.run(
        ["git", "rev-parse", "--git-dir"], cwd=root, capture_output=True, text=True, check=False
    )
    if inside.returncode != 0:
        return []  # not a git repository: nothing here can have been committed
    try:
        return [name for name in _git(root, "ls-files", "-z", "--", WORK_DIR).split("\0") if name]
    except EvidenceError as error:
        return [f"(git could not be asked: {error})"]


def uncommitted_changes(root: Path) -> bool:
    try:
        return bool(_git(root, "status", "--porcelain").strip())
    except EvidenceError:
        return True


def folder(root: Path, part: str) -> Path:
    return root / EVIDENCE_DIR / part


def load(root: Path, part: str, wanted: str, needed: frozenset[int]) -> Evidence | None:
    """The part's evidence, if it is valid for exactly this fingerprint and covers `needed`.

    Anything short of that is treated as no evidence at all: unreadable
    evidence is never a pass.
    """
    record = folder(root, part) / RECORD
    try:
        data = json.loads(record.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict) or data.get("part") != part or data.get("fingerprint") != wanted:
        return None
    gates = data.get("gates")
    commit = data.get("commit")
    dirty = data.get("uncommitted_changes")
    if not isinstance(gates, dict) or not gates or not isinstance(commit, str) or not isinstance(dirty, bool):
        return None
    if not all(isinstance(number, str) and number.isdigit() for number in gates):
        return None
    if any(result != PASSED for result in gates.values()):
        return None
    covered = frozenset(int(number) for number in gates)
    if covered & NEVER_REUSED or not needed <= covered:
        return None
    if TESTS_GATE in covered and not check_criteria.load_results(folder(root, part)):
        return None
    return Evidence(part=part, fingerprint=wanted, commit=commit, uncommitted_changes=dirty, gates=covered)


def restore_results(root: Path, part: str) -> None:
    """Put the part's saved test results back where the whole-repository gates read them."""
    saved = folder(root, part) / RESULTS
    if saved.is_file():
        target = root / RESULTS_DIR / f"{part}.xml"
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(saved, target)


def remove(root: Path, part: str) -> None:
    shutil.rmtree(folder(root, part), ignore_errors=True)


def save(root: Path, part: str, value: str, gates: frozenset[int], commit: str) -> bool:
    """Replace the part's evidence with a record of this run. False if it could not be kept."""
    covered = gates - NEVER_REUSED
    results = root / RESULTS_DIR / f"{part}.xml"
    if not covered or (TESTS_GATE in covered and not results.is_file()):
        return False
    target = folder(root, part)
    remove(root, part)
    try:
        target.mkdir(parents=True, exist_ok=True)
        if TESTS_GATE in covered:
            shutil.copyfile(results, target / RESULTS)
        record = {
            "part": part,
            "fingerprint": value,
            "commit": commit,
            "uncommitted_changes": uncommitted_changes(root),
            "gates": {str(number): PASSED for number in sorted(covered)},
        }
        (target / RECORD).write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    except OSError:
        remove(root, part)
        return False
    return True
