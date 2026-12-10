---
name: usage-pacing
description: Pace this session's autonomous work against the subscription's 5-hour and weekly usage limits. Advise at 50% of the 5-hour window, pause at 95% (weekly 98% within 16h of its reset, none within 2h), and wake the session 2 minutes after the reset. Typed on request; "off" stops it.
argument-hint: "[off]"
disable-model-invocation: true
---

The user has turned on usage pacing for the rest of this session. Long
autonomous runs, and fan-outs of sub-agents in particular, can exhaust the
plan's 5-hour window mid-task. When that happens every running agent fails
at once and nothing brings the session back. Pacing limits parallel
fan-out past 50%, pauses before a limit is hit, and resumes at full steam
after the reset.

If `$ARGUMENTS` is `off`, stop the two watchers below with TaskStop, tell
the user that pacing is off, and stop here.

## Only you pace; sub-agents do not

You, the main agent orchestrating the work, hold the quota and do all the
pacing. You control how many sub-agents run at once, when they start, and
when they stop. Sub-agents run their tasks without interference from this
skill. Put nothing about usage, pacing or limits in a sub-agent's brief, and
never ask one to check `status`, arm a watcher, slow down or pause itself.
This holds for Claude seats you start through other tools as well.

## The utility

Run `~/.claude/scripts/claude-code-usage-pacing.py`, or
`harnesses/claude-code/scripts/claude-code-usage-pacing.py` from an Agent
Toolbox checkout when it is not installed. It reads the usage snapshot that
the status line's `statusline-usage.sh` keeps, and refreshes it when needed.

- `status` prints both windows, a verdict (`OK`, `PACE` or `PAUSE`) and the
  exact watcher commands to arm.
- `alarm` exits when the 5-hour window reaches 50% (`PACE`) or either window
  reaches its pause line (`PAUSE`).
- `wake` exits two minutes after a window that reached its pause line lets
  go (`RESUME`). It covers a limit that is hit outright, too. A session
  blocked by a limit cannot run anything, so the wake must already be armed
  when the limit hits.
- `idle` marks this session idle, and `busy` marks it busy again (below).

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

Each watcher runs as a background task: Bash with `run_in_background: true`,
one task per watcher. Its exit is what wakes the session. Every event it
prints ends with the exact command that re-arms it; run that command as
printed. Exit status 2 means pacing cannot run here. Show the user the
message, say that pacing is off, and continue without it.

## Turning it on

1. Run `status`.
2. Arm the watchers it lists. That is normally both of them; when a window
   is already past its pause line, only the wake. Keep each task id, because TaskStop
   needs it.
3. Tell the user, in two lines, where both windows stand and what is armed.

## While it is on

**Never compromise quality, effort, thoroughness, or scope because of usage
limits.** Reducing scope, skipping steps or checks, cutting corners, or
lowering effort to save quota is exclusively a decision for the user to
make explicitly — never something you decide autonomously. Pacing only
controls parallel fan-out (sub-agents) and when work pauses and resumes; it
never changes how hard you work or what you deliver.

- **Before starting sub-agents**, run `status`. Below 50% of the 5-hour
  window this skill sets no cap.
- **Past 50% of the 5-hour window**, run at most 3 sub-agents in parallel
  until the reset. Queue the rest and start each one as another finishes.
  Agents already running keep running; just start no new ones until fewer
  than 3 are left. If you are not running sub-agents (or are within the
  3-agent cap), keep working at full effort and full quality until a pause
  line is reached. The weekly window has no 50% advisory.

## Idle and busy

A watcher's exit wakes the session, and that costs a turn even when there is
nothing to do. So tell the watchers when the session is idle. While it is,
the alarm keeps PACE, PAUSE and STALE to itself and the wake keeps RESUME to
itself, and both go on watching. Once the session is busy again, an event
that still holds is reported.

- **Run `idle` as the last command of a turn that leaves nothing pending:**
  no sub-agent running, no background job whose result you are waiting for,
  no step of the plan left. Ending a turn to wait for a job or a sub-agent is
  not idle, so do not run it then.
- **Run `busy` before starting work that did not come from the user's
  prompt,** such as a task notification or a watcher's event. A
  `UserPromptSubmit` hook marks the session busy when the user writes (the
  utility's `busy --hook`, set up in the scripts README); without the hook,
  run `busy` at the start of every turn that does work.
- Busy is the default, so a session that never runs `idle`, or stops
  mid-task, is woken for every event as before. `idle` and `busy` exit 1
  when there is no session id (`CLAUDE_CODE_SESSION_ID`); then the watchers
  wake the session for everything, as before, and there is nothing to report.

## Events

**PACE.** Apply the 3-agent parallelism limit above (without reducing
effort, quality, or scope) and re-arm the alarm with the printed command.
Tell the user in one line, with the hours left until the reset.

**PAUSE.** The user may already have told you in this session to keep
going past the pause line. If so, keep working: the override holds until
the wake reports RESUME, and the wake stays armed. Otherwise, pause:

- Start no new work, sub-agents, or Claude seats (such as `convene ask`
  to a Claude model).
- Stop running sub-agents with TaskStop. This is your call as the
  orchestrator; the sub-agents never learn why. Their transcripts
  persist. Note each one's name or id and what it was doing, so it can be
  resumed with SendMessage.
- Leave background jobs that spend no quota running: builds, renders,
  tests.
- Confirm the wake task is still running, and re-arm it if not. Do not
  re-arm the alarm until the wake reports RESUME.
- End the turn with a short note to the user. It names the window, its
  usage, the time work resumes, and that they can say "keep going" to
  override.

**RESUME.** Run `status`. If work was paused, resume it at full steam:
restart every sub-agent stopped at the pause by sending it a SendMessage
that tells it to continue, then continue the plan at full effort and
original scope. If the limit hit mid-turn instead, check what was in flight
before continuing: sub-agents that died at the limit need restarting the
same way. If nothing is pending, run `idle`. Either way, re-arm both
watchers.

**STALE.** The usage snapshot stopped refreshing, so the thresholds cannot
be checked. Tell the user in one line, including the error it printed,
keep working, and re-arm the alarm.

## Staying on until disabled

Once enabled, pacing and its watchers stay active for the remainder of the
session until the user explicitly turns it off (`/usage-pacing off`). Do
**not** stop the watchers just because a task or autonomous run finished.
If a watcher wakes the session while nothing is pending, confirm no work is
pending, re-arm the watcher(s) as the event specifies (on `PAUSE`, confirm
`wake` is running and wait for `RESUME` before re-arming `alarm`), and run
`idle`.
