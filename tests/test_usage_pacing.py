"""Tests for claude-code-usage-pacing.py, the utility behind /usage-pacing.

What matters is when each watcher exits, because its exit wakes the session.
An alarm that exits too early wastes a turn. A wake that exits before the
reset leaves a blocked session with nothing to bring it back. A stub stands
in for statusline-usage.sh, so the suite never reaches the network, and
seconds stand in for hours through --poll and --margin.
"""

from datetime import datetime, timezone
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest


REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "harnesses/claude-code/scripts/claude-code-usage-pacing.py"

spec = importlib.util.spec_from_file_location("usage_pacing", SCRIPT)
pacing = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pacing)

# --path names the cache; --force promotes a prepared next reading, stamped
# with the time it was "fetched", as a real refresh after a reset would.
STUB = """#!/usr/bin/env python3
import json, os, sys, time
cache = os.environ["STUB_CACHE"]
if sys.argv[1:] == ["--path"]:
    print(cache)
elif sys.argv[1:] == ["--force"] and os.path.exists(cache + ".next"):
    with open(cache + ".next") as f:
        data = json.load(f)
    data["fetchedAtMs"] = int(time.time() * 1000)
    with open(cache, "w") as f:
        json.dump(data, f)
    os.remove(cache + ".next")
"""

BACKEND_VARS = ("CLAUDE_CODE_USE_VERTEX", "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_FOUNDRY",
                "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN",
                "ANTHROPIC_PROFILE", "ANTHROPIC_BASE_URL")


