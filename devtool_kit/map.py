#!/usr/bin/env python3
"""The code map: what connects to what, built with graphify.

graphify reads the code locally and writes a graph of files, functions and
the calls and imports between them. This wrapper is the only way the map is
built, so that the settings are always the same:
    - all AI use is switched off (GRAPHIFY_BACKEND=none, code only), and no
      AI provider's key is passed to graphify at all
    - Word documents, secrets and documents are excluded (.graphifyignore)
    - the map is rebuilt whenever it is older than the code, and is never
      committed (graphify-out/ is ignored by git)

Usage:
    python3.12 devtool_kit/map.py refresh
    python3.12 devtool_kit/map.py connects api/app/orders.py api/app/refunds.py

"connects" answers, for each file: which files use it, which files it uses,
and which tests exercise it. The loop asks this before a task is built.

Python 3.12, standard library only. Needs graphify 0.9.119 installed.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
GRAPH = Path("graphify-out") / "graph.json"
PINNED_VERSION = "0.9.119"
DEPENDS = ("imports", "imports_from", "calls", "references", "inherits", "uses")
TEST_FILE = re.compile(r"(^|/)(test_[^/]+\.py|[^/]+_test\.py|[^/]+\.(test|spec)\.[jt]sx?)$")
PROVIDER_KEYS = re.compile(
    r"^(ANTHROPIC|OPENAI|GEMINI|GOOGLE|MOONSHOT|DEEPSEEK|AZURE_OPENAI|AWS|OLLAMA)_|^GRAPHIFY_"
)


class MapError(Exception):
    """The map could not be built or read."""


def _git(root: Path, *arguments: str) -> str:
    result = subprocess.run(["git", *arguments], cwd=root, capture_output=True, text=True, check=False)
    return result.stdout.strip() if result.returncode == 0 else ""


def environment() -> dict[str, str]:
    """The environment graphify runs in: no provider keys, every setting pinned."""
    env = {key: value for key, value in os.environ.items() if not PROVIDER_KEYS.match(key)}
    env.update(
        GRAPHIFY_BACKEND="none",
        GRAPHIFY_NO_AUTO_REFRESH="1",
        GRAPHIFY_NO_TIPS="1",
        GRAPHIFY_QUERY_LOG_DISABLE="1",
    )
    return env


def is_stale(root: Path) -> bool:
    path = root / GRAPH
    if not path.is_file():
        return True
    try:
        built_at = json.loads(path.read_text(encoding="utf-8")).get("built_at_commit")
    except (OSError, json.JSONDecodeError):
        return True
    if built_at != _git(root, "rev-parse", "HEAD"):
        return True
    return bool(_git(root, "status", "--porcelain"))  # uncommitted changes: rebuild to be sure


def refresh(root: Path = REPO_ROOT, *, force: bool = False) -> bool:
    """Rebuild the map if it is stale. Returns True if it was rebuilt."""
    if not force and not is_stale(root):
        return False
    try:
        version = subprocess.run(
            ["graphify", "--version"], capture_output=True, text=True, check=False, env=environment()
        ).stdout
        result = subprocess.run(
            ["graphify", "extract", ".", "--code-only"],
            cwd=root,
            capture_output=True,
            text=True,
            check=False,
            env=environment(),
            timeout=600,
        )
    except FileNotFoundError as error:
        raise MapError("graphify is not installed") from error
    except subprocess.TimeoutExpired as error:
        raise MapError("graphify did not finish within 600 seconds") from error
    if result.returncode != 0 and (root / GRAPH).is_file():
        # graphify will not overwrite a map with a smaller one, which is what
        # removing code produces. The map is never committed and is cheap to
        # build, so on any failure it is built again from nothing.
        (root / GRAPH).unlink()
        result = subprocess.run(
            ["graphify", "extract", ".", "--code-only"],
            cwd=root,
            capture_output=True,
            text=True,
            check=False,
            env=environment(),
            timeout=600,
        )
    if PINNED_VERSION not in version:
        raise MapError(f"graphify {PINNED_VERSION} is required, found: {version.strip() or 'unknown'}")
    if result.returncode != 0 or not (root / GRAPH).is_file():
        raise MapError("graphify failed: " + (result.stderr or result.stdout).strip()[-600:])
    return True


def load(root: Path = REPO_ROOT) -> dict[str, Any]:
    try:
        graph = json.loads((root / GRAPH).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise MapError(f"the map cannot be read: {error}") from error
    if not isinstance(graph, dict):
        raise MapError("the map file is not a graph")
    return graph


def file_links(graph: dict[str, Any]) -> set[tuple[str, str]]:
    """Pairs (file, file it depends on), from calls, imports and references."""
    file_of = {node["id"]: node.get("source_file") for node in graph.get("nodes", [])}
    pairs: set[tuple[str, str]] = set()
    for link in graph.get("links", []):
        if link.get("relation") not in DEPENDS:
            continue
        user, used = file_of.get(link.get("source")), file_of.get(link.get("target"))
        if user and used and user != used:
            pairs.add((user, used))
    return pairs


def connections(graph: dict[str, Any], files: list[str]) -> dict[str, dict[str, list[str]]]:
    pairs = file_links(graph)
    answer: dict[str, dict[str, list[str]]] = {}
    for file in files:
        used_by = sorted({user for user, used in pairs if used == file})
        answer[file] = {
            "used_by": [name for name in used_by if not TEST_FILE.search(name)],
            "tests": [name for name in used_by if TEST_FILE.search(name)],
            "uses": sorted({used for user, used in pairs if user == file}),
        }
    return answer


def reachable_from(graph: dict[str, Any], start: set[str]) -> set[str]:
    """Every file the starting files depend on, directly or through others."""
    depends: dict[str, set[str]] = {}
    for user, used in file_links(graph):
        depends.setdefault(user, set()).add(used)
    seen, queue = set(start), list(start)
    while queue:
        for nxt in depends.get(queue.pop(), ()):
            if nxt not in seen:
                seen.add(nxt)
                queue.append(nxt)
    return seen


def main(argv: list[str] | None = None, *, root: Path = REPO_ROOT) -> int:
    parser = argparse.ArgumentParser(description="The code map.")
    commands = parser.add_subparsers(dest="command", required=True)
    refresh_parser = commands.add_parser("refresh", help="rebuild the map if it is stale")
    refresh_parser.add_argument("--force", action="store_true")
    connects = commands.add_parser("connects", help="what uses these files, and what they use")
    connects.add_argument("files", nargs="+")
    connects.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    try:
        if args.command == "refresh":
            rebuilt = refresh(root, force=args.force)
            graph = load(root)
            print(
                f"{'REBUILT' if rebuilt else 'UP TO DATE'}  {len(graph.get('nodes', []))} nodes, "
                f"{len(graph.get('links', []))} links"
            )
            return 0
        refresh(root)
        answer = connections(load(root), [Path(name).as_posix() for name in args.files])
    except MapError as error:
        print(f"MAP FAILED  {error}")
        return 1

    if args.json:
        print(json.dumps(answer, indent=2))
        return 0
    for file, found in answer.items():
        print(file)
        for label, key in (("used by", "used_by"), ("tested by", "tests"), ("uses", "uses")):
            print(f"  {label}: {', '.join(found[key]) or 'nothing found'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
