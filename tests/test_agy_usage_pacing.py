"""Tests for agy-usage-pacing.py, the utility behind Antigravity's /usage-pacing.

A stub binary stands in for `agy` (via AGY_USAGE_BIN), returning synthetic
`agy usage --json` payloads so the suite never reaches the network or
~/.gemini/antigravity-cli/. Seconds stand in for hours via --poll and --margin.
"""

from datetime import datetime, timezone
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest


REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "harnesses/agy/scripts/agy-usage-pacing.py"

spec = importlib.util.spec_from_file_location("agy_usage_pacing", SCRIPT)
pacing = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pacing)

# Stub `agy`: handles `agy usage --json` by reading STUB_STATE, or failing when
# STUB_STATE.fail exists. If STUB_STATE.next exists and STUB_STATE.promote_after
# has passed (or STUB_STATE.consume_next is set), promotes `.next` into place.
STUB = """#!/usr/bin/env python3
import os, sys, time
if sys.argv[1:] != ["usage", "--json"]:
    sys.stderr.write(f"unexpected args: {sys.argv[1:]}\\n")
    sys.exit(2)
state = os.environ["STUB_STATE"]
fail = state + ".fail"
if os.path.exists(fail):
    sys.stderr.write(open(fail).read())
    sys.exit(1)
nxt = state + ".next"
promote = state + ".promote_at"
if os.path.exists(nxt):
    ready = True
    if os.path.exists(promote):
        ready = time.time() >= float(open(promote).read().strip())
    if ready:
        os.replace(nxt, state)
        if os.path.exists(promote):
            os.remove(promote)
if not os.path.exists(state):
    sys.stderr.write("not logged in\\n")
    sys.exit(1)
sys.stdout.write(open(state).read())
"""


def stamp(epoch):
    if epoch is None:
        return "1970-01-01T00:00:00Z"
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat()


def make_group(name, prefix, description, five=(0, None), week=(0, None)):
    def bucket(window, used_pct, reset):
        return {
            "id": f"{prefix}-{window}",
            "name": "Five Hour Limit Remaining" if window == "5h" else "Weekly Limit Remaining",
            "window": window,
            "remaining_fraction": max(0.0, min(1.0, 1.0 - used_pct / 100.0)),
            "reset_time": stamp(reset),
        }
    return {
        "name": name,
        "description": description,
        "buckets": [bucket("weekly", *week), bucket("5h", *five)],
    }


def payload(*groups):
    return {
        "conversation_id": "",
        "status": "SUCCESS",
        "command": {"name": "usage", "data": {"groups": list(groups)}},
    }


def two_groups(gemini_five=(10, None), gemini_week=(20, None),
               claude_five=(0, None), claude_week=(0, None)):
    return payload(
        make_group(
            "Gemini Models", "gemini",
            "Models within this group: Gemini 4 Neon, Gemini 4 Carbon",
            five=gemini_five, week=gemini_week,
        ),
        make_group(
            "Claude and GPT models", "3p",
            "Models within this group: Claude Opus 5.5, Claude Sonnet 5.5",
            five=claude_five, week=claude_week,
        ),
    )


class GroupSelectionTests(unittest.TestCase):
    def setUp(self):
        self.groups = two_groups()["command"]["data"]["groups"]

    def test_selects_by_group_name_prefix_or_model(self):
        self.assertEqual(pacing.select_group(self.groups, "Gemini Models")["name"],
                         "Gemini Models")
        self.assertEqual(pacing.select_group(self.groups, "gemini")["name"],
                         "Gemini Models")
        self.assertEqual(pacing.select_group(self.groups, "Gemini 4 Neon")["name"],
                         "Gemini Models")
        self.assertEqual(pacing.select_group(self.groups, "3p")["name"],
                         "Claude and GPT models")
        self.assertEqual(pacing.select_group(self.groups, "Claude Opus 5.5")["name"],
                         "Claude and GPT models")

    def test_requires_group_when_multiple_exist(self):
        with self.assertRaises(pacing.Unavailable) as ctx:
            pacing.select_group(self.groups, None)
        self.assertIn("Multiple quota groups", str(ctx.exception))
        self.assertIn("Gemini Models", str(ctx.exception))
        self.assertIn("Claude and GPT models", str(ctx.exception))

    def test_auto_selects_single_group(self):
        only = [self.groups[0]]
        self.assertEqual(pacing.select_group(only, None)["name"], "Gemini Models")

    def test_refuses_unknown_or_ambiguous_group(self):
        with self.assertRaises(pacing.Unavailable) as ctx:
            pacing.select_group(self.groups, "nonexistent")
        self.assertIn("matched no quota group", str(ctx.exception))
        with self.assertRaises(pacing.Unavailable) as ctx:
            pacing.select_group(self.groups, "models")
        self.assertIn("matched multiple quota groups", str(ctx.exception))

    def test_epoch_zero_reset_time_parses_as_none(self):
        snap = pacing.snapshot_from_group(self.groups[1], time.time())
        self.assertEqual(snap.windows["five_hour"], (0.0, None))
        self.assertEqual(snap.windows["seven_day"], (0.0, None))


