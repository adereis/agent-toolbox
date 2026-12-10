#!/usr/bin/env python3
"""Pace an Antigravity CLI (agy) session against its 5-hour and weekly limits.

The usage-pacing skill runs this utility. It queries `agy usage --json` for a
selected model quota group (for example, "Gemini Models" or "Claude and GPT
models") and reports against three fixed rules:

  * 50% of the 5-hour window: pace, with at most three subagents in parallel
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
  idle     Mark this session idle: finished, with nothing pending. Its
           watchers then keep their events to themselves and watch on.
  busy     Mark it busy again (the default). `busy --hook` is the
           PreInvocation hook: it reads the conversation id and invocation
           index from stdin JSON and clears the flag at the start of a turn
           (invocationNum == 0), emitting `{}` on stdout.

Run as a background task (`run_command` with WaitMsBeforeAsync=500,
IsDaemon=false, BypassSandbox=true), a watcher's exit is what wakes the
session, so each one exits only with something to say and prints the exact
command that re-arms it. What an earlier event already reported travels in
the re-arm command's arguments. The one thing stored is the idle flag, one
file per session (ANTIGRAVITY_CONVERSATION_ID, which background tasks
inherit), so concurrent sessions never share it.

Exit status: 0 for a report or an event, 2 when pacing cannot run here. idle
and busy never exit 2: they exit 1 when the flag cannot be kept.
"""

import argparse
import errno
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "tools"))
from _usage_pacing import (  # noqa: E402
    ADVISE_AT, FRESH, HOUR, IDLE_KEEP, LIMIT, MAX_PARALLEL, PAUSE_AT, SAME_WINDOW,
    STALE_AFTER, WEEKLY_FREE, WEEKLY_LATE, WEEKLY_LATE_AT, WINDOWS,
    IdleFlag, Snapshot, Unavailable, alarm_event, clock, iso, label, line_text,
    parse_time, pause_line, percent_text, release, released_how, run_alarm,
    run_wake, span, verdict, window_line,
)

HARNESS = "agy"
SESSION_VAR = "ANTIGRAVITY_CONVERSATION_ID"

WINDOW_MAP = {
    "5h": "five_hour",
    "five_hour": "five_hour",
    "weekly": "seven_day",
    "seven_day": "seven_day",
}

PAUSE_ACTION = (
    "start nothing new (no invoke_subagent, run_workflow, or convene seats in "
    "this quota group), leave quota-free background jobs running, and handle "
    "running subagents carefully (do not kill share/branch subagents before "
    "integrating their edits; idle subagents can stay waiting; inherit/read-only "
    "subagents may be killed with manage_subagents and re-launched after RESUME)."
)
RESUME_ACTION = (
    "If work was paused, resume it at full effort: message any waiting "
    "subagents with send_message, re-launch any killed subagents from their "
    "preserved logs/artifacts, then continue the plan. If nothing is pending, "
    "stay idle. Either way, re-arm both watchers (run_command, "
    "WaitMsBeforeAsync=500, IsDaemon=false, BypassSandbox=true), one task each:"
)


# ── Group selection and parsing ──────────────────────────────────────

def _bucket_prefixes(group):
    prefixes = set()
    for bucket in group.get("buckets") or ():
        bid = (bucket.get("id") or "").lower()
        for suffix in ("-5h", "-weekly", "_5h", "_weekly"):
            if bid.endswith(suffix):
                prefixes.add(bid[:-len(suffix)])
    return prefixes


def _describe_groups(groups):
    parts = []
    for group in groups:
        name = group.get("name") or "(unnamed)"
        prefixes = sorted(_bucket_prefixes(group))
        hint = f" [{', '.join(prefixes)}]" if prefixes else ""
        desc = (group.get("description") or "").strip()
        parts.append(f"  - {name}{hint}" + (f": {desc}" if desc else ""))
    return "\n".join(parts)


