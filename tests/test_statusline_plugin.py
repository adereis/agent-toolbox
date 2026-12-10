"""The statusline mod, checked and tested by Claude Code's own plugin tools.

The mod's behavior is tested in TypeScript beside it
(harnesses/claude-code/plugins/statusline/tests/), under `claude plugin
test`, which runs it against the engine's real hook chain. This suite runs
that and `claude plugin validate --strict`, which type-checks the module
against the installed build's API, so both join ./tests/run.sh.

Both need the `claude` CLI. Without it the suite is skipped by name rather
than passing, so a run without Claude Code says what it did not check.
"""

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
PLUGIN = REPO / "harnesses/claude-code/plugins/statusline"
CLAUDE = shutil.which("claude")


@unittest.skipUnless(CLAUDE, "needs the claude CLI on PATH (Claude Code 2.1.341 or later)")
class StatuslinePluginTests(unittest.TestCase):
    def run_claude(self, *args):
        # A private config dir keeps the user's profile out of the check, and
        # the check out of the user's profile.
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as config:
            env = {**os.environ, "CLAUDE_CONFIG_DIR": config}
            return subprocess.run(
                [CLAUDE, "plugin", *args, str(PLUGIN)],
                capture_output=True, text=True, env=env, timeout=300,
            )

    def test_validates_strictly_including_types(self):
        result = self.run_claude("validate", "--strict")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_mod_suite_passes(self):
        result = self.run_claude("test")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertRegex(result.stdout + result.stderr, r"\b0 fail\b")


if __name__ == "__main__":
    unittest.main()
