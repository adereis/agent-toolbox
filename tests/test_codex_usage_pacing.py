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
            flag = pacing.IdleFlag("codex", THREAD, {"XDG_STATE_HOME": directory})
            environment = {"RUNTIME_DIRECTORY": directory, "INVOCATION_ID": INVOCATION}
            with patch.dict(os.environ, environment), \
                 patch.object(pacing.time, "time", side_effect=[
                     NOW, NOW, reset + 120, reset + 180, reset + 180, reset + 240, reset + 240,
                 ]), patch.object(pacing.time, "sleep", side_effect=[None, None, None, StopIteration]), \
                 patch.object(daemon, "read", side_effect=snapshots), \
                 patch.object(pacing, "queue_wake") as queue, \
                 redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()), \
                 self.assertRaises(StopIteration):
                pacing.watch(daemon, "/fictional/codex", flag)
            queue.assert_called_once_with("/fictional/codex", daemon, INVOCATION)
            published = json.loads((Path(directory) / "reading.json").read_text())
            self.assertIsNone(published["deadline"])

    def test_idle_release_keeps_watching_for_next_pause(self):
        daemon = pacing.Daemon(Path("/fictional.sock"), THREAD)
        first_reset = NOW + 60
        first_release = first_reset + pacing.MARGIN
        next_pause = first_release + 2 * pacing.POLL
        next_reset = next_pause + 60
        next_release = next_reset + pacing.MARGIN
        snapshots = iter([
            reading(five=(100, first_reset)),
            reading(now=first_release),
            reading(now=first_release + pacing.POLL),
            reading(five=(100, next_reset), now=next_pause),
            reading(now=next_release),
        ])
        now = NOW
        queued_at = []

        def read():
            nonlocal now
            snapshot = next(snapshots)
            now = snapshot.fetched
            if now == first_release + pacing.POLL:
                flag.set_busy()
            return snapshot

        with tempfile.TemporaryDirectory(dir=Path.home() / "tmp") as directory:
            flag = pacing.IdleFlag("codex", THREAD, {"XDG_STATE_HOME": directory})
            flag.set_idle()
            environment = {"RUNTIME_DIRECTORY": directory, "INVOCATION_ID": INVOCATION}
            with patch.dict(os.environ, environment), \
                 patch.object(pacing.time, "time", side_effect=lambda: now), \
                 patch.object(pacing.time, "sleep"), \
                 patch.object(daemon, "read", side_effect=read), \
                 patch.object(pacing, "queue_wake", side_effect=lambda *_: queued_at.append(now)), \
                 self.assertRaises(StopIteration):
                pacing.watch(daemon, "/fictional/codex", flag)
        self.assertEqual(queued_at, [next_release])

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

    def test_arm_passes_the_callers_state_home_to_systemd(self):
        env = {"CODEX_HOME": "/fictional/home", "XDG_STATE_HOME": "/fictional/pacing state",
               "XDG_RUNTIME_DIR": "/fictional/runtime", "CODEX_THREAD_ID": THREAD}
        with patch.dict(os.environ, env), \
             patch.object(pacing.Daemon, "read"), \
             patch.object(pacing, "installed_codex", return_value="/fictional/codex"), \
             patch.object(pacing, "service_info", side_effect=[None, INVOCATION]), \
             patch.object(pacing, "read_watcher", return_value=(None, None)), \
             patch.object(pacing, "run") as run, redirect_stdout(io.StringIO()):
            self.assertEqual(pacing.main(["arm"]), 0)
        self.assertIn("--setenv=XDG_STATE_HOME=" + env["XDG_STATE_HOME"], run.call_args.args)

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


class IdleFlagTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory(dir=Path.home() / "tmp"))
        self.home = Path(directory) / "codex"
        self.env = {"CODEX_HOME": str(self.home), "XDG_STATE_HOME": directory, "CODEX_THREAD_ID": THREAD}
        self.enterContext(patch.dict(os.environ, self.env))

    def flag(self, thread=THREAD, home=None):
        return pacing.IdleFlag("codex", pacing.thread_scope(home or self.home, thread), self.env)

    def test_commands_toggle_only_this_thread_without_systemd(self):
        other_thread = self.flag(OTHER)
        other_home = self.flag(home=self.home.with_name("other-codex"))
        other_thread.set_idle()
        other_home.set_idle()
        with patch.object(pacing, "run") as run, redirect_stdout(io.StringIO()):
            self.assertEqual(pacing.main(["idle"]), 0)
            self.assertTrue(self.flag().idle())
            self.assertEqual(pacing.main(["busy"]), 0)
        run.assert_not_called()
        self.assertFalse(self.flag().idle())
        self.assertTrue(other_thread.idle())
        self.assertTrue(other_home.idle())

    def test_prompt_hook_clears_payload_thread_instead_of_environment_thread(self):
        self.flag().set_idle()
        self.flag(OTHER).set_idle()
        payload = json.dumps({"hook_event_name": "UserPromptSubmit", "session_id": OTHER})
        stdout = io.StringIO()
        with patch.object(pacing.sys, "stdin", io.StringIO(payload)), redirect_stdout(stdout):
            self.assertEqual(pacing.main(["busy", "--hook"]), 0)
        self.assertTrue(self.flag().idle())
        self.assertFalse(self.flag(OTHER).idle())
        self.assertEqual(stdout.getvalue(), "")

    def test_invalid_payload_does_not_clear_flag_or_block_prompt(self):
        self.flag().set_idle()
        for payload in ("{", "[]", "{}", '{"session_id": 42}', '{"session_id": "../other"}'):
            with self.subTest(payload=payload), \
                 patch.object(pacing.sys, "stdin", io.StringIO(payload)), redirect_stderr(io.StringIO()):
                self.assertEqual(pacing.main(["busy", "--hook"]), 1)
        self.assertTrue(self.flag().idle())

    def test_hook_filesystem_error_does_not_block_prompt(self):
        payload = json.dumps({"session_id": THREAD})
        stderr = io.StringIO()
        with patch.object(pacing.sys, "stdin", io.StringIO(payload)), \
             patch.object(pacing.IdleFlag, "set_busy", side_effect=PermissionError("denied")), \
             redirect_stderr(stderr):
            self.assertEqual(pacing.main(["busy", "--hook"]), 1)
        self.assertIn("denied", stderr.getvalue())

    def test_status_reports_idle_flag(self):
        self.flag().set_idle()
        stdout = io.StringIO()
        with patch.object(pacing, "service_info", return_value=INVOCATION), \
             patch.object(pacing, "read_watcher", return_value=(None, None)), redirect_stdout(stdout):
            self.assertEqual(pacing.main(["status"]), 0)
        self.assertIn("session: idle", stdout.getvalue())


if __name__ == "__main__":
    unittest.main()
