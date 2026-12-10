#!/usr/bin/env python3
"""Pace the current Codex thread using its local daemon's subscription quota."""

import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
from uuid import UUID

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "tools"))
from _usage_pacing import (  # noqa: E402
    ADVISE_AT, MAX_PARALLEL, WINDOWS, IdleFlag, Snapshot, Unavailable, clock,
    pause_line, verdict, window_line,
)

POLL = 60
MARGIN = 120
RPC_TIMEOUT = 8
DURATIONS = {300: "five_hour", 10080: "seven_day"}
LIMIT_ID = "codex"


class ReadError(Exception):
    """The daemon cannot currently provide a usable reading."""


def snapshot_from_limits(result, now):
    buckets = result.get("rateLimitsByLimitId") or {}
    bucket = buckets.get(LIMIT_ID)
    legacy = result.get("rateLimits") or {}
    if bucket is None and legacy.get("limitId", LIMIT_ID) == LIMIT_ID:
        bucket = legacy
    if not isinstance(bucket, dict):
        raise ReadError(f"No limit bucket {LIMIT_ID!r} in the daemon response.")
    windows = dict.fromkeys((key for key, _ in WINDOWS), (None, None))
    for name in ("primary", "secondary"):
        window = bucket.get(name) or {}
        key = DURATIONS.get(window.get("windowDurationMins"))
        if key is None:
            continue
        used, reset = window.get("usedPercent"), window.get("resetsAt")
        if (type(used) is not int or used < 0
                or (reset is not None and (type(reset) is not int or reset < 0))
                or (used and not reset)):
            raise ReadError(f"The daemon returned unusable usage for the {key} window.")
        windows[key] = used, reset or None
    if all(used is None for used, _ in windows.values()):
        raise ReadError(f"Bucket {LIMIT_ID!r} has no supported 5-hour or weekly window.")
    return Snapshot(now, windows)


class Daemon:
    def __init__(self, socket, thread_id):
        self.socket = socket
        self.thread_id = thread_id
        self.identity = None

    @contextmanager
    def connect(self):
        try:
            from websockets.exceptions import WebSocketException
            from websockets.sync.client import unix_connect
        except ImportError as error:
            raise Unavailable("Install Python websockets 12+ (Fedora: "
                              "sudo dnf install python3-websockets).") from error

        try:
            with unix_connect(str(self.socket), open_timeout=RPC_TIMEOUT,
                              close_timeout=1) as ws:
                yield ws
        except (OSError, WebSocketException, ValueError, TypeError, AttributeError) as error:
            raise ReadError(f"Cannot read the local Codex daemon ({type(error).__name__}). "
                            "Check the daemon and its control socket.") from error

    def read(self, *, require_loaded=False):
        with self.connect() as ws:
            self.call(ws, 1, "initialize", {
                "clientInfo": {"name": "agent-toolbox-usage-pacing", "version": "1"},
            })
            ws.send(json.dumps({"method": "initialized"}))
            thread = self.call(ws, 2, "thread/read", {"threadId": self.thread_id}).get("thread") or {}
            if thread.get("id") != self.thread_id or thread.get("ephemeral") is not False:
                raise Unavailable("The local daemon could not verify this saved Codex thread.")
            if require_loaded and (thread.get("status") or {}).get("type") not in ("active", "idle"):
                raise Unavailable("Open this thread in the local daemon-backed Codex CLI before arming.")
            if thread.get("modelProvider") != "openai":
                raise Unavailable("Usage pacing requires the built-in OpenAI subscription provider.")
            account = self.call(ws, 3, "account/read", {"refreshToken": False}).get("account") or {}
            if account.get("type") != "chatgpt" or not account.get("email"):
                raise Unavailable("The local Codex daemon must be signed into ChatGPT.")
            if self.identity is not None and self.identity != account["email"]:
                raise Unavailable("The Codex daemon's ChatGPT login changed. Re-arm from the thread.")
            self.identity = account["email"]
            return snapshot_from_limits(
                self.call(ws, 4, "account/rateLimits/read", {}), time.time())

    @staticmethod
    def call(ws, number, method, params):
        ws.send(json.dumps({"id": number, "method": method, "params": params}))
        deadline = time.monotonic() + RPC_TIMEOUT
        while (remaining := deadline - time.monotonic()) > 0:
            reply = json.loads(ws.recv(timeout=remaining))
            if reply.get("id") == number and "method" not in reply:
                if not isinstance(reply.get("result"), dict):
                    code = (reply.get("error") or {}).get("code", "unknown")
                    raise ReadError(f"Codex daemon request {method} failed (code {code}).")
                return reply["result"]
        raise ReadError(f"Codex daemon request {method} timed out.")


class Wake:
    def __init__(self):
        self.deadline = None

    def observe(self, snapshot, now):
        """Keep the latest release across overlapping pauses and the safety margin."""
        hot = snapshot.hot(now)
        if hot:
            self.deadline = max(self.deadline or 0, max(hot.values()) + MARGIN)
        return self.deadline is not None and now >= self.deadline

    def delay(self, now):
        if self.deadline is not None and self.deadline > now:
            return min(POLL, self.deadline - now)
        return POLL


