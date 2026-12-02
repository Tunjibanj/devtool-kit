#!/usr/bin/env python3
"""Run the quality gates in fixed order and report pass or fail.

Usage:
    python3.12 devtool_kit/run_gates.py fast          # after each task
    python3.12 devtool_kit/run_gates.py full          # before a pull request, and in the pipeline
    python3.12 devtool_kit/run_gates.py full --parts api,devtool_kit
    python3.12 devtool_kit/run_gates.py fast --changed-since main
    python3.12 devtool_kit/run_gates.py full --fresh        # reuse nothing
    python3.12 devtool_kit/run_gates.py full --no-save      # reuse, but keep no evidence
    python3.12 devtool_kit/run_gates.py fingerprint         # each part's fingerprint

The ten gates, their order and which of them are in the fast set are fixed
here. The settings file (gates.toml) only says which command runs each gate
for each part of the repository.

The runner forms no opinion: a gate passes when its command exits with 0
(when a gate has several commands, when every one of them does).

Results:
    PASS        every check ran and passed                      exit code 0
    FAIL        at least one check failed                       exit code 1
    INCOMPLETE  nothing failed, but a gate is not built yet     exit code 2

A missing tool is a failure, never a skip.

A part whose files have not changed since it last passed is not checked
again: its gates are reported as REUSED, with the commit the evidence came
from, and count as passed (see evidence.py). The gates on the whole
repository, and each part's dependency scan, run every time.

Python 3.12, standard library only.
"""

from __future__ import annotations

import argparse
import json
import shlex
import subprocess
import sys
import tomllib
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import evidence

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG = Path(__file__).resolve().parent / "gates.toml"
RESULT_FILE = Path(".devtool_kit") / "gates-last.json"

GATES = {
    1: "Formatting and lint",
    2: "Type checking",
    3: "Secret scan",
    4: "Security scan",
    5: "Dependency scan",
    6: "Spec check",
    7: "Tests",
    8: "Coverage at least 80%",
    9: "Criteria have tests",
    10: "Map gap check",
}
FAST_GATES = frozenset({1, 2, 3, 6, 7})
# Gates that every part with code must have, either for that part or for the
# whole repository. The others are checks on the repository as a whole.
PER_PART_GATES = frozenset({1, 2, 4, 5, 7, 8})

REPOSITORY = "repository"
NOT_BUILT = "not built"
DEFAULT_TIMEOUT = 600
OUTPUT_TAIL_LINES = 200

PASS, FAIL, NOT_BUILT_STATUS = "PASS", "FAIL", "NOT BUILT"
REUSED = "REUSED"
INCOMPLETE = "INCOMPLETE"
EXIT_CODES = {PASS: 0, FAIL: 1, INCOMPLETE: 2}


class ConfigError(Exception):
    """The settings file is missing something or contradicts the fixed gates."""


@dataclass(frozen=True)
class Part:
    name: str
    paths: tuple[str, ...]
    code_marker: str
    # What the part's gates read outside its own folders; part of its fingerprint.
    also_reads: tuple[str, ...] = ()


@dataclass(frozen=True)
class GateEntry:
    number: int
    part: str
    commands: tuple[str, ...] = ()
    cwd: str | None = None
    timeout: int = DEFAULT_TIMEOUT
    note: str = ""
    incomplete_exit_code: int | None = None

    @property
    def built(self) -> bool:
        return bool(self.commands)


@dataclass
class Config:
    parts: dict[str, Part]
    entries: list[GateEntry]


@dataclass
class Row:
    number: int
    name: str
    part: str
    status: str
    detail: str = ""
    output: str = field(default="", repr=False)
    # For a REUSED check: the commit its evidence was saved on.
    reused_from: str = ""
    reused_uncommitted: bool = False


# --------------------------------------------------------------------------
# Settings
# --------------------------------------------------------------------------


