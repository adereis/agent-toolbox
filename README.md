# Agent Toolbox

Reusable tools, prompts, instructions, skills, and hooks for coding agents.
Shared components live alongside explicit integrations for individual
harnesses; each component documents where it works.

## Statusline: context, cost and quota under every prompt

The statusline is one design rendered by every harness's own status-line
hook: a two-row columnar display, dim headers over colored values. The
Claude Code line shows the workspace and branch, the active model and
effort, context fill, session cost, the 5-hour and weekly quota windows
plus a column per model, the billing profile and memory; Antigravity and
Codex adapt the same columns to their payloads. Context and quota cells
run green below 50% used, yellow through 79% and red from 80%, so one
glance says how much room the session has.

```
mode   workspace            branch   model    effort   context   limit   cost    ↻14:30   week   model-B   profile   memory
[NOR]  ~/projects/demo-app  main*    model-A  high     23%       400k    $1.23   42%      40%    17%       example   312.5 MB
```

That is Claude Code's line; the values are fictitious, and the `↻14:30`
header is the local time the 5-hour window resets at. Each harness gets
the line from the component built for its own payload:

- **Claude Code**: `statusline.sh`
  ([settings](harnesses/claude-code/settings/README.md)), with
  `statusline-usage.sh` beside it feeding the per-model weekly columns
  from the same endpoint `/usage` reads. The
  [statusline plugin](harnesses/claude-code/plugins/statusline/README.md)
  draws the agent panel — the subagents below the prompt — in the same
  columns, as a mod.
- **Antigravity (`agy`)**: `statusline.sh`
  ([settings](harnesses/agy/settings/README.md)), modeled on Claude
  Code's; the quota buckets arrive in the status-line payload itself, so
  there is no sidecar, and the agent rows are agy's own.
