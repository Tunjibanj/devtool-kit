"""Tests for SPEC-002, routine library updates: the update settings, and the
check that GitHub's security settings are switched on.

Run from the repository root:
    python3.12 devtool_kit/run_unittests.py
"""

from __future__ import annotations

import io
import re
import shutil
import stat
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

KIT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(KIT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from repo_files import repo_file

import check_github_settings

SETTINGS = repo_file(".github/dependabot.yml")
CHECK_TOOLS = ["ruff", "mypy", "pytest", "pytest-cov", "coverage"]


def blocks() -> dict[str, str]:
    """The settings file, split into the text for each source."""
    text = SETTINGS.read_text(encoding="utf-8")
    parts = re.split(r'(?m)^  - package-ecosystem: "([^"]+)"\n', text)
    return dict(zip(parts[1::2], parts[2::2], strict=True))


class UpdateSettings(unittest.TestCase):
    def test_update_settings_watch_two_sources_weekly_with_a_wait(self) -> None:
        # example: SPEC-002 AC-1 (docs/examples/specs)
        sources = blocks()
        self.assertEqual(["uv", "github-actions"], list(sources))
        self.assertIn('directory: "/api"', sources["uv"])
        self.assertIn('directory: "/"', sources["github-actions"])
        for name, block in sources.items():
            self.assertIn('interval: "weekly"', block, name)
            self.assertIn('day: "monday"', block, name)
            self.assertIn('timezone: "Europe/Berlin"', block, name)
            self.assertIn("open-pull-requests-limit: 10", block, name)
            self.assertRegex(block, r"cooldown:\n\s+default-days: 7", name)

    def test_update_settings_group_only_patch_updates(self) -> None:
        # example: SPEC-002 AC-2 (docs/examples/specs)
        for name, block in blocks().items():
            self.assertEqual(1, len(re.findall(r"(?m)^      [\w-]+:\n", block.split("groups:\n")[1])), name)
            types = re.findall(r'(?m)^          - "(\w+)"', block.split("update-types:")[1])
            self.assertEqual(["patch"], types, name)

    def test_update_settings_leave_out_the_check_tools(self) -> None:
        # example: SPEC-002 AC-3 (docs/examples/specs)
        ignored = re.findall(r'dependency-name: "([^"]+)"', blocks()["uv"])
        self.assertEqual(sorted(CHECK_TOOLS), sorted(ignored))


# A stand-in for the GitHub command-line tool that answers the two settings questions.
STAND_IN = """#!{python}
import sys
target = sys.argv[-1]
if target.endswith("vulnerability-alerts"):
    if "{alerts}" == "off":
        sys.stderr.write("gh: Not Found (HTTP 404)")
        sys.exit(1)
    sys.exit(0)
if target.endswith("automated-security-fixes"):
    sys.stdout.write('{fixes}')
    sys.exit(0)
sys.exit(2)
"""


class SecuritySettings(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root)

    def run_check(self, alerts: str, fixes: str) -> tuple[int, str]:
        path = self.root / "fake-gh"
        path.write_text(STAND_IN.format(python=sys.executable, alerts=alerts, fixes=fixes), encoding="utf-8")
        path.chmod(path.stat().st_mode | stat.S_IXUSR)
        output = io.StringIO()
        with redirect_stdout(output):
            code = check_github_settings.main(["--gh-executable", str(path)], root=self.root)
        return code, output.getvalue()

    def test_security_settings_check_fails_when_either_is_off(self) -> None:
        # example: SPEC-002 AC-4 (docs/examples/specs)
        code, output = self.run_check("on", '{"enabled": true, "paused": false}')
        self.assertEqual(0, code, output)
        self.assertIn("PASS  Alerts for vulnerable libraries", output)
        self.assertIn("PASS  Security updates", output)

        code, output = self.run_check("off", '{"enabled": true, "paused": false}')
        self.assertEqual(1, code)
        self.assertIn("FAIL  Alerts for vulnerable libraries: switched off", output)

        code, output = self.run_check("on", '{"enabled": false, "paused": false}')
        self.assertEqual(1, code)
        self.assertIn("FAIL  Security updates: switched off", output)

        code, output = self.run_check("on", '{"enabled": true, "paused": true}')
        self.assertEqual(1, code)
        self.assertIn("FAIL  Security updates: paused", output)

        code, _ = self.run_check("on", "not json")
        self.assertEqual(1, code)

    def test_github_unreachable_is_a_failure(self) -> None:
        output = io.StringIO()
        with redirect_stdout(output):
            code = check_github_settings.main(["--gh-executable", "no-such-gh-tool-xyz"], root=self.root)
        self.assertEqual(1, code)
        self.assertIn("FAIL", output.getvalue())


if __name__ == "__main__":
    unittest.main()
