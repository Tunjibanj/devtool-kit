#!/usr/bin/env python3
"""Start a command for the loop, and wait for it to end.

The loop scripts cannot run a command themselves: an agent runs it for them.
An agent can act or it can stop; it cannot wait. Told to "start this and wait
until it ends", an agent once started the gates and reported at once that
they had not finished, twice, and the loop could not read a result (design
decisions, section 53). So the waiting is done here, by a script:

    start   takes the command on standard input, starts it on its own, and
            returns at once. A command is started once only for an id.
    wait    does not return until the command has ended, and then prints the
            end of what it printed. If the command is still running after a
            while, it prints LOOP_STILL_RUNNING[id] and the agent simply runs
            `wait` again. No command is ever cut off: a longer command means
            more calls to `wait`, nothing else.

The agent no longer judges when a command has finished. It repeats one call
until the script says so.

Usage, from the repository root:

    python3.12 devtool_kit/loop_command.py start --id ID <<'END'
    the command, on as many lines as it needs
    END
    python3.12 devtool_kit/loop_command.py wait --id ID

The files of each command are kept under .devtool_kit/commands/<id>/.

Python 3.12, standard library only.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
import time
from pathlib import Path

COMMANDS_FOLDER = Path(".devtool_kit") / "commands"
ID_PATTERN = re.compile(r"[A-Za-z0-9._-]+")
STARTED = "LOOP_STARTED"
STILL_RUNNING = "LOOP_STILL_RUNNING"
NOT_STARTED = "LOOP_NOT_STARTED"
# How long one call to `wait` holds on before it says "still running". This is not a limit
# on the command: it only has to be shorter than the longest an agent's tool lets one call take.
DEFAULT_HOLD_SECONDS = 540.0
POLL_SECONDS = 0.5
TAIL_LINES = 150
# Runs the command with its output in a file, then records how it ended. The exit code is written
# under another name first and renamed, so that `wait` never reads a half-written file.
RUNNER = (
    'sh "$1/command.sh" > "$1/output" 2>&1; '
    'echo $? > "$1/exit_code.part"; mv "$1/exit_code.part" "$1/exit_code"'
)


def folder_for(root: Path, request_id: str) -> Path:
    return root / COMMANDS_FOLDER / request_id


def start(root: Path, request_id: str, command: str) -> int:
    folder = folder_for(root, request_id)
    if folder.exists():
        # Starting it again would run the command twice: a second push, a second paid review.
        print(f"{NOT_STARTED}[{request_id}] a command with this id was already started")
        return 1
    if not command.strip():
        print(f"{NOT_STARTED}[{request_id}] no command was given on standard input")
        return 1
    folder.mkdir(parents=True)
    (folder / "command.sh").write_text(command, encoding="utf-8")
    subprocess.Popen(
        ["sh", "-c", RUNNER, "sh", str(folder)],
        cwd=root,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,  # it must outlive this script, and the agent's own call
    )
    print(f"{STARTED}[{request_id}]")
    return 0


def tail(path: Path) -> str:
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").split("\n")
    except OSError:
        return ""
    if lines and lines[-1] == "":
        lines.pop()
    return "\n".join(lines[-TAIL_LINES:])


def wait(root: Path, request_id: str, hold: float) -> int:
    folder = folder_for(root, request_id)
    if not (folder / "command.sh").is_file():
        print(f"{NOT_STARTED}[{request_id}] no command with this id was started")
        return 1
    deadline = time.monotonic() + hold
    while not (folder / "exit_code").is_file():
        if time.monotonic() >= deadline:
            print(f"{STILL_RUNNING}[{request_id}]")
            return 0
        time.sleep(POLL_SECONDS)
    # The end of what the command printed. Its own last line says how it ended.
    print(tail(folder / "output"))
    return 0


def main(argv: list[str] | None = None, root: Path | None = None) -> int:
    parser = argparse.ArgumentParser(description="Start a command for the loop, or wait for it to end.")
    parser.add_argument("action", choices=("start", "wait"))
    parser.add_argument("--id", required=True, dest="request_id", help="the id the loop gave this request")
    parser.add_argument(
        "--for",
        type=float,
        default=DEFAULT_HOLD_SECONDS,
        dest="hold",
        help="wait: seconds to hold on before answering 'still running' (not a limit on the command)",
    )
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)
    request_id: str = args.request_id
    if not ID_PATTERN.fullmatch(request_id) or not request_id.strip("."):
        print(f"{NOT_STARTED}[{request_id}] the id cannot name a folder")
        return 1
    where = Path.cwd() if root is None else root
    if args.action == "start":
        return start(where, request_id, sys.stdin.read())
    return wait(where, request_id, args.hold)


if __name__ == "__main__":
    sys.exit(main())
