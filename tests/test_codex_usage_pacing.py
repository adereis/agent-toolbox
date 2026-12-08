"""Codex quota mapping, wake decisions and service isolation."""

from contextlib import redirect_stderr, redirect_stdout
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "harnesses/codex/scripts/codex-usage-pacing.py"
spec = importlib.util.spec_from_file_location("codex_usage_pacing", SCRIPT)
pacing = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pacing)

THREAD = "f1000000-0000-4000-8000-000000000001"
OTHER = "f1000000-0000-4000-8000-000000000002"
INVOCATION = "f2000000000040008000000000000001"
NOW = 2000000000


def quota(minutes, used, reset):
    return {"windowDurationMins": minutes, "usedPercent": used, "resetsAt": reset}


def reading(five=(0, NOW + 600), week=(0, NOW + 86400), now=NOW):
    return pacing.Snapshot(now, {"five_hour": five, "seven_day": week})


class QuotaTests(unittest.TestCase):
    def test_selects_codex_and_maps_windows_by_duration(self):
        result = {
            "rateLimits": {"primary": quota(300, 99, NOW + 1)},
            "rateLimitsByLimitId": {
                "other": {"primary": quota(300, 99, NOW + 2)},
                "codex": {
                    "primary": quota(10080, 70, NOW + 86400),
                    "secondary": quota(300, 54, NOW + 300),
                },
            },
        }
        snapshot = pacing.snapshot_from_limits(result, NOW)
        self.assertEqual(snapshot.windows, reading((54, NOW + 300), (70, NOW + 86400)).windows)
        self.assertEqual(pacing.verdict(snapshot, NOW), ("pace", "five_hour"))

    def test_legacy_and_unstarted_windows(self):
        snapshot = pacing.snapshot_from_limits(
            {"rateLimits": {"primary": quota(300, 0, None), "secondary": None}}, NOW)
        self.assertEqual(snapshot.windows, {"five_hour": (0, None), "seven_day": (None, None)})

    def test_overage_still_holds_until_reset(self):
        reset = NOW + 10
        snapshot = pacing.snapshot_from_limits(
            {"rateLimits": {"primary": quota(300, 101, reset)}}, NOW)
        self.assertEqual(snapshot.hot(NOW), {"five_hour": reset})

    def test_other_buckets_and_invalid_windows_cannot_yield_ok(self):
        for result in (
            {"rateLimits": {"limitId": "other", "primary": quota(300, 10, NOW + 10)}},
            {"rateLimits": {"primary": quota(300, 100, None)}},
            {"rateLimits": {"primary": quota(15, 20, NOW + 10)}},
        ):
            with self.subTest(result=result), self.assertRaises(pacing.ReadError):
                pacing.snapshot_from_limits(result, NOW)

    def test_daemon_refuses_api_provider_and_account(self):
        daemon = pacing.Daemon(Path("/fictional.sock"), THREAD)
        for provider, account in (("openai_api", "chatgpt"), ("openai", "apiKey")):
            thread = {"id": THREAD, "ephemeral": False, "modelProvider": provider,
                      "status": {"type": "active"}}
            replies = [{}, {"thread": thread}, {"account": {"type": account}}]
            with self.subTest(provider=provider, account=account), \
                 patch.object(daemon, "connect") as connect, \
                 patch.object(daemon, "call", side_effect=replies) as calls, \
                 self.assertRaises(pacing.Unavailable):
                daemon.read(require_loaded=True)
            connect.assert_called_once()
            self.assertNotIn("account/rateLimits/read", [c.args[2] for c in calls.call_args_list])

    def test_daemon_requires_a_saved_thread_loaded_on_arm(self):
        daemon = pacing.Daemon(Path("/fictional.sock"), THREAD)
        thread = {"id": THREAD, "ephemeral": False, "modelProvider": "openai",
                  "status": {"type": "notLoaded"}}
        with patch.object(daemon, "connect"), \
             patch.object(daemon, "call", side_effect=[{}, {"thread": thread}]), \
             self.assertRaisesRegex(pacing.Unavailable, "daemon-backed"):
            daemon.read(require_loaded=True)


