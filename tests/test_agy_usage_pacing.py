"""Tests for agy-usage-pacing.py, the utility behind Antigravity's /usage-pacing.

A stub binary stands in for `agy` (via AGY_USAGE_BIN), returning synthetic
`agy usage --json` payloads so the suite never reaches the network or
~/.gemini/antigravity-cli/. Seconds stand in for hours via --poll and --margin.
"""

from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timezone
import errno
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch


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
        self.env.update(
            AGY_USAGE_BIN=str(stub),
            STUB_STATE=str(self.state),
            XDG_STATE_HOME=str(self.work / "state"),
            ANTIGRAVITY_CONVERSATION_ID="test-conversation",
        )

    def tearDown(self):
        shutil.rmtree(self.work)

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


class IdleTests(Harness):
    """An idle conversation is not woken: its watchers keep events to themselves."""

    def flag(self, conversation="test-conversation"):
        return self.work / "state/agent-toolbox/usage-pacing/agy" / f"{conversation}.idle"

    def start(self, *args):
        return subprocess.Popen(
            [sys.executable, str(SCRIPT), "--poll", "0.1", "--margin", "1", *args],
            env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )

    def run_hook(self, payload):
        return subprocess.run(
            [sys.executable, str(SCRIPT), "busy", "--hook"],
            env=self.env, input=payload, capture_output=True, text=True, timeout=10,
        )

    def status_stdout(self):
        now = time.time()
        self.write(two_groups((20, now + 3600), (30, now + 86400)))
        out = self.run_tool("--group", "gemini", "status")
        self.assertEqual(out.returncode, 0, out.stderr)
        return out.stdout

    def test_idle_and_busy_keep_one_flag_per_conversation(self):
        # Neither idle nor busy needs --group or invokes `agy usage --json`.
        Path(f"{self.state}.fail").write_text("should not run agy\n")
        out = self.run_tool("idle")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertTrue(self.flag().exists())
        Path(f"{self.state}.fail").unlink()
        self.assertIn("session: idle", self.status_stdout())

        out = self.run_tool("busy")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertFalse(self.flag().exists())
        self.assertIn("session: busy", self.status_stdout())

    def test_status_reports_missing_conversation_id(self):
        del self.env["ANTIGRAVITY_CONVERSATION_ID"]
        self.assertIn("session: no ANTIGRAVITY_CONVERSATION_ID", self.status_stdout())

    def test_pre_invocation_hook_clears_only_on_turn_start_for_payload_conversation(self):
        self.run_tool("idle")
        other = self.flag("other-conversation")
        other.write_text("idle\n")

        # Follow-up invocation within the same turn (invocationNum > 0) must keep idle.
        out = self.run_hook(json.dumps({
            "hookEventName": "PreInvocation",
            "conversationId": "other-conversation",
            "invocationNum": 1,
        }))
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(json.loads(out.stdout), {})
        self.assertTrue(other.exists())
        self.assertTrue(self.flag().exists())

        # Start of a turn (invocationNum == 0) clears only the payload conversation.
        out = self.run_hook(json.dumps({
            "hookEventName": "PreInvocation",
            "conversationId": "other-conversation",
            "invocationNum": 0,
        }))
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(json.loads(out.stdout), {})
        self.assertFalse(other.exists())
        self.assertTrue(self.flag().exists())

        # Protojson may omit invocationNum when it is 0; treat omission as turn start.
        out = self.run_hook(json.dumps({
            "hookEventName": "PreInvocation",
            "conversationId": "test-conversation",
        }))
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(json.loads(out.stdout), {})
        self.assertFalse(self.flag().exists())

    def test_flag_commands_never_exit_2_and_reject_invalid_hook_inputs(self):
        self.run_tool("idle")
        bad_payloads = (
            "not json",
            "[]",
            "{}",
            json.dumps({"conversationId": ""}),
            json.dumps({"conversationId": 42}),
            json.dumps({"conversationId": "../escape"}),
            json.dumps({"conversationId": "test-conversation", "invocationNum": -1}),
            json.dumps({"conversationId": "test-conversation", "invocationNum": True}),
            json.dumps({"conversationId": "test-conversation", "invocationNum": "0"}),
        )
        for bad in bad_payloads:
            with self.subTest(payload=bad):
                out = self.run_hook(bad)
                self.assertEqual(out.returncode, 1)
                self.assertEqual(out.stdout, "")
        # Environment conversation flag must remain intact after rejected hook calls.
        self.assertTrue(self.flag().exists())
        self.assertFalse((self.work / "state/agent-toolbox/usage-pacing/escape.idle").exists())

        del self.env["ANTIGRAVITY_CONVERSATION_ID"]
        out = self.run_tool("idle")
        self.assertEqual(out.returncode, 1)
        self.assertIn("no session id", out.stderr)

    def test_filesystem_errors_exit_1_and_hint_bypass_sandbox_on_rofs(self):
        with patch.dict(os.environ, self.env), \
             patch.object(pacing.IdleFlag, "set_idle",
                          side_effect=OSError(errno.EROFS, "Read-only file system")), \
             redirect_stderr(io.StringIO()) as err:
            self.assertEqual(pacing.main(["idle"]), 1)
        self.assertIn("BypassSandbox=true", err.getvalue())

        payload = json.dumps({"conversationId": "test-conversation", "invocationNum": 0})
        with patch.dict(os.environ, self.env), \
             patch.object(pacing.sys, "stdin", io.StringIO(payload)), \
             patch.object(pacing.IdleFlag, "set_busy", side_effect=PermissionError("denied")), \
             redirect_stderr(io.StringIO()) as err:
            self.assertEqual(pacing.main(["busy", "--hook"]), 1)
        self.assertIn("denied", err.getvalue())

        # Unwritable missing state dir (as inside Antigravity's terminal sandbox) must fail loudly.
        with patch.dict(os.environ, self.env), \
             patch.object(pacing, "_state_dir_writable", return_value=False), \
             redirect_stderr(io.StringIO()) as err:
            self.assertEqual(pacing.main(["busy"]), 1)
        self.assertIn("BypassSandbox=true", err.getvalue())

    def test_an_idle_alarm_speaks_once_the_conversation_is_busy(self):
        reset = time.time() + 3600
        self.write(two_groups((60, reset), (30, reset + 86400)))
        self.run_tool("idle")
        proc = self.start("--group", "gemini", "alarm")
        try:
            time.sleep(0.6)
            self.assertIsNone(proc.poll(), "an idle session must not be woken for PACE")
            self.write(two_groups((96, reset), (30, reset + 86400)))
            time.sleep(0.6)
            self.assertIsNone(proc.poll(), "nor for PAUSE")
            self.flag().unlink()
            out, _ = proc.communicate(timeout=10)
        finally:
            proc.kill()
        self.assertTrue(out.startswith("PAUSE: the 5-hour window is at 96%"), out)

    def test_another_conversation_s_flag_does_not_quiet_this_one(self):
        reset = time.time() + 3600
        self.write(two_groups((60, reset), (30, reset + 86400)))
        other = self.flag("other-conversation")
        other.parent.mkdir(parents=True)
        other.write_text("idle\n")
        out = self.run_tool("--group", "gemini", "alarm")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertTrue(out.stdout.startswith("PACE"), out.stdout)

    def test_an_idle_wake_stays_armed_through_a_release(self):
        reset = time.time() + 1
        self.write(two_groups((100, reset), (40, reset + 86400)))
        self.write(two_groups((0, None), (41, reset + 86400)), ".next")
        Path(f"{self.state}.promote_at").write_text(str(reset + 0.5))
        self.run_tool("idle")
        with self.assertRaises(subprocess.TimeoutExpired):
            self.run_tool("--group", "gemini", "wake", timeout=3.5)

    def test_a_wake_that_finds_its_conversation_busy_resumes(self):
        reset = time.time() + 1
        self.write(two_groups((100, reset), (40, reset + 86400)))
        self.write(two_groups((0, None), (41, reset + 86400)), ".next")
        Path(f"{self.state}.promote_at").write_text(str(reset + 0.5))
        self.run_tool("idle")
        self.run_tool("busy")
        out = self.run_tool("--group", "gemini", "wake")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertTrue(out.stdout.startswith("RESUME"), out.stdout)

    def test_flags_left_by_ended_conversations_are_removed(self):
        old = self.flag("ended-conversation")
        old.parent.mkdir(parents=True)
        old.write_text("idle\n")
        week_ago = time.time() - pacing.IDLE_KEEP - 60
        os.utime(old, (week_ago, week_ago))
        self.run_tool("idle")
        self.assertFalse(old.exists())
        self.assertTrue(self.flag().exists())


if __name__ == "__main__":
    unittest.main()
