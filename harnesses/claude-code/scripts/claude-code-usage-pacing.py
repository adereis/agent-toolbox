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
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import time

ADVISE_AT = 50          # percent of the 5-hour window
PAUSE_AT = 95           # percent: the 5-hour line, and the weekly line far from its reset
WEEKLY_LATE = 16 * 3600 # under this long before the weekly reset ...
WEEKLY_LATE_AT = 98     # ... the weekly line moves up to this
WEEKLY_FREE = 2 * 3600  # under this long before the weekly reset, no weekly line
LIMIT = 100             # a window this full blocks the session until its reset
HOUR = 3600
MAX_PARALLEL = 3        # sub-agents in parallel once past ADVISE_AT
FRESH = 10 * 60         # seconds a snapshot is good enough to decide on
STALE_AFTER = 20 * 60   # seconds before the alarm reports lost data
SAME_WINDOW = 5 * 60    # resets_at jitter between fetches of one window

# (snapshot key, label) for the two windows this utility paces against.
WINDOWS = (("five_hour", "5-hour"), ("seven_day", "weekly"))

REFRESHER = "statusline-usage.sh"


class Unavailable(Exception):
    """Pacing cannot run in this session; the message says why and what works."""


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


class Snapshot:
    def __init__(self, fetched, windows):
        self.fetched = fetched          # epoch seconds
        self.windows = windows          # key -> (percent or None, reset epoch or None)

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

    def age(self, now):
        return now - self.fetched

    def hot(self, now):
        """Windows holding work paused now, each mapped to when it releases."""
        hot = {}
        for key, (percent, reset) in self.windows.items():
            until = release(key, percent, reset)
            if until is not None and until > now:
                hot[key] = until
        return hot


def pause_line(key, reset, now):
    """The percent at which this window pauses work now; None when only the limit does."""
    if key == "seven_day" and reset:
        left = reset - now
        if left <= WEEKLY_FREE:
            return None
        if left <= WEEKLY_LATE:
            return WEEKLY_LATE_AT
    return PAUSE_AT


def release(key, percent, reset):
    """When a window at this usage stops holding work paused; None if it never does.

    Usage only grows within a window, so this is fixed by one reading: the
    weekly line rises as the reset nears, and a window releases at the
    moment its line passes above the usage. A full window blocks the
    session itself, so nothing releases it before the reset.
    """
    if percent is None or not reset:
        return None
    if percent >= LIMIT:
        return reset
    if key == "seven_day":
        if percent >= WEEKLY_LATE_AT:
            return reset - WEEKLY_FREE
        if percent >= PAUSE_AT:
            return reset - WEEKLY_LATE
        return None
    return reset if percent >= PAUSE_AT else None


def released_how(key, percent, reset):
    """How a window let go of a pause, for the RESUME event; mirrors release()."""
    if key == "seven_day" and percent < LIMIT:
        if percent >= WEEKLY_LATE_AT:
            return (f"the weekly window came within {WEEKLY_FREE // HOUR}h of its "
                    "reset, where it no longer pauses")
        return (f"the weekly window came within {WEEKLY_LATE // HOUR}h of its reset, "
                f"where its pause line is {WEEKLY_LATE_AT}%")
    return f"the {label(key)} window reset"


def line_text(key, reset, now):
    line = pause_line(key, reset, now)
    return f"its limit ({LIMIT}%)" if line is None else f"its {line}% pause line"


def parse_time(text):
    if not text:
        return None
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


# ── Wording ──────────────────────────────────────────────────────────

def label(key):
    return dict(WINDOWS)[key]


def clock(epoch, now):
    """Local wall-clock time, with the weekday when it is not today."""
    moment = datetime.fromtimestamp(epoch).astimezone()
    if moment.date() == datetime.fromtimestamp(now).astimezone().date():
        return moment.strftime("%H:%M")
    return moment.strftime("%a %H:%M")