def load_config(path: Path) -> Config:
    if not path.is_file():
        raise ConfigError(f"settings file not found: {path}")
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as error:
        raise ConfigError(f"settings file cannot be read: {error}") from error

    parts: dict[str, Part] = {}
    for name, raw in data.get("parts", {}).items():
        if name == REPOSITORY:
            raise ConfigError(f"'{REPOSITORY}' is reserved and cannot be a part name")
        paths = raw.get("paths")
        marker = raw.get("code_marker")
        if not isinstance(paths, list) or not paths or not isinstance(marker, str):
            raise ConfigError(f"part '{name}' needs 'paths' (a list) and 'code_marker'")
        also_reads = raw.get("also_reads", [])
        if not isinstance(also_reads, list) or not all(isinstance(p, str) and p for p in also_reads):
            raise ConfigError(f"part '{name}': 'also_reads' must be a list of files or folders")
        parts[name] = Part(name=name, paths=tuple(paths), code_marker=marker, also_reads=tuple(also_reads))

    entries: list[GateEntry] = []
    seen: set[tuple[int, str]] = set()
    for raw in data.get("gate", []):
        number = raw.get("number")
        if number not in GATES:
            raise ConfigError(f"gate number must be 1 to 10, got {number!r}")
        label = f"gate {number} ({GATES[number]})"
        if raw.get("name") != GATES[number]:
            raise ConfigError(f"{label}: 'name' must be exactly \"{GATES[number]}\"")
        part = raw.get("part")
        if part != REPOSITORY and part not in parts:
            raise ConfigError(f"{label}: unknown part {part!r}")
        if (number, part) in seen:
            raise ConfigError(f"{label}: listed twice for part '{part}'")
        seen.add((number, part))

        command = raw.get("command")
        status = raw.get("status")
        if (command is None) == (status is None):
            raise ConfigError(f"{label}, part '{part}': give either 'command' or 'status'")
        if status is not None and status != NOT_BUILT:
            raise ConfigError(f"{label}, part '{part}': the only status allowed is \"{NOT_BUILT}\"")
        commands: tuple[str, ...] = ()
        if command is not None:
            listed = [command] if isinstance(command, str) else command
            if (
                not isinstance(listed, list)
                or not listed
                or not all(isinstance(item, str) and item.strip() for item in listed)
            ):
                raise ConfigError(
                    f"{label}, part '{part}': 'command' must be a command, or a list of commands"
                )
            commands = tuple(listed)
        timeout = raw.get("timeout", DEFAULT_TIMEOUT)
        if not isinstance(timeout, int) or timeout <= 0:
            raise ConfigError(f"{label}, part '{part}': 'timeout' must be a number of seconds")
        entries.append(
            GateEntry(
                number=number,
                part=part,
                commands=commands,
                cwd=raw.get("cwd"),
                timeout=timeout,
                note=str(raw.get("note", "")),
                incomplete_exit_code=raw.get("incomplete_exit_code"),
            )
        )

    missing = sorted(set(GATES) - {entry.number for entry in entries})
    if missing:
        names = ", ".join(f"{number} ({GATES[number]})" for number in missing)
        raise ConfigError(f"every gate must appear in the settings; missing: {names}")
    return Config(parts=parts, entries=entries)


# --------------------------------------------------------------------------
# Which parts
# --------------------------------------------------------------------------


def parts_with_code(config: Config, root: Path) -> list[str]:
    return [name for name, part in config.parts.items() if (root / part.code_marker).exists()]


def parts_for_files(config: Config, files: list[str]) -> list[str]:
    """The parts to check for a list of changed file paths, in settings order.

    A part is checked when a file changed in its own folders, or in anything
    its gates read elsewhere: a change to one part checks every part
    connected to it.
    """
    touched = [
        name
        for name, part in config.parts.items()
        if any(file.startswith(prefix) for file in files for prefix in (*part.paths, *part.also_reads))
    ]
    return touched