def select_group(groups, selector):
    """Choose the quota group to pace against, or raise Unavailable."""
    if not groups:
        raise Unavailable("`agy usage --json` returned no quota groups.")
    if not selector:
        if len(groups) == 1:
            return groups[0]
        raise Unavailable(
            "Multiple quota groups are available; pass --group naming the group "
            "or active model:\n" + _describe_groups(groups))
    needle = selector.strip().lower()
    exact = [
        g for g in groups
        if (g.get("name") or "").strip().lower() == needle
        or needle in _bucket_prefixes(g)
    ]
    if len(exact) == 1:
        return exact[0]
    matches = [
        g for g in groups
        if needle in (g.get("name") or "").lower()
        or needle in (g.get("description") or "").lower()
        or any(needle in p for p in _bucket_prefixes(g))
    ]
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        raise Unavailable(
            f"--group {selector!r} matched multiple quota groups; be more specific:\n"
            + _describe_groups(matches))
    raise Unavailable(
        f"--group {selector!r} matched no quota group. Available groups:\n"
        + _describe_groups(groups))


def _bucket_window_key(bucket):
    raw = (bucket.get("window") or "").strip().lower()
    if raw in WINDOW_MAP:
        return WINDOW_MAP[raw]
    bid = (bucket.get("id") or "").strip().lower()
    if bid.endswith(("-5h", "_5h")):
        return "five_hour"
    if bid.endswith(("-weekly", "_weekly")):
        return "seven_day"
    return None


def snapshot_from_group(group, fetched):
    """Build a Snapshot from one `agy usage --json` group object."""
    windows = {key: (None, None) for key, _ in WINDOWS}
    for bucket in group.get("buckets") or ():
        key = _bucket_window_key(bucket)
        if key is None:
            continue
        rem = bucket.get("remaining_fraction")
        if isinstance(rem, (int, float)):
            used = max(0.0, min(100.0, (1.0 - float(rem)) * 100.0))
        else:
            used = None
        windows[key] = (used, parse_time(bucket.get("reset_time")))
    return Snapshot(fetched, windows)


def parse_usage_payload(data):
    """Extract the list of quota groups from `agy usage --json` output."""
    if not isinstance(data, dict):
        raise ValueError("unexpected JSON root")
    status = data.get("status")
    if status and status != "SUCCESS":
        raise ValueError(f"agy usage returned status {status!r}")
    command_obj = data.get("command") or {}
    payload = command_obj.get("data") if isinstance(command_obj, dict) else None
    groups = payload.get("groups") if isinstance(payload, dict) else None
    if not isinstance(groups, list):
        raise ValueError("missing command.data.groups in `agy usage --json` output")
    return groups


# ── Usage reader ─────────────────────────────────────────────────────

class AgyUsage:
    """Quota reader backed by `agy usage --json`."""

    def __init__(self, env, selector=None):
        self.env = dict(env)
        self.binary = self.env.get("AGY_USAGE_BIN") or "agy"
        self.selector = selector
        self.group_name = None
        self._snap = None
        self._error = None

    def refresh(self, force=False):
        del force  # `agy usage --json` queries live on every call.
        try:
            out = subprocess.run(
                [self.binary, "usage", "--json"],
                capture_output=True, text=True, timeout=60, check=False,
                env=self.env,
            )
        except FileNotFoundError:
            raise Unavailable(
                f"`{self.binary}` was not found on PATH. Install Antigravity CLI "
                "or set AGY_USAGE_BIN to its path.")
        except subprocess.TimeoutExpired:
            self._error = f"`{self.binary} usage --json` timed out"
            return
        if out.returncode != 0:
            detail = (out.stderr or out.stdout or "").strip().splitlines()
            summary = detail[-1] if detail else f"exit status {out.returncode}"
            if "read-only file system" in (out.stderr or ""):
                summary += " (run outside the sandbox with BypassSandbox=true)"
            self._error = summary
            return
        try:
            data = json.loads(out.stdout)
            groups = parse_usage_payload(data)
        except ValueError as err:
            self._error = f"could not parse `{self.binary} usage --json`: {err}"
            return
        if not groups:
            api_keys = [k for k in ("GEMINI_API_KEY", "GOOGLE_API_KEY") if self.env.get(k)]
            if api_keys:
                raise Unavailable(
                    f"`{self.binary} usage --json` returned no quota groups "
                    f"({', '.join(api_keys)} is set); API-key billing has no "
                    "5-hour or weekly plan limit to pace against.")
            raise Unavailable(
                f"`{self.binary} usage --json` returned no quota groups.")
        group = select_group(groups, self.selector)
        self.group_name = group.get("name") or self.selector
        self._snap = snapshot_from_group(group, time.time())
        self._error = None

    def last_error(self):
        return self._error

    def load(self):
        return self._snap

    def cmd(self, *args):
        """Build a re-arm command preserving the resolved --group."""
        parts = [os.path.abspath(sys.argv[0])]
        group = self.group_name or self.selector
        if group:
            parts.extend(["--group", group])
        parts.extend(args)
        return " ".join(shlex.quote(part) for part in parts)