class WakeTests(unittest.TestCase):
    def test_weekly_threshold_release_and_margin(self):
        release = NOW + 30
        window = (96, release + 16 * 3600)
        wake = pacing.Wake()
        self.assertFalse(wake.observe(reading(week=window), NOW))
        self.assertEqual(wake.deadline, release + 120)
        self.assertFalse(wake.observe(reading(week=window), release + 119))
        self.assertEqual(wake.delay(release + 119), 1)
        self.assertTrue(wake.observe(reading(week=window), release + 120))

    def test_overlapping_pause_and_exhausted_weekly_extend_the_wake(self):
        wake = pacing.Wake()
        five_reset = NOW + 300
        week_reset = NOW + 600
        self.assertFalse(wake.observe(reading(five=(98, five_reset)), NOW))
        self.assertFalse(wake.observe(reading(week=(100, week_reset)), five_reset + 120))
        self.assertEqual(wake.deadline, week_reset + 120)
        self.assertTrue(wake.observe(reading(), week_reset + 120))

    def test_stale_quota_cannot_wake_and_later_read_wakes_once(self):
        daemon = pacing.Daemon(Path("/fictional.sock"), THREAD)
        reset = NOW + 30
        snapshots = [reading(five=(100, reset)), pacing.ReadError("temporary error"),
                     reading(now=reset + 180), reading(now=reset + 240)]
        with tempfile.TemporaryDirectory(dir=Path.home() / "tmp") as directory:
            environment = {"RUNTIME_DIRECTORY": directory, "INVOCATION_ID": INVOCATION}
            with patch.dict(os.environ, environment), \
                 patch.object(pacing.time, "time", side_effect=[
                     NOW, NOW, reset + 120, reset + 180, reset + 180, reset + 240, reset + 240,
                 ]), patch.object(pacing.time, "sleep", side_effect=[None, None, None, StopIteration]), \
                 patch.object(daemon, "read", side_effect=snapshots), \
                 patch.object(pacing, "queue_wake") as queue, \
                 redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()), \
                 self.assertRaises(StopIteration):
                pacing.watch(daemon, "/fictional/codex")
            queue.assert_called_once_with("/fictional/codex", daemon, INVOCATION)
            published = json.loads((Path(directory) / "reading.json").read_text())
            self.assertIsNone(published["deadline"])

    def test_queue_targets_exact_thread_and_warns_without_queueing_twice(self):
        daemon = pacing.Daemon(Path("/fictional.sock"), THREAD)
        reply = subprocess.CompletedProcess([], 0, "", "Warning: queued but could not resume")
        stderr = io.StringIO()
        with patch.object(pacing, "run", return_value=reply) as run, \
             redirect_stdout(io.StringIO()), redirect_stderr(stderr):
            pacing.queue_wake("/fictional/codex", daemon, INVOCATION)
        run.assert_called_once()
        command = run.call_args.args
        self.assertEqual(command[:7], ("/fictional/codex", "queue", "--remote", "unix:///fictional.sock",
                                      "--resume", "--thread", THREAD))
        self.assertIn(INVOCATION, command[-1])
        self.assertIn("queued but could not resume", stderr.getvalue())


class ServiceTests(unittest.TestCase):
    def test_names_are_isolated_by_codex_home_and_thread(self):
        names = {pacing.service_name(f"/fictional/{home}", thread)
                 for home in ("a", "b") for thread in (THREAD, OTHER)}
        self.assertEqual(len(names), 4)

    def test_off_targets_only_this_thread_and_does_not_contact_daemon(self):
        environment = {"CODEX_HOME": "/fictional/local", "CODEX_THREAD_ID": THREAD}
        service = pacing.service_name(Path(environment["CODEX_HOME"]), THREAD)
        with patch.dict(os.environ, environment), \
             patch.object(pacing, "service_info", return_value=INVOCATION), \
             patch.object(pacing.Daemon, "read") as read, \
             patch.object(pacing, "run", return_value=subprocess.CompletedProcess([], 0, "", "")) as run, \
             redirect_stdout(io.StringIO()):
            self.assertEqual(pacing.main(["off"]), 0)
        run.assert_called_once_with("systemctl", "--user", "stop", service + ".service")
        read.assert_not_called()

    def test_stale_queued_wake_cannot_activate_a_replaced_service(self):
        with patch.object(pacing, "service_info", return_value=INVOCATION), \
             patch.object(pacing.Daemon, "read") as read, redirect_stderr(io.StringIO()):
            self.assertEqual(pacing.main(["--thread", THREAD, "status", "--wake-id", OTHER]), 2)
        read.assert_not_called()

    def test_armed_status_uses_worker_snapshot_and_ignores_other_invocations(self):
        with tempfile.TemporaryDirectory(dir=Path.home() / "tmp") as directory:
            directory = Path(directory)
            wake = pacing.Wake()
            quota = reading(five=(96, NOW + 300))
            wake.observe(quota, NOW)
            pacing.write_reading(directory, INVOCATION, wake, quota)
            with patch.object(pacing.time, "time", return_value=NOW):
                self.assertEqual(pacing.read_watcher(directory, OTHER), (None, None))
                snapshot, deadline = pacing.read_watcher(directory, INVOCATION)
            self.assertEqual(snapshot.hot(NOW), quota.hot(NOW))
            self.assertEqual(deadline, wake.deadline)


if __name__ == "__main__":
    unittest.main()