def changed_files(root: Path, base: str) -> list[str]:
    """Files changed since `base`, including uncommitted and untracked ones."""
    commands = (
        ["git", "diff", "--name-only", f"{base}...HEAD"],
        ["git", "diff", "--name-only", "HEAD"],
        ["git", "ls-files", "--others", "--exclude-standard"],
    )
    files: set[str] = set()
    for command in commands:
        result = subprocess.run(command, cwd=root, capture_output=True, text=True, check=False)
        if result.returncode != 0:
            raise ConfigError(f"git failed ({' '.join(command)}): {result.stderr.strip()}")
        files.update(line for line in result.stdout.splitlines() if line)
    return sorted(files)


# --------------------------------------------------------------------------
# Running
# --------------------------------------------------------------------------


def _tail(text: str) -> str:
    lines = text.rstrip("\n").split("\n")
    if len(lines) <= OUTPUT_TAIL_LINES:
        return "\n".join(lines)
    hidden = len(lines) - OUTPUT_TAIL_LINES
    return f"... ({hidden} earlier lines not shown)\n" + "\n".join(lines[-OUTPUT_TAIL_LINES:])


def run_entry(entry: GateEntry, root: Path) -> Row:
    """Run a gate's command, or each of its commands in turn; all must succeed."""
    row = Row(number=entry.number, name=GATES[entry.number], part=entry.part, status=PASS)
    if not entry.built:
        row.status = NOT_BUILT_STATUS
        row.detail = entry.note
        return row

    cwd = root / entry.cwd if entry.cwd else root
    for command in entry.commands:
        arguments = shlex.split(command)
        try:
            result = subprocess.run(
                arguments,
                cwd=cwd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                timeout=entry.timeout,
                check=False,
            )
        except FileNotFoundError:
            row.status = FAIL
            row.detail = f"tool not installed: {arguments[0]}"
            return row
        except NotADirectoryError:
            row.status = FAIL
            row.detail = f"folder not found: {entry.cwd}"
            return row
        except subprocess.TimeoutExpired as error:
            row.status = FAIL
            row.detail = f"timed out after {entry.timeout} seconds"
            output = error.stdout or ""
            row.output = _tail(output if isinstance(output, str) else output.decode(errors="replace"))
            return row

        if entry.incomplete_exit_code is not None and result.returncode == entry.incomplete_exit_code:
            # The check ran and nothing failed, but it says parts of itself are not built.
            row.status = NOT_BUILT_STATUS
            row.detail = entry.note or "partly built"
            row.output = _tail(result.stdout or "")
            return row
        if result.returncode != 0:
            row.status = FAIL
            row.detail = f"exit code {result.returncode}"
            row.output = f"$ {command}\n" + _tail(result.stdout or "")
            return row
    return row


def plan(config: Config, gate_set: str, parts: list[str]) -> list[GateEntry | Row]:
    """What a run consists of: the entries to run, in order, or failure rows.

    A part with code that lacks a required gate gets a failure row, so that a
    new part cannot be added without its gates.
    """
    numbers = sorted(FAST_GATES if gate_set == "fast" else GATES)
    order = [REPOSITORY, *config.parts]
    by_key = {(entry.number, entry.part): entry for entry in config.entries}

    items: list[GateEntry | Row] = []
    for number in numbers:
        for part in order:
            entry = by_key.get((number, part))
            if part == REPOSITORY:
                if entry:
                    items.append(entry)
                continue
            if part not in parts:
                continue
            if entry:
                items.append(entry)
            elif number in PER_PART_GATES and (number, REPOSITORY) not in by_key:
                items.append(
                    Row(
                        number=number,
                        name=GATES[number],
                        part=part,
                        status=FAIL,
                        detail="not configured for this part",
                    )
                )
    return items


def overall(rows: list[Row]) -> str:
    if any(row.status == FAIL for row in rows):
        return FAIL
    if any(row.status == NOT_BUILT_STATUS for row in rows):
        return INCOMPLETE
    return PASS