- **Codex**: the native terminal
  [status line](harnesses/codex/README.md#native-terminal-status-line),
  rendered through a local MCP provider (Codex 0.174.0 or later), and the
  [tmux launcher](harnesses/codex/README.md#tmux-status-display)'s
  two-row status area beneath the pane.

Claude Code's and Antigravity's scripts install with the `settings`
component and are then registered in the harness's own settings file,
with the exact snippet on each settings page above. Codex's native
status line is not installed: `~/.codex/config.toml` names the provider
script in the checkout. The tmux launcher installs with the `scripts`
component. The Codex page carries both snippets. The agent panel rows
install as the `statusline` plugin
(`claude plugin install statusline@agent-toolbox`).

## Convene: other models as reviewers, rooms and delegates

[Convene](harnesses/claude-code/plugins/convene/README.md) is a Claude Code
plugin that asks another model's own CLI session a question, delegates a
task to it as a branch, or runs several **independent** sessions on the
same brief, and brings back what each wrote, with a receipt for what
actually ran.
Seats are native CLIs (`claude -p`, `codex exec`, `agy`) with a declared persona,
model, tool set and context, under the strongest isolation tier the machine has; the agent running convene is the operator
that writes the brief, reads the board and synthesizes.

```
/convene:panel HEAD~3..HEAD seat=codex/terra seat=claude/opus --persona sec-urity
```

That convenes a security reviewer on Codex and a skeptic on Claude over the
last three commits, each in its own process with no MCP servers, no project
instruction files and no operator memory (the panel template's `blind`
context; `project` and `full` give a seat more when the caller wants it),
then reports the findings with the
served model, the isolation tier and every warning per seat. Seats run on
Claude Code, Codex or Antigravity, and the operator can be Claude Code or
Codex. On Linux with
bubblewrap the seats are jailed at the OS level; elsewhere they get a private
home and the receipt says so. It installs through Claude Code's own plugin
commands, not through `tools/install.py`:

```bash
claude plugin marketplace add /path/to/agent-toolbox
claude plugin install convene@agent-toolbox
# Codex reaches the same engine through the installer instead:
python3 tools/install.py --harness codex --scope user --component skills --component commands --apply
```

Three kinds ship: the one-round **panel**; the **room**, where seats
discuss a feature over rounds on a shared board, one seat drafts it in its
own clone, and the room critiques and revises the patch; and the
**fanout**, where N seats implement the same brief blind in their own
clones and the attempts are judged sealed under letters, by the operator
or by a judge seat that sees nothing else, before anyone learns who wrote
what.

For a single question there is the **ask**. Say "ask this to codex sol" in
any Claude Code or Codex session, and the session runs `convene ask
codex/sol --context blind "..."` the way it would start a subagent, choosing
how much of its own setup the seat carries. The answer comes back
with its receipt, and `convene ask --to RUN "..."` follows up on the same
session. `convene ask codex/sol --clone ...` delegates a task instead: the
seat commits in its own clone and its commits come back as the branch
`convene/RUN`, as a subagent's do from a worktree. Every run is read
attributed, by seat and served model, except a fanout, whose attempts are
judged before anyone learns whose they are.

## Available components

| Component | Harness | Documentation |
|-----------|---------|---------------|
| Two-row columnar statusline: context, cost and quota under the prompt | Claude Code, Codex, Antigravity (`agy`) | [Claude Code](harnesses/claude-code/settings/README.md), [Codex](harnesses/codex/README.md#native-terminal-status-line), [Antigravity](harnesses/agy/settings/README.md) |
| Agent panel rows as aligned columns (a mod) | Claude Code plugin | [statusline plugin](harnesses/claude-code/plugins/statusline/README.md) |
| Convene: asks and delegated tasks to other models, multi-seat review panels, design rooms and sealed fanouts, with isolation tiers and receipts | Claude Code plugin; Codex skill and command; seats on Claude Code, Codex and Antigravity | [Convene](harnesses/claude-code/plugins/convene/README.md), [from Codex](harnesses/codex/README.md#convene-from-codex) |
| Session history and resume | Claude Code | [Utilities](harnesses/claude-code/scripts/README.md) |
| Session history and resume | Codex | [Codex integration](harnesses/codex/README.md) |
| Subscription and API authentication profiles | Codex | [Authentication profiles](harnesses/codex/README.md#authentication-profiles) |
| Personal context, compaction, and Vim preferences | Codex; bootstrap reference | [Configuration template](examples/codex/README.md) |
| Keyring-backed API key wrapper | Codex | [Store the key in the keyring](harnesses/codex/README.md#store-the-key-in-the-keyring) |
| Tmux launcher with backend and status display | Codex | [Tmux status display](harnesses/codex/README.md#tmux-status-display) |
| Three-way memory sync across machines, run by an agent | Claude Code | [Utilities](harnesses/claude-code/scripts/README.md#claude-memory-sync--memory-portability), [supervised run](prompts/sync-memories.md) |
| Release digest against local configuration | Claude Code | [Utilities](harnesses/claude-code/scripts/README.md#claude-code-whats-newpy) |
| Release digest against local configuration | Codex | [Release digest](harnesses/codex/README.md#release-digest) |
| Release digest against local configuration | Antigravity (`agy`) | [Antigravity integration](harnesses/agy/README.md#release-digest-agy-whats-newpy) |
| Hooks | Claude Code | [Hooks](harnesses/claude-code/hooks/README.md) |
| Usage pacing: advise at 50% of the 5-hour limit, pause near a limit, resume after the reset | Claude Code, Antigravity (`agy`), Codex CLI on a subscription | [Claude Code](harnesses/claude-code/scripts/README.md#claude-code-usage-pacingpy), [Antigravity](harnesses/agy/README.md#usage-pacing-agy-usage-pacingpy), [Codex CLI](harnesses/codex/README.md#usage-pacing) |
| Teaching skill | Claude Code, Codex, Antigravity | [Shared workflow](skills/teach/SKILL.md) |
| Release digest skill | Claude Code, Codex, Antigravity | [Shared workflow](skills/whats-new/SKILL.md) |
| Baseline adoption, review, and browser verification prompts | Any harness accepting text prompts | [Prompts](prompts/README.md) |
| Optional instruction modules | Any harness accepting instruction files | [Instructions](instructions/README.md) |
| Hook reference examples | Claude Code payloads; not deployed | [Examples](examples/claude-code/hooks/README.md) |
| Agent configuration examples | Claude Code | [Agents](harnesses/claude-code/agents/README.md) |

## Installation

In Claude Code, run `/agent-toolbox-sync` from a checkout: it wraps the
installer, picks a scope with you, and updates the plugins in the
marketplace manifest. Prefer it to a bare `git pull`, because installed
components are symlinks that follow the checkout immediately while a plugin
is a copy that is replaced only when its declared version changes.

Everywhere else, choose a harness and scope, then preview the selected
components:

```bash
git clone https://github.com/adereis/agent-toolbox.git
cd agent-toolbox
python3 tools/install.py --harness codex --scope user \
  --component skills --component scripts --component commands
```

Add `--apply` to create the links. Existing conflicting files are preserved.
See [installation](docs/installation.md) for scope, components, configuration,
and removal.

That selection is a starting point rather than everything available.
`instructions` and `prompts` are not in it, so
[the policy modules](instructions/README.md) and
[the task prompts](prompts/README.md) need naming explicitly; both are inert
once installed and cost nothing until something reads them.

Scope is worth a moment's thought, because components differ in what they
cost when unused. An installed skill, and a plugin, advertise themselves to
every session at the scope you chose, while prompts, instruction modules and
scripts stay silent until invoked. See
[what a component costs a session](docs/installation.md#what-a-component-costs-a-session)
before installing a rarely-used workflow at user scope.

`scripts` links every harness utility where a skill can reach it by path.
`commands` puts the ones you run yourself on your `PATH` in `~/.local/bin`,
without the file extension, so the session browser is typed as
`codex-code-session-resume` rather than as a path. Session utilities run
from a terminal; `--list` and `--json` only inspect history.

## Using this repository with an agent

Most people install and operate these components through a coding agent
rather than by hand. Point the agent at this repository and describe the
outcome you want; it reads the component table above, runs the installer,
and follows the README for the harness it selected.

Components are written for that workflow. When a component cannot run on
your platform it exits with the command that works there instead of failing
quietly, so the agent can finish the task without a round trip through you.
Supported platforms are stated with each component; Linux is tested, and
macOS support varies by component.

## Repository layout

```text
agent-toolbox/
├── skills/               # Shared workflows
├── prompts/              # Optional task prompts
├── instructions/         # Opt-in policy modules
├── tools/                # Installer and common utility code
├── harnesses/
│   ├── agy/              # Antigravity settings, scripts, and skills
│   ├── claude-code/      # Claude wrappers, hooks, settings, utilities, plugins
│   └── codex/            # Codex profiles, wrappers, and session utility
├── examples/             # Reference implementations, excluded from install
├── .claude-plugin/       # Marketplace manifest: the checkout is a local plugin marketplace
├── docs/                 # Installation and migration
├── tests/                # Automated and live integration checks
├── AGENTS.md             # Repository development conventions
├── CLAUDE.md             # Claude entry point to those conventions
└── README.md             # Catalog and installation
```

## Migration from Claude Code Extensions

The GitHub repository was renamed from `claude-code-extensions` to
[`agent-toolbox`](https://github.com/adereis/agent-toolbox), retaining its
history. The `claude-code-baseline` tag marks
the collection before this migration. Source directories formerly at the
repository root now live under `harnesses/claude-code/`; update any links or
scripts that refer to checkout paths. Installed `~/.claude/` paths are
unchanged by this source reorganization. Follow the
[migration notes](docs/migration.md) to remove retired installations and
update session utility links.

## Related

- [mcp-servers](https://github.com/adereis/mcp-servers): reusable MCP servers.
- [claude-sandbox](https://github.com/adereis/claude-sandbox): a containerized
  Claude Code environment.

## License

MIT