def run(*args):
    try:
        return subprocess.run(args, text=True, capture_output=True, timeout=30, check=False)
    except OSError as error:
        raise Unavailable(f"Could not run {args[0]}: {error.strerror}.") from error
    except subprocess.TimeoutExpired as error:
        raise Unavailable(f"Running {args[0]} timed out.") from error


def require_success(result):
    if result.returncode:
        raise Unavailable(result.stderr.strip() or f"Command failed with status {result.returncode}.")
    return result.stdout


def thread_scope(home, thread):
    scope = hashlib.sha256(os.fsencode(home)).hexdigest()[:16]
    return f"{scope}-{thread}"


def service_name(home, thread):
    return f"codex-usage-pacing-{thread_scope(home, thread)}"


def service_info(name):
    result = run("systemctl", "--user", "show", name + ".service",
                 "--property=ActiveState,InvocationID,LoadState")
    fields = dict(line.split("=", 1) for line in result.stdout.splitlines() if "=" in line)
    if fields.get("LoadState") == "not-found":
        return None
    require_success(result)
    return fields.get("InvocationID") if fields.get("ActiveState") == "active" else None


def queue_wake(codex, daemon, invocation):
    message = (
        f"Codex usage-pacing RESUME event (watcher {invocation}). A quota pause "
        "released at least two minutes ago. Follow the usage-pacing skill from "
        "this conversation and check status with --wake-id " + invocation + ". "
        "If the watcher still matches and earlier authorized work is unfinished, "
        "resume it at full effort from its last checkpoint and recover any "
        "interrupted steps. If nothing is pending, leave the service running and "
        "mark the thread idle. If the watcher was stopped or replaced, discard this event."
    )
    result = run(codex, "queue", "--remote", f"unix://{daemon.socket}", "--resume",
                 "--thread", daemon.thread_id, "--message", message)
    require_success(result)
    # Queue can acknowledge the message and still warn that resume failed.
    # Retrying would insert a second continuation into the thread.
    if result.stderr.strip():
        print(result.stderr.strip(), file=sys.stderr, flush=True)
    print("RESUME message queued to the original Codex thread.", flush=True)


def write_reading(directory, invocation, wake, snapshot=None, error=None):
    record = dict(invocation=invocation, deadline=wake.deadline,
                  fetched=snapshot.fetched if snapshot else None,
                  windows=snapshot.windows if snapshot else None, error=error)
    temporary = directory / "reading.tmp"
    temporary.write_text(json.dumps(record))
    temporary.replace(directory / "reading.json")


def watch(daemon, codex, flag):
    if not (os.environ.get("RUNTIME_DIRECTORY") and os.environ.get("INVOCATION_ID")):
        raise Unavailable("Start the wake service with arm.")
    directory = Path(os.environ["RUNTIME_DIRECTORY"])
    invocation = os.environ["INVOCATION_ID"]
    wake = Wake()
    previous_error = None
    while True:
        try:
            snapshot = daemon.read()
        except ReadError as error:
            message = str(error)
            if message != previous_error:
                print(f"STALE: {message}", file=sys.stderr, flush=True)
                previous_error = message
            write_reading(directory, invocation, wake, error=message)
        else:
            if previous_error:
                print("Codex quota readings recovered.", flush=True)
                previous_error = None
            ready = wake.observe(snapshot, time.time())
            if ready:
                # A release while idle has no work to resume. Keep polling for the next pause.
                wake.deadline = None
            write_reading(directory, invocation, wake, snapshot)
            if ready and not flag.idle():
                queue_wake(codex, daemon, invocation)
        time.sleep(wake.delay(time.time()))


def read_watcher(directory, invocation):
    try:
        record = json.loads((directory / "reading.json").read_text())
    except FileNotFoundError:
        return None, None
    if record["invocation"] != invocation:
        return None, None
    if record["error"]:
        raise ReadError(record["error"])
    if time.time() - record["fetched"] > POLL + 4 * RPC_TIMEOUT + 5:
        raise ReadError("The wake service's quota reading is stale. Check its journal.")
    return Snapshot(record["fetched"], record["windows"]), record["deadline"]


def show_status(snapshot, deadline):
    now = time.time()
    for key, _ in WINDOWS:
        line = pause_line(key, snapshot.windows[key][1], now)
        threshold = "pauses only at 100%" if line is None else f"pauses at {line}%"
        print(f"{window_line(snapshot, key, now)} ({threshold})")
    state, key = verdict(snapshot, now)
    if state == "pause":
        deadline = max(deadline or 0, max(snapshot.hot(now).values()) + MARGIN)
    if deadline is not None:
        print(f"verdict: PAUSE, wake no earlier than {clock(deadline, now)}")
    elif state == "pace":
        print(f"verdict: PACE, at most {MAX_PARALLEL} subagents in parallel until "
              f"{clock(snapshot.windows[key][1], now)}")
    else:
        print(f"verdict: OK, below the {ADVISE_AT}% advisory and observed pause lines")