def _fingerprint(part: Part, root: Path) -> str:
    """The part's fingerprint, or nothing when it cannot be worked out."""
    try:
        return evidence.fingerprint(root, part.paths, part.also_reads)
    except evidence.EvidenceError as error:
        # Said aloud: otherwise every run would quietly check everything, and nobody would know why.
        print(f"NOTE  {part.name}: nothing is reused or saved, its fingerprint cannot be worked out: {error}")
        return ""


def _run_part(
    part: Part, items: list[GateEntry | Row], rows: list[Row | None], root: Path, reuse: bool, save: bool
) -> None:
    """Run one part's gates, or reuse the evidence that they passed on exactly these files."""
    mine = [index for index, item in enumerate(items) if item.part == part.name]
    reusable = [index for index in mine if items[index].number not in evidence.NEVER_REUSED]
    # Evidence stands for all of the part's reusable gates or for none of them.
    entries = [items[index] for index in reusable]
    complete = all(isinstance(entry, GateEntry) and entry.built for entry in entries)
    needed = frozenset(items[index].number for index in reusable)
    before = _fingerprint(part, root) if complete and needed else ""

    found = evidence.load(root, part.name, before, needed) if reuse and before else None
    if found:
        evidence.restore_results(root, part.name)
        detail = f"evidence from commit {found.commit[:10] or 'unknown'}"
        if found.uncommitted_changes:
            detail += ", saved with uncommitted changes"
        for index in reusable:
            rows[index] = Row(
                number=items[index].number,
                name=GATES[items[index].number],
                part=part.name,
                status=REUSED,
                detail=detail,
                reused_from=found.commit,
                reused_uncommitted=found.uncommitted_changes,
            )
    for index in mine:
        item = items[index]
        if rows[index] is None and isinstance(item, GateEntry):
            rows[index] = run_entry(item, root)

    if found or not save:
        return
    statuses = [row.status for row in (rows[index] for index in reusable) if row is not None]
    if FAIL in statuses:
        # Whatever else is the case: evidence never outlives a failure of the part.
        evidence.remove(root, part.name)
        return
    unchanged = (
        bool(before) and all(status == PASS for status in statuses) and _fingerprint(part, root) == before
    )
    # Saved only if no file changed while the gates were running.
    if unchanged and not evidence.save(root, part.name, before, needed, current_commit(root)):
        print(f"NOTE  {part.name}: passed, but its evidence could not be saved, so it will be checked again")


def run(
    config: Config, gate_set: str, parts: list[str], root: Path, *, reuse: bool = True, save: bool = True
) -> list[Row]:
    """The parts first, each run or reused; then the gates on the whole repository."""
    items = plan(config, gate_set, parts)
    rows: list[Row | None] = [item if isinstance(item, Row) else None for item in items]
    for name in parts:
        _run_part(config.parts[name], items, rows, root, reuse, save)
    for index, item in enumerate(items):
        if rows[index] is None and isinstance(item, GateEntry):
            rows[index] = run_entry(item, root)
    return [row for row in rows if row is not None]


# --------------------------------------------------------------------------
# Reporting
# --------------------------------------------------------------------------


def render(gate_set: str, parts: list[str], idle: list[str], rows: list[Row]) -> str:
    lines = [f"GATES ({gate_set})  parts: {', '.join(parts) if parts else 'none'}", ""]
    name_width = max(len(name) for name in GATES.values())
    part_width = max([len(REPOSITORY), *(len(row.part) for row in rows)])
    for row in rows:
        line = f"{row.number:>2}  {row.name:<{name_width}}  {row.part:<{part_width}}  {row.status}"
        if row.detail:
            line += f"   {row.detail}"
        lines.append(line)
    for part in idle:
        lines.append(f"    {'(no code yet)':<{name_width}}  {part:<{part_width}}  NOTHING TO CHECK")

    result = overall(rows)
    failed = sum(row.status == FAIL for row in rows)
    pending = sum(row.status == NOT_BUILT_STATUS for row in rows)
    summary = f"RESULT: {result}"
    if result == FAIL:
        summary += f" ({failed} of {len(rows)} checks failed)"
    elif result == INCOMPLETE:
        summary += f" (nothing failed, but {pending} of {len(rows)} checks are not built yet)"
    else:
        summary += f" ({len(rows)} checks)"
    reused = sum(row.status == REUSED for row in rows)
    if reused:
        summary += f"\nReused: {reused} of {len(rows)} checks, from evidence that the same files passed."
    lines += ["", summary]

    for row in rows:
        if row.status == FAIL and row.output:
            lines += ["", f"--- {row.number} {row.name} ({row.part}) ---", row.output]
    return "\n".join(lines)


