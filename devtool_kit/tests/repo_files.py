"""The one way a tooling test reaches a real file of the repository outside devtool_kit/.

The gate runner does not check a part again while its files are unchanged.
For the tooling, "its files" must include what its tests read elsewhere, and
that list is kept in gates.toml as `also_reads`. This helper refuses any file
that is not on the list, so a test cannot quietly come to depend on a file
the fingerprint does not cover (SPEC-003).
"""

from __future__ import annotations

import tomllib
from pathlib import Path

KIT = Path(__file__).resolve().parent.parent
_ROOT = KIT.parent  # private: other files reach the repository only through repo_file()
PART = "devtool_kit"


def listed() -> tuple[str, ...]:
    """What gates.toml says the tooling's gates read outside their own folder."""
    settings = tomllib.loads((KIT / "gates.toml").read_text(encoding="utf-8"))
    return tuple(settings["parts"][PART].get("also_reads", []))


def allowed(relative: str, places: tuple[str, ...]) -> bool:
    """True for a listed file, or a file inside a listed folder (a folder ends with "/")."""
    clean = Path(relative).as_posix()
    if clean.startswith("/") or ".." in Path(clean).parts:
        return False
    return any(clean == place or (place.endswith("/") and clean.startswith(place)) for place in places)


def repo_file(relative: str) -> Path:
    """The path of a repository file a tooling test may read; an error for any other."""
    if not allowed(relative, listed()):
        raise LookupError(
            f"{relative} is not listed in also_reads for the part {PART} in devtool_kit/gates.toml. "
            "A tooling test may read a repository file outside devtool_kit/ only if it is listed there."
        )
    return _ROOT / Path(relative)