def stamp(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat()


def reading(five=(0, None), week=(0, None), fetched=None):
    """A snapshot in the shape statusline-usage.sh writes; times are epochs."""
    def window(pair):
        percent, reset = pair
        return {"utilization": percent, "resets_at": stamp(reset) if reset else None}
    return {"fetchedAtMs": int((time.time() if fetched is None else fetched) * 1000),
            "utilization": {"five_hour": window(five), "seven_day": window(week)}}


class Harness(unittest.TestCase):
    def setUp(self):
        base = Path(os.environ.get("TMPDIR") or Path.home() / "tmp")
        base.mkdir(parents=True, exist_ok=True)
        self.work = Path(tempfile.mkdtemp(dir=base, prefix="usage-pacing-"))
        self.cache = self.work / "usage.json"
        stub = self.work / "refresh"
        stub.write_text(STUB)
        stub.chmod(0o755)
        self.env = {k: v for k, v in os.environ.items() if k not in BACKEND_VARS}
        # each test's own idle flags, under a session of its own
        self.env.update(CLAUDE_USAGE_REFRESH=str(stub), STUB_CACHE=str(self.cache),
                        XDG_STATE_HOME=str(self.work / "state"), CLAUDE_CODE_SESSION_ID="test-session")

    def tearDown(self):
        shutil.rmtree(self.work)

    def write(self, data, name="usage.json"):
        (self.work / name).write_text(json.dumps(data))

    def run_tool(self, *args, timeout=20):
        return subprocess.run([sys.executable, str(SCRIPT), "--poll", "0.1", "--margin", "1",
                               *args], env=self.env, capture_output=True, text=True,
                              timeout=timeout)


class BackendTests(unittest.TestCase):
    def test_the_login_is_the_only_backend_with_plan_limits(self):
        self.assertIsNone(pacing.backend_problem({}))
        self.assertIsNone(pacing.backend_problem({"CLAUDE_CODE_USE_VERTEX": "0"}))
        self.assertIsNone(pacing.backend_problem(
            {"ANTHROPIC_BASE_URL": "https://API.anthropic.com./v1"}))
        for env in ({"CLAUDE_CODE_USE_BEDROCK": "1"}, {"ANTHROPIC_API_KEY": "k"},
                    {"CLAUDE_CODE_OAUTH_TOKEN": "t"}, {"ANTHROPIC_PROFILE": "work"},
                    {"ANTHROPIC_BASE_URL": "https://gateway.example.com:8443/v1"}):
            with self.subTest(env=env):
                self.assertIsNotNone(pacing.backend_problem(env))


class DecisionTests(unittest.TestCase):
    def snap(self, five, week, age=0):
        now = time.time()
        return pacing.Snapshot.from_json(reading(five, week, fetched=now - age)), now

    def test_the_weekly_window_gets_no_pace_advisory(self):
        snap, now = self.snap((10, time.time() + 3600), (80, time.time() + 86400))
        self.assertEqual(pacing.verdict(snap, now), ("ok", None))

    def test_pace_fires_once_per_five_hour_window(self):
        reset = time.time() + 3600
        snap, now = self.snap((55, reset), (10, reset + 86400))
        self.assertEqual(pacing.alarm_event(snap, now, None), ("PACE", "five_hour"))
        # resets_at jitters by microseconds between fetches of one window.
        self.assertIsNone(pacing.alarm_event(snap, now, reset - 0.3))
        snap, now = self.snap((55, reset + 5 * 3600), (10, reset + 86400))
        self.assertEqual(pacing.alarm_event(snap, now, reset), ("PACE", "five_hour"))

    def test_either_window_pauses_at_95(self):
        reset = time.time() + 3600
        snap, now = self.snap((20, reset), (95, reset + 86400))
        self.assertEqual(pacing.alarm_event(snap, now, None), ("PAUSE", "seven_day"))
        snap, now = self.snap((97, reset), (40, reset + 86400))
        self.assertEqual(pacing.alarm_event(snap, now, reset), ("PAUSE", "five_hour"))

    def test_the_weekly_line_rises_as_its_reset_nears(self):
        hour = 3600
        cases = (  # (weekly percent, hours to its reset) -> event, release before reset
            (96, 20, ("PAUSE", "seven_day"), 16),
            (96, 10, None, None),
            (98.5, 10, ("PAUSE", "seven_day"), 2),
            (99.4, 1, None, None),
            (100, 1, ("PAUSE", "seven_day"), 0),
        )
        for percent, hours, event, early in cases:
            with self.subTest(percent=percent, hours=hours):
                reset = time.time() + hours * hour
                snap, now = self.snap((10, time.time() + hour), (percent, reset))
                self.assertEqual(pacing.alarm_event(snap, now, None), event)
                if early is not None:
                    self.assertAlmostEqual(snap.hot(now)["seven_day"], reset - early * hour, places=3)

    def test_a_crossed_line_holds_in_an_old_reading(self):
        snap, now = self.snap((96, time.time() + 3600), (0, None), age=3600)
        self.assertEqual(pacing.alarm_event(snap, now, None), ("PAUSE", "five_hour"))

    def test_a_reading_from_before_the_reset_is_not_hot(self):
        snap, now = self.snap((100, time.time() - 60), (0, None))
        self.assertEqual(snap.hot(now), {})


class StatusTests(Harness):
    def test_status_names_the_watchers_for_each_verdict(self):
        now = time.time()
        self.write(reading((20, now + 3600), (30, now + 86400)))
        out = self.run_tool("status")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("verdict: OK", out.stdout)
        self.assertIn(f"{SCRIPT} wake", out.stdout)
        self.assertIn(f"{SCRIPT} alarm\n", out.stdout)

        self.write(reading((60, now + 3600), (30, now + 86400)))
        out = self.run_tool("status")
        self.assertIn("verdict: PACE, at most 3 sub-agents", out.stdout)
        self.assertIn("alarm --advised", out.stdout)

        self.write(reading((20, now + 3600), (96, now + 86400)))
        out = self.run_tool("status")
        self.assertIn("verdict: PAUSE, the weekly window", out.stdout)
        self.assertNotIn(f"{SCRIPT} alarm", out.stdout)

    def test_status_refuses_without_a_snapshot(self):
        out = self.run_tool("status")
        self.assertEqual(out.returncode, 2)
        self.assertIn("No usage snapshot", out.stderr)

    def test_a_gateway_session_is_refused_by_name(self):
        self.env["ANTHROPIC_BASE_URL"] = "https://gateway.example.com"
        out = self.run_tool("wake")
        self.assertEqual(out.returncode, 2)
        self.assertIn("gateway.example.com", out.stderr)


class AlarmTests(Harness):
    def test_advised_alarm_waits_for_the_pause_line(self):
        reset = time.time() + 3600
        self.write(reading((60, reset), (30, reset + 86400)))
        proc = subprocess.Popen(
            [sys.executable, str(SCRIPT), "--poll", "0.1", "alarm", "--advised", stamp(reset)],
            env=self.env, stdout=subprocess.PIPE, text=True)
        try:
            time.sleep(0.6)
            self.assertIsNone(proc.poll(), "an advised window must not fire PACE again")
            self.write(reading((96, reset), (30, reset + 86400)))
            out, _ = proc.communicate(timeout=10)
        finally:
            proc.kill()
        self.assertEqual(proc.returncode, 0)
        self.assertTrue(out.startswith("PAUSE: the 5-hour window is at 96%"), out)
        self.assertIn(f"{SCRIPT} wake", out)


class WakeTests(Harness):
    def test_wake_stays_armed_below_the_pause_line(self):
        now = time.time()
        self.write(reading((90, now + 3600), (94, now + 86400)))
        with self.assertRaises(subprocess.TimeoutExpired):
            self.run_tool("wake", timeout=1.5)

    def test_wake_resumes_the_margin_after_the_reset(self):
        reset = time.time() + 1
        self.write(reading((100, reset), (40, reset + 86400)))
        self.write(reading((0, None), (41, reset + 86400)), "usage.json.next")
        started = time.time()
        out = self.run_tool("wake")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertGreaterEqual(time.time(), reset + 1, "resumed before reset + margin")
        self.assertLess(time.time() - started, 8)
        self.assertTrue(out.stdout.startswith("RESUME: the 5-hour window reset"), out.stdout)
        self.assertIn("weekly: 41% used", out.stdout)
        self.assertIn(f"{SCRIPT} alarm", out.stdout)

    def test_wake_waits_on_for_a_window_that_crossed_meanwhile(self):
        reset = time.time() + 1
        self.write(reading((100, reset), (40, reset + 86400)))
        # The reading after the 5-hour reset finds the weekly window at its
        # line, which drops to 98% two seconds later; the wake follows that.
        week = reset + 2 + pacing.WEEKLY_LATE
        self.write(reading((0, None), (96, week)), "usage.json.next")
        out = self.run_tool("wake")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertGreaterEqual(time.time(), reset + 3)
        self.assertIn("the 5-hour window reset; the weekly window came within 16h",
                      out.stdout)

    def test_a_weekly_pause_lifts_when_its_line_moves_above_the_usage(self):
        week = time.time() + 1 + pacing.WEEKLY_LATE
        self.write(reading((20, time.time() + 3600), (97, week)))
        self.write(reading((21, time.time() + 3600), (97, week)), "usage.json.next")
        out = self.run_tool("wake")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertTrue(out.stdout.startswith(
            "RESUME: the weekly window came within 16h of its reset, where its pause "
            "line is 98%"), out.stdout)
        self.assertIn("weekly: 97% used", out.stdout)

    def test_wake_trusts_the_clock_when_no_fresh_reading_comes(self):
        reset = time.time() + 1
        self.write(reading((100, reset), (40, reset + 86400)))
        out = self.run_tool("wake")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("The reset passed by the clock", out.stdout)


class IdleTests(Harness):
    """An idle session is not woken: its watchers keep events to themselves."""

    def flag(self, session="test-session"):
        return self.work / "state/agent-toolbox/usage-pacing/claude-code" / f"{session}.idle"

    def start(self, *args):
        return subprocess.Popen([sys.executable, str(SCRIPT), "--poll", "0.1", "--margin", "1", *args],
                                env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

    def test_idle_and_busy_keep_one_flag_per_session(self):
        out = self.run_tool("idle")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertTrue(self.flag().exists())
        self.assertIn("session: idle", self.status())
        out = subprocess.run([sys.executable, str(SCRIPT), "busy", "--hook"], env=self.env,
                             input=json.dumps({"session_id": "test-session",
                                               "hook_event_name": "UserPromptSubmit"}),
                             capture_output=True, text=True, timeout=10)
        self.assertEqual((out.returncode, out.stdout), (0, ""), out.stderr)
        self.assertFalse(self.flag().exists())
        self.assertIn("session: busy", self.status())

    def status(self):
        now = time.time()
        self.write(reading((20, now + 3600), (30, now + 86400)))
        return self.run_tool("status").stdout

    def test_the_flag_commands_never_block_a_prompt(self):
        out = subprocess.run([sys.executable, str(SCRIPT), "busy", "--hook"], env=self.env,
                             input="not json", capture_output=True, text=True, timeout=10)
        self.assertEqual(out.returncode, 1)
        del self.env["CLAUDE_CODE_SESSION_ID"]
        out = self.run_tool("idle")
        self.assertEqual(out.returncode, 1)
        self.assertIn("no session id", out.stderr)
        out = subprocess.run([sys.executable, str(SCRIPT), "busy", "--hook"], env=self.env,
                             input=json.dumps({"session_id": "../escape"}),
                             capture_output=True, text=True, timeout=10)
        self.assertEqual(out.returncode, 1)
        self.assertFalse((self.work / "state/agent-toolbox/usage-pacing/escape.idle").exists())

    def test_an_idle_alarm_speaks_once_the_session_is_busy(self):
        reset = time.time() + 3600
        self.write(reading((60, reset), (30, reset + 86400)))
        self.run_tool("idle")
        proc = self.start("alarm")
        try:
            time.sleep(0.8)
            self.assertIsNone(proc.poll(), "an idle session must not be woken for PACE")
            self.write(reading((96, reset), (30, reset + 86400)))
            time.sleep(0.8)
            self.assertIsNone(proc.poll(), "nor for PAUSE")
            self.flag().unlink()
            out, _ = proc.communicate(timeout=10)
        finally:
            proc.kill()
        self.assertTrue(out.startswith("PAUSE: the 5-hour window is at 96%"), out)

    def test_another_session_s_flag_does_not_quiet_this_one(self):
        reset = time.time() + 3600
        self.write(reading((60, reset), (30, reset + 86400)))
        self.flag("other-session").parent.mkdir(parents=True)
        self.flag("other-session").write_text("idle\n")
        out = self.run_tool("alarm")
        self.assertTrue(out.stdout.startswith("PACE"), out.stdout)

    def test_an_idle_wake_stays_armed_through_a_release(self):
        reset = time.time() + 1
        self.write(reading((100, reset), (40, reset + 86400)))
        self.write(reading((0, None), (41, reset + 86400)), "usage.json.next")
        self.run_tool("idle")
        with self.assertRaises(subprocess.TimeoutExpired):
            self.run_tool("wake", timeout=4)

    def test_a_wake_that_finds_its_session_busy_resumes(self):
        reset = time.time() + 1
        self.write(reading((100, reset), (40, reset + 86400)))
        self.write(reading((0, None), (41, reset + 86400)), "usage.json.next")
        self.run_tool("idle")
        self.run_tool("busy")   # a prompt came in during the pause
        out = self.run_tool("wake")
        self.assertTrue(out.stdout.startswith("RESUME"), out.stdout)

    def test_flags_left_by_ended_sessions_are_removed(self):
        old = self.flag("ended-session")
        old.parent.mkdir(parents=True)
        old.write_text("idle\n")
        week_ago = time.time() - pacing.IDLE_KEEP - 60
        os.utime(old, (week_ago, week_ago))
        self.run_tool("idle")
        self.assertFalse(old.exists())
        self.assertTrue(self.flag().exists())


if __name__ == "__main__":
    unittest.main()
