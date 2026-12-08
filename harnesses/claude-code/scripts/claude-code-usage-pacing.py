#!/usr/bin/env python3
"""Pace a Claude Code session against its plan's 5-hour and weekly limits.

The usage-pacing skill runs this utility. It reads the claude.ai usage
snapshot that statusline-usage.sh keeps, refreshing it through that script,
and reports against three fixed rules:

  * 50% of the 5-hour window: pace, with at most three sub-agents in parallel
    until the reset. The weekly window has no 50% advisory.
  * A window's pause line: pause autonomous work. The 5-hour line is 95%.
    The weekly line is 95%, 98% once less than 16 hours remain before its
    reset, and gone once less than 2 hours remain.
  * Two minutes after the window that caused the pause releases it: resume.
    A window releases at its reset, or earlier when its weekly line moves
    above the usage, or at the reset again when a limit was hit outright.

Subcommands:

  status   Print both windows, the verdict, and the watchers to arm.
  alarm    Run until the 5-hour window reaches 50% (PACE), a window reaches
           its pause line (PAUSE), or data that was fresh goes stale (STALE),
           print the event, and exit.
  wake     Run until a window has reached its pause line or its limit and
           then released, plus the margin, print RESUME, and exit. Arm it
           before any limit is hit: a session blocked by a limit cannot arm
           anything.

Run as a background task, a watcher's exit is what wakes the session, so
each one exits only with something to say and prints the exact command that
re-arms it. Nothing is stored between runs: what an earlier event already
reported travels in the re-arm command's arguments, so concurrent sessions
cannot share state. The snapshot itself is account-wide, as the limits are.

Exit status: 0 for a report or an event, 2 when pacing cannot run here.
"""

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "tools"))
from _usage_pacing import (  # noqa: E402
    ADVISE_AT, FRESH, HOUR, LIMIT, MAX_PARALLEL, PAUSE_AT, SAME_WINDOW,
    STALE_AFTER, WEEKLY_FREE, WEEKLY_LATE, WEEKLY_LATE_AT, WINDOWS,
    Snapshot as BaseSnapshot, Unavailable, alarm_event, clock, command, iso,
    label, line_text, parse_time, pause_line, percent_text, release,
    released_how, run_alarm, run_wake, span, verdict, window_line,
)

REFRESHER = "statusline-usage.sh"

PAUSE_ACTION = (
    "start nothing new, stop running sub-agents with TaskStop and note each "
    "one to resume, and leave quota-free background jobs running."
)
RESUME_ACTION = (
    "If work was paused, resume it at full effort: restart each sub-agent "
    "stopped at the pause with SendMessage, then continue the plan. If "
    "nothing is pending, stay idle. Either way, re-arm both watchers, one "
    "background task each:"
)


# ── Backend ──────────────────────────────────────────────────────────

def backend_problem(env):
    """Name what this session bills to when it is not the stored login.

    The snapshot is fetched with the login in the credentials file, so it
    describes this session only while the session rides that login. This
    mirrors the credential precedence statusline.sh documents (its *Profile*
    block); keep the two in step. A key from apiKeyHelper against Anthropic's
    own endpoint leaves no trace here, the same blind spot the status line has.
    """
    for switch, name in (("CLAUDE_CODE_USE_VERTEX", "Vertex"),
                         ("CLAUDE_CODE_USE_BEDROCK", "Bedrock"),
                         ("CLAUDE_CODE_USE_FOUNDRY", "Foundry")):
        if env.get(switch, "") not in ("", "0"):
            return f"{name} ({switch} is set)"
    for key in ("ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_API_KEY"):
        if env.get(key):
            return f"an API key ({key} is set)"
    if env.get("CLAUDE_CODE_OAUTH_TOKEN"):
        return ("a setup token (CLAUDE_CODE_OAUTH_TOKEN is set), while the usage "
                "snapshot is fetched with the stored login, which may be another account")
    if env.get("ANTHROPIC_PROFILE"):
        return f"the {env['ANTHROPIC_PROFILE']} profile (ANTHROPIC_PROFILE is set)"
    base = env.get("ANTHROPIC_BASE_URL", "")
    if base:
        host = base.split("://", 1)[-1].split("/", 1)[0].split(":", 1)[0].lower().rstrip(".")
        if host != "api.anthropic.com":
            return f"a gateway (ANTHROPIC_BASE_URL is {host})"
    return None


# ── Snapshot ─────────────────────────────────────────────────────────

