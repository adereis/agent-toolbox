---
name: usage-pacing
description: Pace this session's autonomous work against the Antigravity subscription's 5-hour and weekly usage limits. Advise at 50% of the 5-hour window, pause at 95% (weekly 98% within 16h of its reset, none within 2h), and wake the session 2 minutes after the reset. Typed on request; "off" stops it.
disable-model-invocation: true
---

The user has turned on usage pacing for the rest of this session. Long
autonomous runs, and fan-outs of subagents in particular, can exhaust the
plan's 5-hour window mid-task. When that happens every running agent fails
at once and nothing brings the session back. Pacing spends the window
deliberately, pauses before the limit, and resumes on its own after the
reset.

If the user invoked this skill with `off`, stop both watchers below with
`manage_task` (`Action: "kill"`), tell the user that pacing is off, and
stop here.

## Only you pace; subagents do not

You, the main agent orchestrating the work, hold the quota and do all the
pacing. You control how many subagents run at once, when they start, and
when they stop. Subagents run their tasks without interference from this
skill. Put nothing about usage, pacing or limits in a subagent's brief, and
never ask one to check `status`, arm a watcher, slow down or pause itself.
This holds for Antigravity seats you start through other tools (such as
`convene ask`) as well.

## The utility

Run `~/.gemini/config/scripts/agy-usage-pacing.py`, or
`harnesses/agy/scripts/agy-usage-pacing.py` from an Agent Toolbox checkout
when it is not installed. Keep the checkout intact either way, because it
imports `tools/_usage_pacing.py`.

It queries `agy usage --json` directly, which needs network access and
write access to `~/.gemini/antigravity-cli/`, so always run it with
`BypassSandbox: true`.

Antigravity separates quota by model group (for example, `Gemini Models`
and `Claude and GPT models`). Pass `--group` matching this session's active
model (such as `--group gemini`, `--group claude`, or the active model's
display name). Every command the utility prints already includes the
resolved `--group`.

- `status` prints the quota group, both windows, a verdict (`OK`, `PACE` or
  `PAUSE`) and the exact watcher commands to arm.
- `alarm` exits when the 5-hour window reaches 50% (`PACE`) or either window
  reaches its pause line (`PAUSE`).
- `wake` exits two minutes after a window that reached its pause line lets
  go (`RESUME`). It covers a limit that is hit outright, too. A session
  blocked by a limit cannot run anything, so the wake must already be armed
  when the limit hits.

The pause lines:

| Window | Pause line |
|--------|------------|
| 5-hour | 95% |
| weekly, 16 hours or more before its reset | 95% |
| weekly, less than 16 hours before its reset | 98% |
| weekly, less than 2 hours before its reset | none |

The weekly line rises as its reset nears, so a weekly pause can lift
before the reset. A pause at 96% with 20 hours left lifts at the 16-hour
mark, when the line moves to 98%. A limit actually hit (100%) still blocks
until the reset, and the wake waits for that. The utility applies all of
this, so you never compute it.

Each watcher runs as a background task: `run_command` with
`WaitMsBeforeAsync: 500`, `IsDaemon: false`, `BypassSandbox: true`, and no
`NotificationTimeoutSeconds`, one task per watcher. Its exit is what wakes
the session. Every event it prints ends with the exact command that re-arms
it; run that command as printed. Exit status 2 means pacing cannot run
here. Show the user the message, say that pacing is off, and continue
without it.

## Turning it on

1. Run `status` with `--group` matching your active model (and
   `BypassSandbox: true`).
2. Arm the watchers it lists. That is normally both of them; when a window
   is already past its pause line, only the wake. Keep each returned task
   id, because `manage_task` (`Action: "kill"`) needs it.
3. Tell the user, in two lines, where both windows stand and what is armed.

## While it is on

Pacing changes when work runs and how much runs at once, never what runs.
Never drop, shrink or defer a planned step to save quota.

- **Before starting subagents**, run `status`. Below 50% of the 5-hour
  window this skill sets no cap.
- **Past 50% of the 5-hour window**, run at most 3 subagents in parallel
  until the reset. Queue the rest and start each one as another finishes.
  Agents already running keep running; just start no new ones until fewer
  than 3 are left. Spread the remaining work over the hours left before the
  reset, which `status` and the event both print. The weekly window has no
  50% advisory.

## Events

**PACE.** Apply the 3-agent limit above and re-arm the alarm with the
printed command. Tell the user in one line, with the hours left until the
reset.

**PAUSE.** The user may already have told you in this session to keep
going past the pause line. If so, keep working: the override holds until
the wake reports RESUME, and the wake stays armed. Otherwise, pause:

- Start no new work, subagents (`invoke_subagent`), workflows
  (`run_workflow`), or seats in this quota group (such as `convene ask` to
  a model in the same group).
- Handle running subagents carefully (inspect them with
  `manage_subagents(Action="list")`):
  - **Idle / waiting subagents**: leave them alone and message them with
    `send_message` after RESUME.
  - **Running `share` / `branch` subagents**: `manage_subagents(Action="kill")`
    deletes their isolated workspace, so do not kill them before
    integrating their edits unless you are prepared to redo that work after
    RESUME.
  - **Running `inherit` / read-only subagents**: stop them with
    `manage_subagents(Action="kill")` if they are actively spending quota;
    their logs and artifacts persist, so note each one's task to re-launch
    after RESUME.
- Leave background jobs that spend no quota running: builds, renders,
  tests.
- Confirm the wake task is still running (`manage_task(Action="list")`),
  and re-arm it if not. Do not re-arm the alarm until the wake reports
  RESUME.
- End the turn with a short note to the user. It names the window, its
  usage, the time work resumes, and that they can say "keep going" to
  override.

**RESUME.** Run `status`. Continue waiting subagents with `send_message`,
re-launch any subagents killed at the pause (pointing them at preserved
artifacts if useful), then continue the plan. If the limit hit mid-turn
instead, check what was in flight before continuing. Re-arm both watchers.

**STALE.** `agy usage --json` stopped refreshing, so the thresholds cannot
be checked. Tell the user in one line, including the error it printed,
keep working, and re-arm the alarm.

When the autonomous work is finished and you hand the session back with
nothing left to do, stop both watchers with `manage_task(Action="kill")`.
Otherwise a reset or another session's usage would wake an idle session.
Say that pacing is still on and that the watchers are re-armed when new
autonomous work starts. Re-arm them then.
