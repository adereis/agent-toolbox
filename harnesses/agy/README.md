# Antigravity (`agy`) Harness Integration

Integrations and skills for Google Antigravity (`agy`).

## Available components

| Component | Type | Destination | Documentation |
|-----------|------|-------------|---------------|
| `whats-new` | Skill | `skills/whats-new` | [Release digest skill](skills/whats-new/SKILL.md) |
| `usage-pacing` | Skill | `skills/usage-pacing` | [Usage pacing skill](skills/usage-pacing/SKILL.md) |
| `agy-whats-new.py` | Script | `scripts/agy-whats-new.py` | Below |
| `agy-usage-pacing.py` | Script | `scripts/agy-usage-pacing.py` | Below |
| `statusline.sh` | Setting | `~/.gemini/antigravity-cli/statusline.sh` | [Statusline](settings/README.md) |
| `convene` | Command | `~/.local/bin/convene` | [Convene plugin](../claude-code/plugins/convene/README.md) |
| `global-baseline.md` | Instruction module | `instructions/global-baseline.md` | Below |

## Installation

Install components using `tools/install.py`:

```bash
# Preview links (dry-run)
python3 tools/install.py --harness agy --scope user --component skills --component scripts --component settings

# Apply user-scoped links
python3 tools/install.py --harness agy --scope user --component skills --component scripts --component settings --apply
```

* **User scope** installs into `~/.gemini/config/` (and `settings` into `~/.gemini/antigravity-cli/`, beside `settings.json`).
* **Project scope** installs into `<project>/.agents/`.

## Global baseline

The `instructions` component links the shared policy modules under
`~/.gemini/config/instructions/`, where they do nothing until adopted:

```bash
python3 tools/install.py --harness agy --scope user --component instructions --apply
```

Then follow [the adoption prompt](../../prompts/adopt-baseline.md). It adds an
include of `config/instructions/global-baseline.md` to
`~/.gemini/GEMINI.md` and an Antigravity section that tells the model how to
find its own model id, which Antigravity reports only by display name.
Antigravity resolves a relative include against `~/.gemini/`, and an include
it cannot resolve is silent, so the prompt ends by checking that the model
sees the module.

Over SSH, Antigravity stores and looks for its login in a file rather than in
the login keyring, so a CLI that was signed in at the desktop reports
`You are not logged into Antigravity.` Sign in once from the SSH session by
running `agy` without arguments.

## Release digest (`agy-whats-new.py`)

Correlates Antigravity CLI releases with local machine configuration and environment.
Bullets are tagged with matching configuration signals (such as `auto-mode`, `sandbox`,
`plugins`, `skills`, `rules`, `hooks`, `mcp`, `subagents`, `telemetry`), while entries
belonging exclusively to other operating systems or environments are withheld.

### CLI Usage

```bash
# Report releases published since your last recorded baseline
python3 harnesses/agy/scripts/agy-whats-new.py

# Report the last 3 releases
python3 harnesses/agy/scripts/agy-whats-new.py --releases 3

# Report releases since an explicit version
python3 harnesses/agy/scripts/agy-whats-new.py --since 1.4.0

# Search changelog for a feature across all releases
python3 harnesses/agy/scripts/agy-whats-new.py --topic "auto-mode" --topic "accept-edits"

# Record the baseline after reviewing a window
python3 harnesses/agy/scripts/agy-whats-new.py --since 1.3.0 --through 1.4.2 --commit
```

### Options

* `--releases N`: The N newest releases.
* `--since VERSION`: Exclusive baseline version.
* `--through VERSION`: Inclusive ceiling version (pins the window for `--commit`).
* `--commit`: Records the newest reported version as baseline in state.
* `--topic PATTERN`: Searches all notes for regex patterns (repeatable).
* `--relevant-only`: Shows only bullets matching active configuration signals.
* `--no-filter`: Disables platform filtering (includes notes for other operating systems).
* `--changelog FILE`: Reads an explicit changelog file instead of querying `agy changelog`.
* `--offline`: Forbids executing subprocesses if a cached changelog exists.
* `--json`: Machine-readable JSON output.

## Usage pacing (`agy-usage-pacing.py`)

Paces a long autonomous `agy` session against a quota group's 5-hour and weekly
limits, behind the `/usage-pacing` skill (`disable-model-invocation: true`, so
it costs no context until invoked).

Rules:
- At 50% of the 5-hour window, advise pacing: at most 3 subagents in parallel
  until the reset. The weekly window has no 50% advisory.
- At a pause line, pause autonomous work unless the user overrides: 95% on the
  5-hour window; 95% on the weekly window, rising to 98% under 16 hours before
  its reset and gone under 2 hours before it.
- Two minutes after the pausing window releases, wake the session to resume.

Unlike Claude Code's pacing script, `agy-usage-pacing.py` queries
`agy usage --json` directly (no statusline sidecar cache) and selects a model
quota group with `--group` (matched by group name, bucket prefix such as
`gemini` or `3p`, or active model name). Inside `agy`'s sandbox, run it with
`BypassSandbox: true`.

```bash
# Check both windows and see the watcher commands to arm
python3 harnesses/agy/scripts/agy-usage-pacing.py --group gemini status

# Watchers (run as background tasks; each exits once with one event)
python3 harnesses/agy/scripts/agy-usage-pacing.py --group gemini alarm
python3 harnesses/agy/scripts/agy-usage-pacing.py --group gemini wake

# Mark the current conversation idle or busy (no --group needed)
python3 harnesses/agy/scripts/agy-usage-pacing.py idle
python3 harnesses/agy/scripts/agy-usage-pacing.py busy
```

### Idle sessions

A watcher's exit wakes the session and costs a turn even when nothing is
pending. `idle` marks a conversation whose work is finished, `busy` clears
the flag, and `status` reports it. While the conversation is idle, `alarm`
withholds `PACE`, `PAUSE`, and `STALE`, and `wake` withholds `RESUME`, while
both keep watching; once the conversation is busy again, an event that still
holds is reported.

The flag is one file per conversation under
`$XDG_STATE_HOME/agent-toolbox/usage-pacing/agy/` (`~/.local/state` when
`XDG_STATE_HOME` is unset), keyed by `ANTIGRAVITY_CONVERSATION_ID`, which
background tasks inherit. Absence means busy, so a conversation that never
marks itself idle or stops mid-task on a limit is woken as before. Flags left
by ended conversations are removed after a week. Because `$XDG_STATE_HOME` is
outside Antigravity's terminal sandbox, run `idle` and `busy` with
`BypassSandbox: true`.

To clear the flag automatically at the start of every turn, add this optional
`PreInvocation` hook to `~/.gemini/config/hooks.json` (adjust the script path
if you installed it elsewhere):

```json
{
  "usage-pacing": {
    "PreInvocation": [
      {
        "type": "command",
        "command": "~/.gemini/config/scripts/agy-usage-pacing.py busy --hook"
      }
    ]
  }
}
```

Antigravity runs `PreInvocation` before every model call in a turn
(`invocationNum` `0` at the start of the turn, then `1`, `2`, ... after tool
calls). `busy --hook` reads `conversationId` and `invocationNum` from stdin
JSON, clears only that conversation's flag when `invocationNum` is `0` (so
the final reply after calling `idle` does not undo it), and writes `{}` to
stdout. Invalid input or filesystem errors are reported on stderr with exit
status 1 (never 2); Antigravity `PreInvocation` hooks fail open and never
block the turn. Without the hook, run `busy` at the start of every turn that
does work.
