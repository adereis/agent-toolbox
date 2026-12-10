---
name: usage-pacing
description: On request, pace this Codex CLI thread against its ChatGPT subscription quota and resume it after a quota pause. Use with long autonomous work on a local daemon-backed session. Invoke with off to stop pacing.
---

The user has turned on usage pacing for the rest of this session. Pacing
limits parallel fan-out past 50%, pauses before a limit is hit, and resumes
at full steam after the reset.

## Only you pace; subagents do not

You, the main thread orchestrating the work, hold the quota and do all the
pacing. You control how many subagents run at once, when they start, and
when they stop. Subagents run their tasks without interference from this
skill. Put nothing about usage, pacing, or limits in a subagent's brief,
and never ask one to check `status`, arm or stop the wake service, slow
down, or pause itself. This holds for other Codex seats you start through
other tools (such as `convene ask`) as well.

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
session recency. `arm`, `status`, and `off` use the local daemon or user
systemd sockets. `idle` and `busy` write the thread's local state. If the
sandbox blocks required access, use the shell tool's normal escalation path.

- `arm` starts one wake service for this thread and reports its state.
- `status` prints the idle flag, both quota windows, and the current verdict.
  If the worker is taking its first reading, check again before starting work.
- `idle` marks the thread idle after all work finishes. `busy` clears the flag.
- `off` stops this thread's service. When invoked with `off`, run it,
  confirm pacing is off, and stop.

Run `busy` and `arm` before starting autonomous work. Tell the user the
current window readings and whether the wake is armed. A failed quota read
or unavailable service means pacing is unavailable. Report the error and
continue authorized work. If the service is alive but reports a stale
reading, it will retry. Check again at the next work checkpoint.

## Active work

**Never compromise quality, effort, thoroughness, or scope because of usage
limits.** Reducing scope, skipping steps or checks, cutting corners, or
lowering effort to save quota is exclusively a decision for the user to
make explicitly — never something you decide autonomously. Pacing only
controls parallel fan-out (subagents) and when work pauses and resumes; it
never changes how hard you work or what you deliver.

Run `status` before launching subagents or other Codex seats on this
subscription, after they finish, and at natural checkpoints in longer
work. Use short waits while supervising model-backed work so these checks
can happen while it is active. If `status` reports `wake: off` while
pacing is enabled, run `arm` again and verify the service before relying
on automatic wake.

- **OK.** Continue at full effort.
- **PACE.** At 50% of the 5-hour window, report the reset time once and run
  at most 3 subagents in parallel until that window resets. Let
  already-running agents finish. Queue the rest and start each one as
  another finishes. If you are not running subagents (or are within the
  3-agent cap), keep working at full effort and full quality until a pause
  line is reached. The weekly window has no 50% advisory.
- **PAUSE.** The 5-hour pause starts at 95%. The weekly line is 95% until
  16 hours before reset, 98% until two hours before reset, and 100% for
  the last two hours. An exhausted window holds until its reset. The wake
  waits two minutes after every observed blocking window releases.

At PAUSE, honor an explicit instruction from this session to keep going
until the next wake. Otherwise start no new quota-consuming work (including
subagents or other Codex seats such as `convene ask` to a Codex model).
Record which authorized agent tasks need resuming and preserve their
partial changes before interrupting them with an available Codex control.
Leave builds, tests, and other quota-free jobs running. Report the window,
earliest wake time, and that the user can say “keep going” to override.
Keep the wake service armed and end the turn.

## Idle and busy

- Run `idle` as the last command of a turn that leaves nothing pending.
  Keep the thread busy if there is a subagent running, a job whose result
  you are waiting for, or unfinished work waiting for a quota reset.
- Run `busy` before doing work started by a notification. For user prompts,
  the optional `UserPromptSubmit` hook clears the flag before work starts.
  If the hook is unavailable or unverified, run `busy` at the start of
  every turn that does work. See the Codex README for hook setup.
- While the thread is idle, a quota release queues no continuation. The
  service keeps polling for the next pause. A missing flag means busy,
  so interrupted work still wakes after a reset.

## Waking and staying on

The service can queue a RESUME event even if quota exhaustion cut off the
turn. On receipt, run `status --wake-id ID` with the event's watcher ID.
Discard the event if that watcher was stopped or replaced. If the verdict
is PAUSE again, wait for the next wake. Otherwise, if work was paused or
interrupted, resume it at full steam: check any work in flight when the
pause began, resume interrupted agent tasks as needed, and continue the
authorized plan at full effort and original scope. If nothing is pending,
run `idle`. The service keeps watching across resets.

Once enabled, pacing and its wake service stay active for the remainder of
the session until the user explicitly turns it off (`$usage-pacing off`).
Do **not** run `off` just because a task or autonomous run finished. If a
`RESUME` event wakes the thread while nothing is pending, verify it with
`status --wake-id ID`, confirm no work is pending, leave the service
running, and run `idle`.