def span(seconds):
    minutes = max(0, int(seconds + 59) // 60)
    days, minutes = divmod(minutes, 24 * 60)
    hours, minutes = divmod(minutes, 60)
    if days:
        return f"{days}d {hours:02d}h"
    if hours:
        return f"{hours}h {minutes:02d}m"
    return f"{minutes}m"


def iso(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def percent_text(percent):
    return "unknown" if percent is None else f"{percent:.0f}%"


def window_line(snap, key, now):
    percent, reset = snap.windows[key]
    when = f", resets {clock(reset, now)} (in {span(reset - now)})" if reset and reset > now else ""
    return f"{label(key)}: {percent_text(percent)} used{when}"


def command(*args):
    """A command line re-running this utility, absolute because a background
    task may start in another directory; symlinks are kept, so an installed
    copy prints its installed path."""
    return " ".join(shlex.quote(part) for part in (os.path.abspath(sys.argv[0]),) + args)


# ── Decisions ────────────────────────────────────────────────────────

def verdict(snap, now):
    """('pause'|'pace'|'ok', key of the window that decided it or None)."""
    hot = snap.hot(now)
    if hot:
        return "pause", max(hot, key=hot.get)
    percent, reset = snap.windows["five_hour"]
    if percent is not None and percent >= ADVISE_AT and reset and reset > now:
        return "pace", "five_hour"
    return "ok", None


def alarm_event(snap, now, advised):
    """The event an alarm reports now, or None to keep waiting.

    `advised` is the reset time of a 5-hour window whose PACE was already
    reported; the alarm stays quiet about that window and speaks again for
    the next one. A reading of any age may fire an event: usage only grows
    within a window, so a line crossed in an old reading is still crossed.
    """
    if snap is None:
        return None
    state, key = verdict(snap, now)
    if state == "pause":
        return "PAUSE", key
    if state == "pace":
        reset = snap.windows["five_hour"][1]
        if advised is None or reset > advised + SAME_WINDOW:
            return "PACE", key
    return None


def pace_message(snap, now):
    percent, reset = snap.windows["five_hour"]
    return "\n".join([
        f"PACE: the 5-hour window is at {percent_text(percent)} and resets at "
        f"{clock(reset, now)}, in {span(reset - now)}.",
        f"Spread the remaining work over those {span(reset - now)}: run at most "
        f"{MAX_PARALLEL} sub-agents in parallel until the reset, queue the rest "
        "and start each one as another finishes. Running agents keep running. "
        "This changes the pace, never the scope.",
        "Re-arm the alarm:",
        f"  {command('alarm', '--advised', iso(reset))}",
    ])


def pause_message(snap, now, key, margin):
    hot = snap.hot(now)
    reset = max(hot.values())
    percent, window_reset = snap.windows[key]
    lines = [f"PAUSE: the {label(key)} window is at {percent_text(percent)}, at or past "
             f"{line_text(key, window_reset, now)}."]
    lines += [f"  {window_line(snap, k, now)}" for k, _ in WINDOWS]
    lines += [
        f"Pause autonomous work until {clock(reset + margin, now)} "
        f"(in {span(reset + margin - now)}), unless the user said in this session "
        "to keep going past the pause line: start nothing new, stop running sub-agents with "
        "TaskStop and note each one to resume, and leave quota-free background "
        "jobs running. Make sure the wake watcher is still running; if not, arm it:",
        f"  {command('wake')}",
        "Do not re-arm the alarm until the wake reports RESUME.",
    ]
    return "\n".join(lines)


def stale_message(snap, now, error):
    lines = [f"STALE: the usage snapshot is {span(snap.age(now))} old, so the "
             f"{ADVISE_AT}% advisory and the pause lines cannot be checked."]
    if error:
        lines.append(f"Last refresh error: {error}")
    lines += ["Tell the user pacing is blind until the snapshot refreshes, then "
              "re-arm the alarm; it stays quiet until the data has been fresh again:",
              f"  {command('alarm')}"]
    return "\n".join(lines)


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
    advised = parse_time(args.advised) if args.advised else None
    if args.advised and advised is None:
        raise Unavailable(f"--advised {args.advised!r} is not an ISO 8601 time")
    was_fresh = False
    while True:
        usage.refresh()
        now = time.time()
        snap = usage.load()
        event = alarm_event(snap, now, advised)
        if event:
            name, key = event
            print(pace_message(snap, now) if name == "PACE"
                  else pause_message(snap, now, key, args.margin))
            return
        if snap is not None and snap.age(now) <= FRESH:
            was_fresh = True
        elif was_fresh and snap is not None and snap.age(now) > STALE_AFTER:
            print(stale_message(snap, now, usage.last_error()))
            return
        time.sleep(args.poll)


def cmd_wake(usage, args):
    """Wait for a window at the pause line, then for its reset plus the margin.

    Detection accepts a snapshot of any age, because a window past its pause
    line with its release still ahead is true however old the reading is, and the wake must
    never exit early: a session blocked by its limit could not re-arm it.
    """
    while True:
        usage.refresh()
        now = time.time()
        snap = usage.load()
        hot = snap.hot(now) if snap else {}
        if hot:
            break
        time.sleep(args.poll)
    passed = {}
    while hot:
        target = max(hot.values()) + args.margin
        for key in hot:
            passed.setdefault(key, released_how(key, *snap.windows[key]))
        while time.time() < target:
            time.sleep(min(args.poll, max(0.0, target - time.time())))
        # A window can cross the line while another was resetting; only a
        # reading taken after this reset can say so.
        usage.refresh(force=True)
        now = time.time()
        snap = usage.load()
        confirmed = snap is not None and snap.fetched >= target - args.margin
        hot = snap.hot(now) if confirmed else {}
    how = "; ".join(passed.values())
    lines = [f"RESUME: {how}, at least {span(args.margin)} ago."]
    if confirmed:
        lines += [f"  {window_line(snap, key, now)}" for key, _ in WINDOWS]
    else:
        error = usage.last_error()
        lines.append("  The reset passed by the clock; a fresh snapshot could not "
                     "confirm usage" + (f" ({error})" if error else "") + ".")
    lines += [
        "Resume the paused work: restart each sub-agent stopped at the pause with "
        "SendMessage, then continue the plan. Re-arm both watchers, one "
        "background task each:",
        f"  {command('wake')}",
        f"  {command('alarm')}",
    ]
    print("\n".join(lines))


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
