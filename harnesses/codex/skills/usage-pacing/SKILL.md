---
name: usage-pacing
description: On request, pace this Codex CLI thread against its ChatGPT subscription quota and resume it after a quota pause. Use with long autonomous work on a local daemon-backed session. Invoke with off to stop pacing.
---

Pace the main thread's authorized work for the rest of this session. Agent
briefs need only their tasks. Keep the original scope and eventually run
every planned step.

## Commands

Use `codex-usage-pacing.py` from the first applicable location:

- The project installation at `<project>/.agents/scripts/`.
- The user installation at `~/.agents/scripts/`.
- The checkout at `harnesses/codex/scripts/`. Resolve the loaded skill
  directory to find that checkout if needed.

Run the commands from the current thread. The utility gets the exact UUID
from `CODEX_THREAD_ID` and uses the local daemon for the current
`CODEX_HOME`. Supply `--thread UUID` before the command only if the
environment lacks the ID and the current UUID is known. Never infer it from
session recency. These commands need access to the local daemon and user
systemd sockets. If the sandbox blocks socket access, use the shell tool's
normal escalation path.

- `arm` starts one wake service for this thread and reports its state.
- `status` prints both quota windows and the current verdict. If the
  worker is taking its first reading, check again before starting work.
- `off` stops this thread's service. When invoked with `off`, run it,
  confirm pacing is off, and stop.

Arm before starting autonomous work. Tell the user the current window
readings and whether the wake is armed. A failed quota read or unavailable
service means pacing is unavailable. Report the error and continue
authorized work. If the service is alive but reports a stale reading, it
will retry. Check again at the next work checkpoint.

## Active work

Run `status` before launching subagents or other Codex seats on this
subscription, after they finish, and at natural checkpoints in longer
work. Use short waits while supervising model-backed work so these checks
can happen while it is active. If `status` reports `wake: off` while
pacing is enabled, run `arm` again and verify the service before relying
on automatic wake.

- **OK.** Continue at the requested pace.
- **PACE.** At 50% of the 5-hour window, report the reset time once and run
  at most three subagents concurrently until that window resets. Let
  already-running agents finish. Queue the rest and start them as slots
  open. The weekly window has no advisory.
- **PAUSE.** The 5-hour pause starts at 95%. The weekly line is 95% until
  16 hours before reset, 98% until two hours before reset, and 100% for
  the last two hours. An exhausted window holds until its reset. The wake
  waits two minutes after every observed blocking window releases.

At PAUSE, honor an explicit instruction from this session to keep going
until the next wake. Otherwise start no new quota-consuming work. Record
which authorized agent tasks need resuming and preserve their partial
changes before interrupting them with an available Codex control. Leave
builds, tests, and other quota-free jobs running. Report the window,
earliest wake time, and that the user can say “keep going” to override.
Keep the wake service armed and end the turn.

## Waking and finishing

The service can queue a RESUME event even if quota exhaustion cut off the
turn. On receipt, run `status --wake-id ID` with the event's watcher ID.
Discard the event if that watcher was stopped or replaced. If the verdict
is PAUSE again, wait for the next wake. Otherwise check any work in flight
when the pause began, resume interrupted agent tasks as needed, and
continue the authorized plan. The service keeps watching across resets.

When the autonomous work finishes, stop the service with `off` before
handing the thread back. The session's opt-in still applies to new
autonomous work. Arm again when it starts. An explicit `off` ends the
opt-in.