# ── Subcommands ──────────────────────────────────────────────────────

def cmd_status(usage, args):
    usage.refresh()
    now = time.time()
    snap = usage.load()
    if snap is None:
        error = usage.last_error()
        raise Unavailable(
            "No usage snapshot could be fetched"
            + (f": {error}" if error else "")
            + f". Run `{usage.binary} usage --json` for details.")
    if usage.group_name:
        print(f"group: {usage.group_name}")
    for key, _ in WINDOWS:
        line = pause_line(key, snap.windows[key][1], now)
        print(f"{window_line(snap, key, now)}; "
              + ("no pause line, only the limit" if line is None else f"pauses at {line}%"))
    print(f"snapshot: fetched {span(snap.age(now))} ago")
    flag = session_flag(os.environ)
    if flag.session is None:
        print(f"session: no {SESSION_VAR}, so no idle flag; the watchers wake it for every event")
    else:
        print(f"session: {'idle' if flag.idle() else 'busy'}"
              + (", so the watchers keep their events to themselves" if flag.idle() else ""))
    state, key = verdict(snap, now)
    if state == "pause":
        reset = max(snap.hot(now).values())
        print(f"verdict: PAUSE, the {label(key)} window is at or past "
              f"{line_text(key, snap.windows[key][1], now)}; "
              f"work resumes {clock(reset + args.margin, now)}")
        print("arm (run_command, WaitMsBeforeAsync=500, IsDaemon=false, BypassSandbox=true), "
              "the wake only; the alarm would fire at once:")
        print(f"  {usage.cmd('wake')}")
        return
    if state == "pace":
        reset = snap.windows["five_hour"][1]
        print(f"verdict: PACE, at most {MAX_PARALLEL} subagents in parallel until "
              f"{clock(reset, now)} (in {span(reset - now)})")
        alarm = usage.cmd("alarm", "--advised", iso(reset))
    else:
        print(f"verdict: OK, below {ADVISE_AT}% of the 5-hour window and below "
              "both pause lines")
        alarm = usage.cmd("alarm")
    print("arm (run_command, WaitMsBeforeAsync=500, IsDaemon=false, BypassSandbox=true), "
          "one task each:")
    print(f"  {usage.cmd('wake')}")
    print(f"  {alarm}")


def session_flag(env, session=None):
    return IdleFlag(HARNESS, env.get(SESSION_VAR) if session is None else session, env)


def _state_dir_writable(path):
    """Whether `path` or its nearest existing ancestor can be written to.

    Inside Antigravity's terminal sandbox, `~/.local/state` is hidden and its
    parent is read-only, so `unlink(missing_ok=True)` in `busy` would quietly
    succeed while leaving the real host flag behind. Checking the nearest
    existing ancestor catches that and points the caller at BypassSandbox=true.
    """
    cur = path
    while not cur.exists() and cur != cur.parent:
        cur = cur.parent
    return os.access(cur, os.W_OK)


def _read_hook_payload():
    """Parse Antigravity's PreInvocation JSON from stdin -> (conversationId, invocationNum)."""
    try:
        payload = json.load(sys.stdin)
    except ValueError as error:
        raise ValueError(f"the hook's input is not valid JSON: {error}") from error
    if not isinstance(payload, dict):
        raise ValueError("the hook's input is not a JSON object")
    # Protojson may omit integer 0 (the default value) on the first call of a turn.
    invocation = payload.get("invocationNum", 0)
    if type(invocation) is not int or invocation < 0:
        raise ValueError("the hook's input has an invalid invocationNum")
    session = payload.get("conversationId")
    if not isinstance(session, str) or not session:
        raise ValueError("the hook's input did not supply a valid conversationId")
    return session, invocation