def find_refresher(env):
    """The one statusline-usage.sh: an override, the checkout's, or the installed copy."""
    candidates = []
    if env.get("CLAUDE_USAGE_REFRESH"):
        candidates.append(Path(env["CLAUDE_USAGE_REFRESH"]))
    # Installed as a symlink, this file resolves into the checkout, where the
    # refresher sits under settings/ beside scripts/.
    candidates.append(Path(__file__).resolve().parents[1] / "settings" / REFRESHER)
    config = Path(env.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    candidates.append(config / REFRESHER)
    for path in candidates:
        if path.is_file() and os.access(path, os.X_OK):
            return path
    raise Unavailable(
        f"{REFRESHER} was not found, and it is what fetches the usage snapshot. "
        "Install it from an Agent Toolbox checkout with "
        "`python3 tools/install.py --harness claude-code --scope user "
        "--component settings --apply`, or set CLAUDE_USAGE_REFRESH to its path.")


class Snapshot(BaseSnapshot):
    @classmethod
    def from_json(cls, data):
        fetched = (data.get("fetchedAtMs") or 0) / 1000
        usage = data.get("utilization") or {}
        windows = {}
        for key, _ in WINDOWS:
            entry = usage.get(key) or {}
            percent = entry.get("utilization")
            windows[key] = (float(percent) if percent is not None else None,
                            parse_time(entry.get("resets_at")))
        return cls(fetched, windows)


class Usage:
    """The snapshot behind the status line, refreshed through its own script."""

    def __init__(self, env):
        problem = backend_problem(env)
        if problem:
            raise Unavailable(
                f"This session bills to {problem}, not to a Claude subscription, so "
                "it has no 5-hour or weekly plan limit to pace against.")
        self.refresher = find_refresher(env)
        out = subprocess.run([str(self.refresher), "--path"], capture_output=True,
                             text=True, timeout=30, check=False)
        if out.returncode != 0 or not out.stdout.strip():
            raise Unavailable(f"`{self.refresher} --path` failed: {out.stderr.strip()}")
        self.cache = Path(out.stdout.strip())

    def refresh(self, force=False):
        """Refresh the snapshot; the script's own TTL and lock keep this cheap."""
        argv = [str(self.refresher)] + (["--force"] if force else [])
        try:
            subprocess.run(argv, capture_output=True, timeout=60, check=False)
        except subprocess.TimeoutExpired:
            pass  # last_error() and the snapshot's age report it

    def last_error(self):
        """Why the latest refresh failed, as statusline-usage.sh recorded it."""
        try:
            return Path(f"{self.cache}.error").read_text().strip() or None
        except OSError:
            return None

    def load(self):
        try:
            data = json.loads(self.cache.read_text())
        except (OSError, ValueError):
            return None
        return Snapshot.from_json(data)


# ── Subcommands ──────────────────────────────────────────────────────

def cmd_status(usage, args):
    usage.refresh()
    now = time.time()
    snap = usage.load()
    if snap is None:
        error = usage.last_error()
        raise Unavailable("No usage snapshot could be fetched"
                          + (f": {error}" if error else "") +
                          f". Run `{usage.refresher} --status` for details.")
    for key, _ in WINDOWS:
        line = pause_line(key, snap.windows[key][1], now)
        print(f"{window_line(snap, key, now)}; "
              + ("no pause line, only the limit" if line is None else f"pauses at {line}%"))
    print(f"snapshot: fetched {span(snap.age(now))} ago")
    if snap.age(now) > FRESH:
        error = usage.last_error()
        print(f"warning: the snapshot is older than {span(FRESH)}; the verdict may be "
              "out of date" + (f" (last refresh error: {error})" if error else ""))
    state, key = verdict(snap, now)
    if state == "pause":
        reset = max(snap.hot(now).values())
        print(f"verdict: PAUSE, the {label(key)} window is at or past "
              f"{line_text(key, snap.windows[key][1], now)}; "
              f"work resumes {clock(reset + args.margin, now)}")
        print("arm (Bash, run_in_background), the wake only; the alarm would fire at once:")
        print(f"  {command('wake')}")
        return
    if state == "pace":
        reset = snap.windows["five_hour"][1]
        print(f"verdict: PACE, at most {MAX_PARALLEL} sub-agents in parallel until "
              f"{clock(reset, now)} (in {span(reset - now)})")
        alarm = command("alarm", "--advised", iso(reset))
    else:
        print(f"verdict: OK, below {ADVISE_AT}% of the 5-hour window and below "
              "both pause lines")
        alarm = command("alarm")
    print("arm (Bash, run_in_background), one task each:")
    print(f"  {command('wake')}")
    print(f"  {alarm}")


def cmd_alarm(usage, args):
    run_alarm(usage, args, PAUSE_ACTION)


def cmd_wake(usage, args):
    run_wake(usage, args, RESUME_ACTION)


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Pace a Claude Code session against its plan's 5-hour and weekly "
                    "limits: advise at 50%% of the 5-hour window, pause at 95%% of "
                    "either (the weekly line is 98%% under 16h before its reset and "
                    "gone under 2h), resume after the reset. Run the watchers as background "
                    "tasks; each exits with one event and the command that re-arms it.")
    parser.add_argument("--margin", type=float, default=120,
                        help="seconds after a reset before resuming (default 120)")
    parser.add_argument("--poll", type=float, default=60,
                        help="seconds between checks (default 60; the snapshot itself "
                             "refreshes at most every 5 minutes)")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("status", help="print both windows, the verdict and the watchers to arm")
    alarm = sub.add_parser("alarm", help="exit with PACE at 50%% of the 5-hour window, "
                                         "PAUSE at a pause line, or STALE")
    alarm.add_argument("--advised", metavar="RESETS_AT",
                       help="the 5-hour window, by its reset time, whose PACE was "
                            "already reported")
    sub.add_parser("wake", help="exit with RESUME once a window that reached its pause "
                                "line or limit has released, plus the margin")
    args = parser.parse_args(argv)
    try:
        usage = Usage(os.environ)
        {"status": cmd_status, "alarm": cmd_alarm, "wake": cmd_wake}[args.command](usage, args)
    except Unavailable as error:
        print(f"usage-pacing: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