def current_commit(root: Path) -> str:
    result = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=root, capture_output=True, text=True, check=False
    )
    return result.stdout.strip() if result.returncode == 0 else ""


def save_result(
    path: Path, gate_set: str, parts: list[str], idle: list[str], rows: list[Row], root: Path
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    record = {
        "set": gate_set,
        "result": overall(rows),
        "finished_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "commit": current_commit(root),
        "parts": parts,
        "parts_without_code": idle,
        "checks": [asdict(row) for row in rows],
    }
    path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")


# --------------------------------------------------------------------------
# Command line
# --------------------------------------------------------------------------


def main(argv: list[str] | None = None, *, root: Path = REPO_ROOT) -> int:
    parser = argparse.ArgumentParser(description="Run the quality gates.")
    parser.add_argument(
        "set",
        choices=("fast", "full", "fingerprint"),
        help="which set of gates to run; or 'fingerprint' to print each part's fingerprint and run nothing",
    )
    parser.add_argument("--fresh", action="store_true", help="reuse no evidence: run everything")
    parser.add_argument("--no-save", action="store_true", help="reuse evidence, but save and remove none")
    choice = parser.add_mutually_exclusive_group()
    choice.add_argument("--parts", help="comma-separated parts to check (default: all)")
    choice.add_argument(
        "--changed-since",
        metavar="REF",
        help="check only the parts with files changed since this commit or branch",
    )
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--result-file", type=Path, default=None)
    args = parser.parse_args(argv)

    try:
        config = load_config(args.config)
        if args.parts:
            requested = [name.strip() for name in args.parts.split(",") if name.strip()]
            unknown = [name for name in requested if name not in config.parts]
            if unknown:
                raise ConfigError(f"unknown part(s): {', '.join(unknown)}")
        elif args.changed_since:
            requested = parts_for_files(config, changed_files(root, args.changed_since))
        else:
            requested = list(config.parts)
    except ConfigError as error:
        print(f"RESULT: FAIL (settings error: {error})")
        return EXIT_CODES[FAIL]

    if args.set == "fingerprint":
        try:
            for name in requested:
                part = config.parts[name]
                print(f"{name} {evidence.fingerprint(root, part.paths, part.also_reads)}")
        except evidence.EvidenceError as error:
            print(f"FAILED  {error}")
            return EXIT_CODES[FAIL]
        return EXIT_CODES[PASS]

    # Saved results belong to one machine and one run. If git tracks a file among them,
    # someone committed it, and a committed "pass" must never be believed.
    tracked = evidence.tracked_results(root)
    if tracked:
        shown = ", ".join(tracked[:3]) + (f" and {len(tracked) - 3} more" if len(tracked) > 3 else "")
        print(f"RESULT: FAIL (git tracks saved results, which must never be committed: {shown})")
        return EXIT_CODES[FAIL]

    with_code = set(parts_with_code(config, root))
    parts = [name for name in requested if name in with_code]
    idle = [name for name in requested if name not in with_code]

    rows = run(config, args.set, parts, root, reuse=not args.fresh, save=not args.no_save)
    print(render(args.set, parts, idle, rows))
    result_file = args.result_file or (root / RESULT_FILE)
    save_result(result_file, args.set, parts, idle, rows, root)
    return EXIT_CODES[overall(rows)]


if __name__ == "__main__":
    sys.exit(main())
