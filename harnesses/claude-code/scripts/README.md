# Scripts

Utilities for Claude Code. Run them from this checkout or use symlinks.
Keep the checkout intact: session recovery imports the shared
`tools/_session_resume.py` module and the release digest imports
`tools/_whats_new.py`. Copying just those entry points is insufficient;
`claude-memory-sync.py` is self-contained.

## claude-code-session-resume.py

Smart session resume with enriched history. For each recent session it shows the
session title (the AI-generated or renamed name from `/resume`), an arc of
prompts, and recognized git commit results from the session; `-v` adds edited files.

**Run it from a shell, not from inside Claude Code.** When you pick a session it
`exec`s `claude --resume <id>` in place, so it must be your terminal's foreground
process — that can't work as a slash command from within a running session
(and Claude Code's built-in `/resume` already covers the in-session case). The
`commands` component puts it on your `PATH` as `claude-code-session-resume`
(see [installation](../../../docs/installation.md)); the examples below run it
from the checkout instead.

Colors are emitted only on a terminal, so `| less` and file redirects stay
clean (override with `--color always|never`, or honor `NO_COLOR`). Use `--list`
to print the history and exit without the interactive resume prompt.

```bash
# Sessions for the current project, newest last (interactive)
python3 harnesses/claude-code/scripts/claude-code-session-resume.py

# All projects, more entries, with edited files
python3 harnesses/claude-code/scripts/claude-code-session-resume.py --all -n 20 -v

# Just view, no prompt (pipe-friendly)
python3 harnesses/claude-code/scripts/claude-code-session-resume.py --list --all | less
```


`--claude-dir PATH` selects a separate Claude configuration directory;
otherwise the utility honors `CLAUDE_CONFIG_DIR` and then `~/.claude`. A store
you chose explicitly, by either of those two means, is passed to the resumed
child process so it cannot stray into another profile. The default store is
not, because `CLAUDE_CONFIG_DIR` also moves the `.claude.json` configuration
file, which lives beside `~/.claude` rather than inside it; exporting the
default session directory would point the child at a configuration path that
has never existed and start it on a blank profile. Cached index paths never
redirect reads into another profile. Sessions are ordered by transcript
file modification time, with the newest displayed last.

`--json` emits a machine-readable listing. Piped output never starts an
interactive session, even without `--list`. Counts must be positive. If the
recorded project directory is gone, use `--resume-cwd PATH` to choose its
replacement explicitly; the utility does not silently switch projects.

The one exception is the evidence Claude Code keeps itself. It files each
session in a folder named after the project directory, and `/resume` lists
that folder. Renaming a project and moving its sessions to the new folder
leaves the old path inside every transcript, so the utility lists a session
for the directory whose folder holds it and resumes it there, as `/resume`
does. If a rename during a session left the rest of its transcript under the
old name, only the part in the current directory's folder is listed, the
part `/resume` shows there. Without that folder evidence, the recorded path
stands.

Malformed or incomplete JSONL records produce warnings while other records
remain usable. Custom titles and all text blocks in a user prompt are shown;
injected metadata is omitted. Edited files require a successful tool result.
Commit extraction is best effort for recognized shell calls; quiet commits
may have only a summary. Distinct observed SHAs remain visible even when
subjects match, including commits later replaced by an amend or reset.

To run it from anywhere, install the `commands` component. It links the
script into `~/.local/bin` as `claude-code-session-resume`, matching the
name its own usage line prints:

```bash
python3 tools/install.py --harness claude-code --scope user \
  --component commands --apply
```

## claude-code-whats-new.py

Reports the Claude Code releases published since its last digest, tagging each
changelog entry with the parts of your configuration it touches. It answers
"does this update affect me", and — with `--topic` — "when did this land".

It is the utility behind the `whats-new` skill, which supplies the judgement
this script deliberately withholds. Run it directly when you want the raw
tagged digest.

```bash
# Everything since the last digest, then record that you have read it
python3 harnesses/claude-code/scripts/claude-code-whats-new.py
python3 harnesses/claude-code/scripts/claude-code-whats-new.py --commit

# A fixed window; --relevant-only drops entries matching nothing here
python3 harnesses/claude-code/scripts/claude-code-whats-new.py --releases 10
python3 harnesses/claude-code/scripts/claude-code-whats-new.py --months 1 --relevant-only

# Trace a feature, passing every name it has carried
python3 harnesses/claude-code/scripts/claude-code-whats-new.py \
    --topic 'auto[- ]mode' --topic 'auto[- ]accept'
```

**Sources.** The changelog comes from `~/.claude/cache/changelog.md`, which is
byte-identical to the published `CHANGELOG.md`. That cache is read but never
written, and it is trusted only when it already contains the running release;
otherwise the published changelog is fetched and mirrored under
`~/.cache/agent-toolbox/`, so the hours between a release and the cache
catching up cost one download rather than one per run. `--offline` forbids the
network and says when it is falling back to a stale cache. Changelog headings
carry no dates, so `--days` and `--months` need release dates from the npm
packument; every other window works without them.

**Correlation.** The digest prints an `## Environment` block — settings,
permission rules, hooks, plugins, MCP servers, statusline, skills, agents,
terminal, and platform — and tags each bullet with the signals it matched.
Permission rules are counted per tool (`173 allow (Bash 156, Read 14, ...;
whole-tool: WebSearch 1)`), never with their specifiers, so a reader can tell
whether any rule names a tool a release changed without opening the settings.
The whole-tool tally counts rules with no specifier, or `*` or `:*` alone,
because the changelog treats rules covering an entire tool apart from scoped
ones. The session line says
whether `DISABLE_TELEMETRY` or `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC`
opts out of telemetry, from the shell or a settings `env` block, because
several entries apply only when telemetry is off.
`[-]` marks an entry no signal matched, which includes genuinely new features,
so knobs and commands that did not exist are tagged unconditionally rather
than disappearing under `--relevant-only`. The `## Unmatched` line states how
many `[-]` entries the window holds, beside the withheld count and before the
first bullet, even when `--relevant-only` hides them; `--json` carries the
same number as `unmatched`. Environment variables contribute
their names only; values may hold credentials and are never printed. The two
telemetry opt-outs are the one exception read for a value, and only to decide
whether they are set.

The terminal is identified from the variables it sets for itself
(`KITTY_WINDOW_ID`, `WEZTERM_PANE`, `GHOSTTY_RESOURCES_DIR`, and so on),
falling back to `TERM` only when none is present. This is what Claude Code
itself does, and it survives a wrapper or profile that rewrites `TERM`; when
`TERM` does not name the detected terminal the digest says so, because that
mismatch is a configuration choice with consequences. `tmux` and `screen` are
tagged separately. Terminal entries are never filtered, since one entry
commonly names several terminals that share the kitty keyboard protocol.

**What it withholds.** Entries owned by another host or platform (`[VSCode]`
without an IDE extension installed, `[Claude Tag]`, `Windows:` off Windows)
are removed, and the count is always reported with the reason; `--no-filter`
keeps them. A window wider than `--max-releases` (default 25) is refused
rather than truncated, because silently dropping the middle of a window and
then advancing the baseline past it would lose those releases for good.

**State.** The baseline lives in
`~/.local/state/agent-toolbox/claude-code-whats-new.json` and holds the last
five entries, so an earlier digest can be re-read with `--since`. Only
`--commit` moves it, and only for a window report.

## claude-code-usage-pacing.py

Paces a session against the plan's 5-hour and weekly usage limits. The
`/usage-pacing` skill drives it; you rarely run it by hand. It applies three
fixed lines:

| Line | Window | What the session does |
|------|--------|-----------------------|
| 50% | 5-hour only | Paces itself: at most 3 sub-agents in parallel until the reset |
| 95% | 5-hour; weekly with 16h or more left | Pauses autonomous work, unless you tell it to keep going |
| 98% | weekly with less than 16h left | Pauses, as above |
| none | weekly with less than 2h left | Never pauses for the weekly window |
| release + 2 min | the one that paused | Resumes on its own |

A window releases its pause at its reset. A weekly pause can release
earlier, when the line rises above the usage. For example, a pause at 96%
with 20 hours left lifts 16 hours before the reset. A limit actually hit
(100%) still holds until the reset.

Only the main session paces. Sub-agents are never told about usage, and
the main session controls them by how many it starts and by stopping them
at a pause.

```bash
# Where both windows stand, the verdict, and the watchers to arm
python3 harnesses/claude-code/scripts/claude-code-usage-pacing.py status
```

`alarm` and `wake` are watchers. Each one runs as a background task and
exits once, printing one event (`PACE`, `PAUSE`, `STALE`, or `RESUME`) and
the exact command that re-arms it. Claude Code wakes the session when a
background task exits, and that is the whole resume mechanism. The wake is
armed from the start because a session already blocked by a limit cannot
arm anything. A limit hit outright, before the 95% reading arrives, is
covered the same way. What an event already reported travels in the re-arm
command's arguments.

**Idle sessions are not woken.** A watcher's exit costs the session a turn,
which is wasted when it has nothing to do. So the session marks itself
`idle` at the end of a turn that leaves nothing pending, and `busy` again
when work starts. While it is idle, `alarm` keeps PACE, PAUSE and STALE to
itself and `wake` keeps RESUME to itself, and both go on watching; once the
session is busy, an event that still holds is reported. The flag is one file
per session under `$XDG_STATE_HOME/agent-toolbox/usage-pacing/claude-code/`
(`~/.local/state` when unset), named by `CLAUDE_CODE_SESSION_ID`, which
background tasks inherit, and present only while the session is idle. So the
default is busy: a session that never marks itself idle, or stops mid-task
on its limit, is woken exactly as before. Flags that ended sessions leave
behind are removed after a week. `status` shows the session's flag.

A `UserPromptSubmit` hook marks the session busy whenever you write, so new
work is never taken for idle. Add it to `~/.claude/settings.json`:

```json
{
  "hooks": {
    "UserPromptSubmit": [
      {
        "hooks": [
          {
            "type": "command",
            "command": "~/.claude/scripts/claude-code-usage-pacing.py busy --hook"
          }
        ]
      }
    ]
  }
}
```

It reads the session from the hook's input. `idle` and `busy` never exit 2,
which from this hook would block your prompt; they exit 1, with the reason
on stderr, when there is no session id or the flag cannot be written.

**Data.** It reads the snapshot `statusline-usage.sh` writes (see
[settings](../settings/README.md)) and refreshes it through that script, so
it works with or without a status line. The script's 5-minute refresh limit
holds here too, so a reading can be up to five minutes old. The snapshot is
account-wide, as the limits are, so other sessions' usage counts. That
refresher must be installed (the `settings` component); the utility finds it
beside itself in the checkout, then at `~/.claude/statusline-usage.sh`, and
`CLAUDE_USAGE_REFRESH` overrides both.

**Subscription only.** A session on an API key, a gateway, a setup token,
`ANTHROPIC_PROFILE`, or a cloud backend has no plan windows. The utility
refuses it with exit status 2 and names the setting that gave it away,
following the precedence `statusline.sh` uses.

`--margin SECONDS` changes the two minutes after a reset; `--poll SECONDS`
changes the one-minute check interval. Linux is tested; the utility is
portable Python and uses no platform-specific calls.

## claude-memory-sync — Memory Portability

Syncs Claude Code memories between machines through a portable directory,
propagating edits **and deletions** in both directions.

### The Problem

Claude Code stores per-project memories at
`~/.claude/projects/<encoded-path>/memory/`, where `<encoded-path>` is the
directory a session was launched from with every character that is not a
letter or digit replaced by `-`:

```
/home/alice/projects/foo     →  -home-alice-projects-foo
/home/bob/projects/my_app.v2 →  -home-bob-projects-my-app-v2
```

A different home directory gives a different encoded path, so memories
accumulated on one machine are invisible on another, even for the same
project.

### The Portable Layout

`claude-memory-sync` maps each store to a machine-agnostic slug, the
project's path relative to `--projects-dir`:

```
Disk (machine-specific)              Portable (machine-agnostic)
~/.claude/projects/                  ~/.claude/memory-sync/
  -home-alice-projects-foo/            foo/
    memory/                              memory/
      MEMORY.md                            MEMORY.md
      user_role.md          ⇄              user_role.md
  -home-alice/                           .deleted/        (tombstones)
    memory/                          _global/
      feedback.md           ⇄          memory/
                                         feedback.md
```

Carry the portable directory between machines with anything: git, rsync,
Syncthing, Dropbox. Memories under the home directory itself (the global
scope) use the `_global` slug. Nested projects keep their hierarchy
(`org/sub-project`); discovery scans three levels under `--projects-dir` and
follows symlinked repos.

### Why Three-Way

Comparing only the disk and the portable copy cannot tell "deleted here"
from "added elsewhere", or "edited here" from "edited elsewhere". A two-way
tool therefore restores every deleted memory on the next sync, and the
last writer silently wins an edit race. `claude-memory-sync` keeps two more
records:

- **Base** (per machine, never shared): a copy of each file as this machine
  last synced it, under
  `$XDG_STATE_HOME/agent-toolbox/claude-memory/<key>/base/`, keyed by the
  portable directory so two portable directories never share a base. It is
  bound to the Claude and projects directories it was built against; see
  [One Base per Configuration](#one-base-per-configuration).
- **Tombstones** (shared): `<slug>/memory/.deleted/<file>` lists the SHA-256
  of each deleted version. One file per deleted memory, so two machines
  deleting different memories never touch the same file and git or
  Syncthing merge them cleanly.

| Disk | Base | Portable | Status | `apply` does |
|------|------|----------|--------|--------------|
| A | — | — | `NEW_LOCAL` | export |
| — | — | A | `NEW_REMOTE` | import |
| A′ | A | A | `LOCAL_EDIT` | export |
| A | A | A′ | `REMOTE_EDIT` | import (disk backed up) |
| — | A | A | `DELETED_LOCAL` | remove from portable, write tombstone |
| A | A | — | `DELETED_REMOTE` | delete from disk (backed up) |
| A | — | — + tombstone of A | `STALE_LOCAL` | delete from disk (backed up) |
| A′ | A | A″ | `MERGE` (MEMORY.md) | three-way index merge |
| A′ | A | A″ | `CONFLICT` (other files) | nothing until `resolve` |

Deleted on one side and edited on the other, content that differs with no
base to judge by, and a tombstoned name holding content this machine never
saw are also `CONFLICT`. A file this machine deleted and later re-created
exports normally.

`MEMORY.md` is merged entry by entry, keyed by each line's link target: an
entry added on either side is kept, one removed on one side and untouched
on the other stays removed, and one changed differently on both sides is a
conflict. Every overwrite and deletion is copied to `--backup-dir` first,
writes are atomic, and a lock keeps two mutating runs apart.

### Usage

Ask an agent to sync your memories by following
[the supervised procedure](../../../prompts/sync-memories.md). The utility
is deliberately not on `PATH`. A deletion or merge it applies reaches every
machine, and its output names files without their content. The agent reads
each affected memory before `apply`, and stops on a preview that looks like
an accident, such as a whole project read as deleted. Afterwards it checks
the backups and tombstones and reports which memories were removed and
merged. Install the `scripts` component so the agent finds the utility at
`~/.claude/scripts/claude-memory-sync.py`.

These are the subcommands the agent runs:

```bash
sync=~/.claude/scripts/claude-memory-sync.py
python3 "$sync" status    # read-only; exit 2 when work is pending
python3 "$sync" apply     # all but CONFLICT / ALIASED / MISSING / LINK_CONFLICT
python3 "$sync" resolve --keep local  foo/memory/user_role.md
python3 "$sync" resolve --keep remote foo/memory/user_role.md
```

With git as the carrier, pull before `apply` so remote tombstones are
present, and commit afterwards, including the `.deleted/` directories:

```bash
git -C ~/.claude/memory-sync pull
python3 "$sync" apply
git -C ~/.claude/memory-sync add -A && git -C ~/.claude/memory-sync commit -m "Sync memories"
```

| Flag | Env var | Default |
|------|---------|---------|
| `--dir` | `CLAUDE_MEMORY_DIR` | `~/.claude/memory-sync` (must exist) |
| `--projects-dir` | `CLAUDE_PROJECTS_DIR` | `~/projects` |
| `--claude-dir` | `CLAUDE_DIR`, then `CLAUDE_CONFIG_DIR` | `~/.claude` |
| `--state-dir` | `XDG_STATE_HOME` | `~/.local/state/agent-toolbox/claude-memory` |
| `--backup-dir` | — | `<state-dir>/<key>/backups` |
| `--allow PREFIX` | — | sync only slugs equal to or nested under PREFIX |
| `--skip PREFIX` | — | never sync those slugs; subtracts inside `--allow` |

A prefix matches whole path segments: `--skip red` excludes `red` and
`red/x`, not `redhat`. `_global` is always synced.

### Migrating From Another Tool

A first run has no base, so a memory you deleted locally before switching
looks like `NEW_REMOTE` and would be re-imported. If the previous tool
recorded checksums of what it last synced, seed the base from them first:

```bash
printf 'foo/memory/old.md\t<sha256>\n' | python3 "$sync" adopt
```

A line is adopted when the portable or disk copy has that checksum;
`status` then reports the deletion as `DELETED_LOCAL`.

### Symlinked Projects

A project reached through a symlink gets one memory directory per launch
path. `status` reports such a project as `ALIASED` and `apply` leaves it
alone, because syncing two live copies would undo deletions made in either.
`claude-memory-sync link-aliases` merges them into the conventional
directory and replaces the others with symlinks to it; it refuses, listing
the files, when anything other than `MEMORY.md` differs.

### Shared Memory Directories

Several projects can share one memory directory. A workspace directory
holding related repos is the usual case: each repo's memory directory is a
symlink to the workspace's own, so a session started in any of them reads
and writes the same memories.

```
~/.claude/projects/
  -home-alice-projects-ws/memory/           the shared directory
  -home-alice-projects-ws-app/memory    →   ../-home-alice-projects-ws/memory
  -home-alice-projects-ws-web/memory    →   ../-home-alice-projects-ws/memory
```

Synced per project, the shared directory would be exported once for every
link, and another machine would get that many separate copies that drift
apart. Instead it is synced once, under the slug of the directory that owns
it (`ws`), which need not be a git repo; discovery finds it through the
links. Each link is recorded as a file, `ws/app/memory.link`, that holds the
owner's slug. The links are classified like files, against the portable
directory and this machine's base:

| Here | Recorded | Status | `apply` does |
|------|----------|--------|--------------|
| link to `ws` | — | `NEW_LINK` | record it (`RECORDED`) |
| — or a dir | `ws` | `REMOTE_LINK` | create the symlink (`LINKED`) |
| link to `ws` | `ws` | `OK` | nothing |
| anything else | | `LINK_CONFLICT` | nothing until settled by hand |

Recording a link retires the project's own portable copies, which are backed
up. When the shared directory lacks one of them, it was dropped when the
stores were joined, so it is tombstoned in the shared store: a copy on
another machine is removed, or reported as a conflict when it was edited
there, rather than carried back. Recording is refused while those copies
hold changes this machine has not synced; settle each with `resolve`, where
`--keep remote` brings the change into the shared directory.

Creating a link where the project still has a directory of its own folds the
directory in first, with the same three-way rules: a file unchanged since
this machine last synced it stays behind, since the shared store already
holds what the machines agreed on; a changed or never-synced file is carried
over, and `MEMORY.md` is merged; a file whose shared copy differs is a
`LINK_CONFLICT`. Every file replaced or removed is backed up, and the same
`apply` exports what the fold carried over.

A link to a directory that belongs to no project, a link removed on one
machine but still recorded, or a link recorded to a different project is a
`LINK_CONFLICT`: restore the link, or delete the `memory.link` file to give
the project a store of its own again.

### Missing Memory Directories

A project whose memory directory has disappeared from disk, while files
this machine synced from it remain in the portable directory, is reported
as `MISSING`, and `apply` leaves the whole project alone. Read file by file,
every memory in it would be `DELETED_LOCAL`, and the tombstones would delete
it on every machine. A vanished directory is far more often a moved
checkout or a cleaned-up `~/.claude/projects` than a decision to delete
everything in it.

Put the directory back when it was moved or removed by mistake. Otherwise
settle the files with `resolve`: `--keep local` deletes a file everywhere,
and `--keep remote` restores it. Restoring recreates the directory, which
would expose any file left out as a deletion, so `--keep remote` refuses
unless it names every remaining file; delete the unwanted ones first.

### One Base per Configuration

The base describes one disk side: a Claude configuration directory and a
projects directory. The first run that changes anything records both, and a
later run with a different `--claude-dir` or `--projects-dir` is refused
rather than compared. Compared, every memory synced from the first
directory and absent from the second would read as deleted and be
tombstoned on every machine. The `MISSING` guard cannot catch that when the
second directory exists, as another configuration does. A store from before
this check is bound by its next run that changes anything.

To sync a second configuration into the same portable directory, give it
its own base:

```bash
python3 "$sync" status --claude-dir ~/.claude-work \
  --state-dir ~/.local/state/agent-toolbox/claude-memory-work
```

When the memories themselves moved, for instance with `~/.claude` relocated
whole, bind the base to the new location. `rebind` accepts only directories
that exist:

```bash
python3 "$sync" rebind --claude-dir /new/location/of/claude
```

---

## Reference: Claude Code Memory Layout

This section documents how Claude Code organizes data on disk. Understanding this layout is useful for building tools that interact with Claude Code's data, beyond what these scripts cover.

### Directory Structure

```
~/.claude/
├── settings.json                   # global settings, hooks, permissions
├── sessions/                       # session index
│   └── <numeric-id>.json           # pid, sessionId, cwd, startedAt
└── projects/
    └── <encoded-path>/
        ├── <uuid>.jsonl             # session transcripts
        ├── <uuid>/                  # session working data
        └── memory/
            ├── MEMORY.md            # memory index (loaded into context)
            └── *.md                 # individual memory files
```

### Path Encoding

The encoded path is computed as:

```bash
printf '%s' "$absolute_path" | tr -c 'A-Za-z0-9' '-'
# /home/alice/projects/my_app.v2 → -home-alice-projects-my-app-v2
```

**The encoding is lossy in reverse.** Every non-alphanumeric character maps to `-`. Given `-home-alice-projects-my-app`, you can't tell if the project is `my-app`, `my_app`, `my.app` or `my/app` without checking the actual filesystem. This is why `claude-memory-sync` discovers projects by scanning git repos on disk (forward direction) rather than trying to decode existing Claude paths (reverse direction).

### Memory File Format

Individual memory files use YAML frontmatter:

```markdown
---
name: short-kebab-slug
description: One-line summary used for relevance matching
metadata:
  type: user|feedback|project|reference
---

Memory content in markdown. Can reference other memories with [[name]].
```

`MEMORY.md` is a plain index file (no frontmatter) loaded into every conversation. It contains one-line pointers to individual memory files.

### Session Transcripts

`.jsonl` files contain one JSON object per line. Most lines include a `cwd` field with the absolute project path. Other path references appear in tool call content (file paths, command output) — these are conversation history, not structural data.

The `sessions/<id>.json` index links sessions to projects via the `cwd` field, but most sessions are found through the project directory's `.jsonl` files directly.

