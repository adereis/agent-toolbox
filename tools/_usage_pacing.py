"""Shared arithmetic, formatting, and watcher loops for usage-pacing utilities.

Claude Code, Antigravity (agy), and Codex pace long autonomous runs against a
5-hour window and a weekly window using the same three rules:

  * 50% of the 5-hour window: pace, with at most three sub-agents in parallel
    until the reset. The weekly window has no 50% advisory.
  * A window's pause line: pause autonomous work. The 5-hour line is 95%.
    The weekly line is 95%, 98% once less than 16 hours remain before its
    reset, and gone once less than 2 hours remain.
  * Two minutes after the window that caused the pause releases it: resume.
    A window releases at its reset, or earlier when its weekly line moves
    above the usage, or at the reset again when a limit was hit outright.

Harness-specific adapters supply how snapshots are fetched, how watchers are
armed, and any extra CLI arguments (such as a quota group) carried into
re-arm commands.

A watcher's exit wakes its session, which costs a turn even when there is
nothing to do. So a session may mark itself idle (IdleFlag): finished, with
nothing pending. While it is idle the alarm keeps its PACE, PAUSE and STALE
to itself and the wake its RESUME, and both go on watching; once the session
is busy again, an event still true is reported. No flag means busy, so a
session that never marks itself idle, or dies mid-task, is woken as before.
"""

from datetime import datetime, timezone
import os
from pathlib import Path
import re
import shlex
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

IDLE_KEEP = 7 * 24 * 3600  # an idle flag left this long by an ended session is removed
SESSION_ID = re.compile(r"^[A-Za-z0-9_-]{1,128}$")

# (window key, human label) for the two windows paced against.
WINDOWS = (("five_hour", "5-hour"), ("seven_day", "weekly"))


class Unavailable(Exception):
    """Pacing cannot run in this session; the message says why and what works."""


class IdleFlag:
    """Whether one session said it is idle: finished, with nothing pending.

    One file per harness and session under
    $XDG_STATE_HOME/agent-toolbox/usage-pacing/<harness>/, present only while
    the session is idle, so the default is busy and sessions never share a
    flag. A session with no id it can name has no flag, and its watchers
    behave as if it were always busy.
    """

    def __init__(self, harness, session, env=None):
        env = os.environ if env is None else env
        state = Path(env.get("XDG_STATE_HOME") or Path(env.get("HOME") or Path.home()) / ".local" / "state")
        self.dir = state / "agent-toolbox" / "usage-pacing" / harness
        self.session = session if session and SESSION_ID.match(session) else None
        self.path = self.dir / f"{self.session}.idle" if self.session else None

    def idle(self):
        return self.path is not None and self.path.exists()

    def set_idle(self, now=None):
        now = time.time() if now is None else now
        self.dir.mkdir(parents=True, exist_ok=True)
        self.path.write_text(f"{iso(now)}\n")
        # flags of sessions that ended idle long ago
        for old in self.dir.glob("*.idle"):
            try:
                if old != self.path and now - old.stat().st_mtime > IDLE_KEEP:
                    old.unlink()
            except OSError:
                pass   # another session's cleanup got there first

    def set_busy(self):
        if self.path is not None:
            self.path.unlink(missing_ok=True)


def never_idle():
    return False


class Snapshot:
    def __init__(self, fetched, windows):
        self.fetched = fetched          # epoch seconds
        self.windows = windows          # key -> (percent or None, reset epoch or None)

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
        epoch = datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None
    return epoch if epoch > 0 else None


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
    """A command line re-running the current utility, absolute because a
    background task may start in another directory; symlinks are kept, so an
    installed copy prints its installed path."""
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


def pace_message(snap, now, cmd_fn=command):
    percent, reset = snap.windows["five_hour"]
    return "\n".join([
        f"PACE: the 5-hour window is at {percent_text(percent)} and resets at "
        f"{clock(reset, now)}, in {span(reset - now)}.",
        f"Limit parallel fan-out to at most {MAX_PARALLEL} sub-agents until "
        "the reset, queue the rest and start each one as another finishes. "
        "Running agents keep running. Never reduce effort, quality, or scope.",
        "Re-arm the alarm:",
        f"  {cmd_fn('alarm', '--advised', iso(reset))}",
    ])


def pause_message(snap, now, key, margin, pause_action, cmd_fn=command):
    hot = snap.hot(now)
    reset = max(hot.values())
    percent, window_reset = snap.windows[key]
    lines = [f"PAUSE: the {label(key)} window is at {percent_text(percent)}, at or past "
             f"{line_text(key, window_reset, now)}."]
    lines += [f"  {window_line(snap, k, now)}" for k, _ in WINDOWS]
    lines += [
        f"Pause autonomous work until {clock(reset + margin, now)} "
        f"(in {span(reset + margin - now)}), unless the user said in this session "
        f"to keep going past the pause line: {pause_action} Make sure the wake "
        "watcher is still running; if not, arm it:",
        f"  {cmd_fn('wake')}",
        "Do not re-arm the alarm until the wake reports RESUME.",
    ]
    return "\n".join(lines)


def stale_message(snap, now, error, cmd_fn=command):
    lines = [f"STALE: the usage snapshot is {span(snap.age(now))} old, so the "
             f"{ADVISE_AT}% advisory and the pause lines cannot be checked."]
    if error:
        lines.append(f"Last refresh error: {error}")
    lines += ["Tell the user pacing is blind until the snapshot refreshes, then "
              "re-arm the alarm; it stays quiet until the data has been fresh again:",
              f"  {cmd_fn('alarm')}"]
    return "\n".join(lines)


# ── Shared watcher loops ─────────────────────────────────────────────

def run_alarm(usage, args, pause_action, cmd_fn=command, idle=never_idle):
    """Exit with the first event, unless the session is idle: then keep it to
    itself and watch on, so a line crossed while idle is reported once busy."""
    advised = parse_time(args.advised) if args.advised else None
    if args.advised and advised is None:
        raise Unavailable(f"--advised {args.advised!r} is not an ISO 8601 time")
    was_fresh = False
    while True:
        usage.refresh()
        now = time.time()
        snap = usage.load()
        event = alarm_event(snap, now, advised)
        if event and not idle():
            name, key = event
            print(pace_message(snap, now, cmd_fn=cmd_fn) if name == "PACE"
                  else pause_message(snap, now, key, args.margin, pause_action, cmd_fn=cmd_fn))
            return
        if snap is not None and snap.age(now) <= FRESH:
            was_fresh = True
        elif was_fresh and snap is not None and snap.age(now) > STALE_AFTER and not idle():
            print(stale_message(snap, now, usage.last_error(), cmd_fn=cmd_fn))
            return
        time.sleep(args.poll)


def run_wake(usage, args, resume_action, cmd_fn=command, idle=never_idle):
    """Wait for a window at the pause line, then for its reset plus the margin.

    Detection accepts a snapshot of any age, because a window past its pause
    line with its release still ahead is true however old the reading is, and
    the wake must never exit early: a session blocked by its limit could not
    re-arm it. A release that finds the session idle has nothing to resume:
    the wake keeps it to itself and waits for the next pause, staying armed.
    """
    while True:
        lines = _wake_once(usage, args, resume_action, cmd_fn)
        if not idle():
            print("\n".join(lines))
            return


def _wake_once(usage, args, resume_action, cmd_fn):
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
        f"{resume_action}",
        f"  {cmd_fn('wake')}",
        f"  {cmd_fn('alarm')}",
    ]
    return lines