def installed_codex():
    codex = shutil.which("codex")
    if not codex:
        raise Unavailable("Install Codex CLI and put codex on PATH.")
    return os.path.abspath(codex)


def thread_id(value, error_message):
    try:
        return str(UUID(value if isinstance(value, str) else ""))
    except ValueError as error:
        raise Unavailable(error_message) from error


def hook_thread():
    try:
        payload = json.load(sys.stdin)
    except ValueError as error:
        raise Unavailable("Expected the Codex UserPromptSubmit JSON object on stdin.") from error
    if not isinstance(payload, dict):
        raise Unavailable("Expected the Codex UserPromptSubmit JSON object on stdin.")
    return thread_id(payload.get("session_id"), "The Codex hook did not supply a valid session_id.")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.set_defaults(hook=False)
    parser.add_argument("--thread", default=os.environ.get("CODEX_THREAD_ID"),
                        help="exact saved session UUID (default: CODEX_THREAD_ID)")
    commands = parser.add_subparsers(dest="command", required=True)
    status = commands.add_parser("status", help="read quota and report this thread's wake state")
    status.add_argument("--wake-id", help="verify a queued wake belongs to this service invocation")
    commands.add_parser("arm", help="start the wake service for this thread")
    commands.add_parser("off", help="stop the wake service for this thread")
    commands.add_parser("idle", help="mark finished work; withhold automatic wakes")
    busy = commands.add_parser("busy", help="mark work in progress; allow automatic wakes")
    busy.add_argument("--hook", action="store_true", help="read the thread UUID from UserPromptSubmit JSON")
    worker = commands.add_parser("watch", help="run the systemd worker")
    worker.add_argument("--codex", required=True)
    args = parser.parse_args(argv)

    flag_command = args.command in ("idle", "busy")
    try:
        if not flag_command and sys.platform != "linux":
            raise Unavailable("Automatic wake requires Linux user systemd. "
                              "Use /status and resume the thread manually on this platform.")
        thread = hook_thread() if args.hook else thread_id(
            args.thread, "Run inside the Codex thread or pass its exact UUID with --thread.")
        home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex").expanduser().resolve()
        state_home = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state").resolve()
        flag = IdleFlag("codex", thread_scope(home, thread), {"XDG_STATE_HOME": str(state_home)})
        if flag_command:
            if args.command == "idle":
                flag.set_idle()
            else:
                flag.set_busy()
            if not args.hook:
                print(f"session: {args.command}")
            return 0

        name = service_name(home, thread)
        runtime = Path(os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")) / name
        daemon = Daemon(home / "app-server-control/app-server-control.sock", thread)

        if args.command == "watch":
            watch(daemon, args.codex, flag)
            return 0
        invocation = service_info(name)
        if args.command == "off":
            if invocation:
                require_success(run("systemctl", "--user", "stop", name + ".service"))
            print("wake: off")
            return 0
        if args.command == "status" and args.wake_id and args.wake_id != invocation:
            raise Unavailable("This queued wake belongs to a stopped or replaced service.")
        if args.command == "arm" and not invocation:
            daemon.read(require_loaded=True)
            codex = installed_codex()
            result = run(
                "systemd-run", "--user", "--collect", "--expand-environment=no",
                "--unit=" + name, "--property=Type=exec",
                "--property=RuntimeDirectory=" + name, "--property=RuntimeDirectoryMode=0700",
                "--setenv=CODEX_HOME=" + str(home), "--setenv=XDG_STATE_HOME=" + str(state_home),
                sys.executable, "-u",
                str(Path(__file__).resolve()), "--thread", thread, "watch", "--codex", codex,
            )
            # Another arm can win while this one is checking the daemon.
            invocation = service_info(name)
            if not invocation:
                require_success(result)
                raise Unavailable(f"The wake service exited. Inspect journalctl --user -u {name}.service.")
        print(f"session: {'idle' if flag.idle() else 'busy'}", flush=True)
        if invocation:
            print(f"wake: armed ({name}.service)", flush=True)
            snapshot, deadline = read_watcher(runtime, invocation)
            if snapshot is None:
                if args.command == "status" and args.wake_id:
                    raise ReadError("The queued wake has no matching quota reading. Check status again.")
                print("The worker is fetching its first quota reading. Run status again before making a pacing decision.")
                return 0
        else:
            print("wake: off", flush=True)
            snapshot, deadline = daemon.read(), None
        show_status(snapshot, deadline)
    except (Unavailable, ReadError, OSError) as error:
        print(f"usage-pacing: {error}", file=sys.stderr)
        # Codex treats a UserPromptSubmit hook exiting 2 as a blocked prompt.
        return 1 if flag_command else 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