def cmd_alarm(usage, args):
    run_alarm(usage, args, PAUSE_ACTION, cmd_fn=usage.cmd, idle=session_flag(os.environ).idle)


def cmd_wake(usage, args):
    run_wake(usage, args, RESUME_ACTION, cmd_fn=usage.cmd, idle=session_flag(os.environ).idle)


def cmd_flag(args):
    """idle or busy. Never exits 2; PreInvocation hook emits `{}` on stdout."""
    hook = getattr(args, "hook", False)
    session = None
    invocation = 0
    if hook:
        try:
            session, invocation = _read_hook_payload()
        except ValueError as error:
            print(f"usage-pacing: {error}", file=sys.stderr)
            return 1
    flag = session_flag(os.environ, session)
    if flag.session is None:
        if hook:
            print("usage-pacing: the hook's input did not supply a valid conversationId",
                  file=sys.stderr)
        else:
            print(f"usage-pacing: no session id ({SESSION_VAR}), so no idle flag to keep; "
                  "the watchers wake this session for every event", file=sys.stderr)
        return 1
    if hook and invocation > 0:
        # Follow-up model call within the same turn (e.g. final reply after `idle`):
        # leave the flag untouched so `idle` is not immediately undone.
        print("{}")
        return 0
    try:
        if args.command == "idle":
            flag.set_idle()
        else:
            flag.set_busy()
            if not flag.dir.exists() and not _state_dir_writable(flag.dir):
                raise OSError(errno.EROFS, "Read-only file system", str(flag.dir))
    except OSError as error:
        hint = " (run outside the sandbox with BypassSandbox=true)" if error.errno == errno.EROFS else ""
        print(f"usage-pacing: could not keep the idle flag at {flag.path}: {error}{hint}",
              file=sys.stderr)
        return 1
    if hook:
        print("{}")
    else:
        print(f"session {args.command}" + (": the watchers keep their events to themselves until "
                                           "it is busy again" if args.command == "idle" else ""))
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Pace an Antigravity CLI (agy) session against a quota group's "
                    "5-hour and weekly limits: advise at 50%% of the 5-hour window, "
                    "pause at 95%% of either (the weekly line is 98%% under 16h "
                    "before its reset and gone under 2h), resume after the reset. "
                    "Run the watchers as background tasks; each exits with one event "
                    "and the command that re-arms it.")
    parser.add_argument("--group", metavar="GROUP_OR_MODEL",
                        help="quota group name, bucket prefix (e.g. gemini, 3p), or "
                             "active model name; required when multiple groups exist")
    parser.add_argument("--margin", type=float, default=120,
                        help="seconds after a reset before resuming (default 120)")
    parser.add_argument("--poll", type=float, default=300,
                        help="seconds between `agy usage --json` checks (default 300)")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("status", help="print both windows, the verdict and the watchers to arm")
    alarm = sub.add_parser("alarm", help="exit with PACE at 50%% of the 5-hour window, "
                                         "PAUSE at a pause line, or STALE")
    alarm.add_argument("--advised", metavar="RESETS_AT",
                       help="the 5-hour window, by its reset time, whose PACE was "
                            "already reported")
    sub.add_parser("wake", help="exit with RESUME once a window that reached its pause "
                                "line or limit has released, plus the margin")
    sub.add_parser("idle", help="mark this session idle: finished, nothing pending; its "
                                "watchers keep their events to themselves")
    busy = sub.add_parser("busy", help="mark this session busy again (the default)")
    busy.add_argument("--hook", action="store_true",
                      help="read conversationId and invocationNum from PreInvocation hook JSON")
    args = parser.parse_args(argv)
    if args.command in ("idle", "busy"):
        return cmd_flag(args)
    try:
        usage = AgyUsage(os.environ, selector=args.group)
        {"status": cmd_status, "alarm": cmd_alarm, "wake": cmd_wake}[args.command](usage, args)
    except Unavailable as error:
        print(f"usage-pacing: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