class Harness(unittest.TestCase):
    def setUp(self):
        base = Path(os.environ.get("TMPDIR") or Path.home() / "tmp")
        base.mkdir(parents=True, exist_ok=True)
        self.work = Path(tempfile.mkdtemp(dir=base, prefix="agy-usage-pacing-"))
        self.state = self.work / "usage.json"
        stub = self.work / "agy"
        stub.write_text(STUB)
        stub.chmod(0o755)
        self.env = {k: v for k, v in os.environ.items()
                    if k not in ("GEMINI_API_KEY", "GOOGLE_API_KEY")}
        self.env.update(AGY_USAGE_BIN=str(stub), STUB_STATE=str(self.state))

    def tearDown(self):
        for path in sorted(self.work.rglob("*"), reverse=True):
            path.unlink()
        self.work.rmdir()

    def write(self, data, suffix=""):
        Path(f"{self.state}{suffix}").write_text(json.dumps(data))

    def run_tool(self, *args, timeout=20):
        return subprocess.run(
            [sys.executable, str(SCRIPT), "--poll", "0.1", "--margin", "1", *args],
            env=self.env, capture_output=True, text=True, timeout=timeout,
        )


class StatusTests(Harness):
    def test_status_names_group_and_watchers_for_each_verdict(self):
        now = time.time()
        self.write(two_groups((20, now + 3600), (30, now + 86400)))
        out = self.run_tool("--group", "gemini", "status")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("group: Gemini Models", out.stdout)
        self.assertIn("verdict: OK", out.stdout)
        self.assertIn("--group 'Gemini Models' wake", out.stdout)
        self.assertIn("--group 'Gemini Models' alarm\n", out.stdout)

        self.write(two_groups((60, now + 3600), (30, now + 86400)))
        out = self.run_tool("--group", "gemini", "status")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("verdict: PACE, at most 3 subagents", out.stdout)
        self.assertIn("--group 'Gemini Models' alarm --advised", out.stdout)

        self.write(two_groups((20, now + 3600), (96, now + 86400)))
        out = self.run_tool("--group", "gemini", "status")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("verdict: PAUSE, the weekly window", out.stdout)
        self.assertNotIn("--group 'Gemini Models' alarm", out.stdout)

    def test_status_hints_bypass_sandbox_on_read_only_fs(self):
        Path(f"{self.state}.fail").write_text(
            "Failed to start: open /home/u/.gemini/antigravity-cli/installation_id: read-only file system\n"
        )
        out = self.run_tool("--group", "gemini", "status")
        self.assertEqual(out.returncode, 2)
        self.assertIn("BypassSandbox=true", out.stderr)

    def test_status_reports_api_key_when_no_groups_returned(self):
        self.env["GEMINI_API_KEY"] = "fake-key"
        self.write(payload())
        out = self.run_tool("status")
        self.assertEqual(out.returncode, 2)
        self.assertIn("GEMINI_API_KEY", out.stderr)


class AlarmAndWakeTests(Harness):
    def test_advised_alarm_waits_for_pause_and_preserves_group(self):
        reset = time.time() + 3600
        self.write(two_groups((60, reset), (30, reset + 86400)))
        proc = subprocess.Popen(
            [sys.executable, str(SCRIPT), "--poll", "0.1", "--group", "gemini",
             "alarm", "--advised", stamp(reset)],
            env=self.env, stdout=subprocess.PIPE, text=True,
        )
        try:
            time.sleep(0.5)
            self.assertIsNone(proc.poll(), "an advised window must not fire PACE again")
            self.write(two_groups((96, reset), (30, reset + 86400)))
            out, _ = proc.communicate(timeout=10)
        finally:
            proc.kill()
        self.assertEqual(proc.returncode, 0)
        self.assertTrue(out.startswith("PAUSE: the 5-hour window is at 96%"), out)
        self.assertIn("--group 'Gemini Models' wake", out)

    def test_wake_resumes_after_reset_and_preserves_group(self):
        reset = time.time() + 1
        self.write(two_groups((100, reset), (40, reset + 86400)))
        self.write(two_groups((0, None), (41, reset + 86400)), ".next")
        Path(f"{self.state}.promote_at").write_text(str(reset + 0.5))
        out = self.run_tool("--group", "gemini", "wake")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertGreaterEqual(time.time(), reset + 1)
        self.assertTrue(out.stdout.startswith("RESUME: the 5-hour window reset"), out.stdout)
        self.assertIn("weekly: 41% used", out.stdout)
        self.assertIn("--group 'Gemini Models' alarm", out.stdout)

    def test_wake_falls_back_to_clock_when_post_reset_fetch_fails(self):
        reset = time.time() + 1
        self.write(two_groups((100, reset), (40, reset + 86400)))
        proc = subprocess.Popen(
            [sys.executable, str(SCRIPT), "--poll", "0.1", "--margin", "1",
             "--group", "gemini", "wake"],
            env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        try:
            time.sleep(0.4)
            Path(f"{self.state}.fail").write_text("network down\n")
            out, err = proc.communicate(timeout=10)
        finally:
            proc.kill()
        self.assertEqual(proc.returncode, 0, err)
        self.assertIn("The reset passed by the clock", out)
        self.assertIn("network down", out)


if __name__ == "__main__":
    unittest.main()
