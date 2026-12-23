# Agent Toolbox development

This repository distributes reusable tools, prompts, instructions, skills,
and harness integrations. Explain significant design choices before editing,
implement the agreed scope, and document usage with the change.

This file covers developing the repository. A harness loads it before
anything else, so it is also the first thing an agent reads here, and it
answers how to change these components rather than what they are or who
runs them. Read [README.md](README.md) for that: what the project is, the
catalog of components, which harness each supports, and how a user installs
them. Answer a question about the project from the README, and install or
operate components by following it; use the conventions below when editing
the repository itself.

## Layout and ownership

- `harnesses/<name>/` owns harness-specific configuration, hooks, agent
  definitions, packaging, and utilities that read that harness's state.
- Shared workflows belong in `skills/`, standalone prompts in `prompts/`,
  reusable policy modules in `instructions/`, and common programs in `tools/`
  when those components are introduced. Create directories for real content.
- Keep one authoritative source for shared content. Harness entry points
  should reference or package it rather than maintain independent copies.
- A harness entry point that links shared text keeps a committed
  `references/workflow.md` symlink beside it, so the link resolves in an
  uninstalled checkout as well as in an installation. An agent often reads
  the skill from the checkout before anything is installed.
- Codex skips a symlinked `SKILL.md`, so every Codex skill installs as a
  directory link around a regular `SKILL.md`; `tests/test_installer.py`
  holds the Codex catalog to that shape.
- Root `AGENTS.md` governs development here. Distributed instruction modules
  are opt-in content, not automatically active repository policy.
- README files document usage and installation. This file documents developer
  conventions. Keep `CLAUDE.md` as the entry point to this file.

## Documentation

A change is not done until the docs that describe it say what the code
now does, in the same commit. Documentation drifts one enumeration at a
time — a new key missing from a list that still reads as complete — and
each drift survives until a reader acts on what is no longer true. When
behavior changes:

- update the docs that name the changed behavior, the component's own
  README and skill foremost, in the same commit as the code;
- update an enumeration where one exists — a flag list, a plan-field
  table, the keys a config file accepts, the trees a tier binds — not
  just the prose around it;
- add a row to the root README's component table for a new component or
  an existing one gaining a harness, and a line to its layout tree for a
  new directory;
- keep a CLI's `--help` and the README documenting it in agreement: the
  same verbs, flags and exit codes.

## Compatibility

Share task instructions where behavior is portable. Keep event payloads,
permission decisions, agent delegation, discovery paths, and state formats
inside the harness integration that understands them. Document supported
combinations and limitations; do not claim equivalent enforcement from a
prompt and a hook.

Reference examples must remain outside deployable component directories.
Installation must preserve unrelated local configuration and distinguish
project scope from user scope. Keep machine-specific MCP launchers, secrets,
session histories, and memory data outside this repository.

The installer handles only unambiguous linking. Work that requires judgment,
such as merging shared policy into a user's instruction file, belongs in a
prompt that reports what it changed, not in installer logic. Prefer a prompt
over a skill for a workflow that runs rarely and rewrites the user's own
configuration: a skill costs context in every session that can discover it,
while a prompt costs nothing until it is invoked by name.

Codex authentication profiles live in `harnesses/codex/profiles/` and install
at the user `CODEX_HOME`; other Codex components retain their `.agents`
destinations. Preflight and roll back a mixed installation across all roots.
Profile files contain provider and authentication settings only; keep
credentials and machine-specific defaults in the user's configuration.

The Codex tmux launcher composes the authentication profiles and existing
keyring helper. Acquire API keys inside the pane, after the private server
starts; never put credentials in its environment, commands, or runtime
metadata. Its telemetry module lives under `harnesses/codex/` and follows
open process descriptors, not the newest session file. Keep unknown or
ambiguous telemetry visibly unavailable. Per-response cost estimates use
the dated price table beside that module; update its source/date and cost
tests when pricing rules change.

The Codex release digest reads configuration files without exposing arbitrary
values. Keep credentials, hook commands, MCP arguments, and provider endpoints
out of its fingerprint. State is isolated by Codex home, project, and profile;
serialize baseline writes and never regress a recorded release. Only complete
public release archives may replace the cache. Shared release-window, terminal,
and baseline primitives stay in `tools/_whats_new.py`.

The Codex digest skill delegates release interpretation to a fresh Luna
subagent at high effort. The parent supplies the complete report and exact
utility arguments, checks the claims, and owns the baseline. Keep the
reader procedure next to the Codex entry point and the shared relevance
rules in `skills/whats-new/`; install the Codex skill as a directory link
so its regular `SKILL.md` is discoverable. The utility's skill inventory
must follow the same entry-point rule as native discovery.

The Codex usage-pacing skill reads the active thread's local app-server
daemon and shares quota arithmetic through `tools/_usage_pacing.py`.
The user service is scoped to Codex home and thread UUID. Its runtime
reading carries the systemd invocation ID so a queued wake from a stopped
service cannot restart work after a new arm. Keep credentials and account
identity out of unit arguments, runtime state, logs, and wake messages.

The shared watcher loops honour a per-session idle flag (`IdleFlag` in
`tools/_usage_pacing.py`): one file per harness and session, present only
while the session said it is idle, so absence is busy and a session that
never marks itself or dies mid-task is woken as before. The alarm holds an
event while idle and reports it once busy if it still holds. A wake that
reaches its release while idle waits for the next pause. Claude Code keys
its flag by `CLAUDE_CODE_SESSION_ID`. Codex keys its flag by
resolved Codex home and thread UUID, passes the state home to its systemd
worker, and checks the flag before queueing RESUME. Both support clearing
their flag from `UserPromptSubmit` hook JSON. The hook commands must never
exit 2, which blocks the prompt. Antigravity keys its flag by
`ANTIGRAVITY_CONVERSATION_ID` and clears it from `PreInvocation` hook JSON
only when `invocationNum` is `0` (emitting `{}` on stdout), so a turn's
final reply after running `idle` does not undo the flag.

## Convene plugin

`harnesses/claude-code/plugins/convene/` is a Claude Code plugin and the
plugin root is its own world: an installed plugin is a copy of that
directory, so nothing inside it may import or link outside it. The engine
under `engine/convene/` is stdlib-only Python 3.11+, entered through
`bin/convene`, and commands reach it through `${CLAUDE_PLUGIN_ROOT}`.

One harness protocol (`harnesses/__init__.py`) owns every argv, private
home, session lookup and receipt; do not add a second argv builder for a
CLI that already has one. Isolation tiers must attest what they enforced
and the receipt carries the attestation. The tier is not a setting: a
seat takes the strongest tier available for its harness, resolved at
prepare time and frozen (only `convene doctor --live` asks for another,
through `freeze(tier=...)`), and tests narrow the tiers a machine
"has" with `Sandbox.tier`. A run never claims more than it enforced, so
a harness with no relocatable home (agy) that falls back to `none` takes
only `context = "full"`.

The one choice is trust. `trusted = true` on a seat, the plan or the
user's config runs the seat under `none` on purpose, as the operator's
own subagent runs. Its receipt records that as an `access` fact
(`gave: trusted`), never the `no isolation` warning, which stays for a
seat that landed on `none` without asking. A trusted agy seat widens an
inherited context to `full` and records the widening; one that names a
narrower context is refused. `dirs` gives a trusted seat real
directories to work in, through each harness's own flag. A fanout
refuses trusted seats, because only the jail keeps attempts apart and
the judge blind. On `none`, a harness that declares `bus_names` gets the
operator's own session bus, recorded as unfiltered; J3 governs the jail
alone. A run's records live under `$XDG_STATE_HOME/agent-toolbox/convene`
and are what a backup should keep. Its environment, the seats' workspaces,
clones and private homes, lives under `$XDG_CACHE_HOME/agent-toolbox/convene`
at the path the frozen plan names, below a `CACHEDIR.TAG` so backups can
skip it: it is large, holds a staged login during a turn, and is what
`prune` removes. Neither is inside the project, and credentials never enter
a record. Only `runs.py` names the `work/` and `homes/` directories; every
caller asks it for a seat's paths, and every verb that plays a turn or
promotes a round first calls `runs.require_environment`, because a cleared
cache would otherwise resume nothing or file a seat's work as unmade. A run
is finished exactly where `run` stops it, and `prune` refuses any other run
unless forced; keep that rule in `round._unfinished` alone, which status,
prune and the `runs` listing all read. Nothing prunes on its own: a
finished run can still be extended.

The jail is an allow-list all the way down, and the root is no exception.
It binds a fixed set of system trees read-only at their own paths (`/usr`,
`/etc`, and `/opt`, `/var/lib`, `/sys`, `/nix`, `/snap` where present) and
nothing else, so the operator's home, network shares and removable media
never exist inside and no mount table is read. Do not reintroduce a
deny-list of filesystem types or a whole-root bind: every earlier repair
to the root (enumerating `/` around a stale share, probing before each
launch, re-reading the table after the probe) was a consequence of that
shape, and inverting it removed the class. A CLI that needs a tree outside
the list fails loudly at launch; add the tree to the list, do not bind `/`.

The seat runs in its own pid, ipc, uts and cgroup namespaces with bwrap's
minimal `/dev`, and `/run/user/<uid>` is never bound: the session bus there
lets `systemd --user` start a process outside any sandbox, which is a full
escape for a seat with a shell. A harness that must reach a bus name
declares it in `bus_names`; the jail runs `xdg-dbus-proxy` filtered to
those names, binds only the proxy's socket, ties the proxy's lifetime to
the jail through `--sync-fd`, and the receipt records the proxied names
as a fact of the launch. Without the proxy the enforced tier is
unavailable to that harness rather than quietly less enforced.

The jail's invariants, each asserted by the test of the same label in
`tests/test_convene_isolation.py` (`JailInvariantTests`):

- **J1 root.** The root is the allow-list of system trees, read-only.
  `/` is never bound whole and no mount table is read.
- **J2 home.** `$HOME`, `/tmp` and `/var/tmp` are size-capped tmpfs. The
  private harness home, launcher, credentials and workspace are bound
  back after them, and the writable workspace is the last bind. Under
  `context = "full"` the private home is the upper layer of an overlay
  whose lower layer is the operator's harness home, so the operator's
  home is never written; a rotating credential in it is masked, and
  each link out of it is bound read-only at its own path.
- **J3 bus.** `/run/user/<uid>` is never bound from the host. A declared
  bus name arrives only through `xdg-dbus-proxy --filter`, whose socket
  lives exactly as long as the jail through `--sync-fd`.
- **J4 process.** The seat has its own pid, ipc, uts and cgroup
  namespaces, dies with its parent, and gets bwrap's minimal `/dev`,
  never the host's.
- **J5 receipt.** The receipt names the root, the namespaces and any
  proxied bus this launch used.
- **J6 refusal.** A jail that cannot be built as specified is refused by
  name (a missing required tree, a missing proxy), never built weaker.
- **J7 repository.** A `repo` seat gets the checkout read-only at its own
  path, and with it the git directories that lie outside it: a linked
  worktree's `.git` is a file pointing into the main checkout's `.git`,
  which is bound read-only while that checkout's files stay absent. The
  git state that belongs to the repository's other checkouts
  (`workspace.other_checkouts`) is emptied by an allow-list of what git
  shares, so a new file git keeps per checkout is hidden by default. What
  is hidden from the seat (`hide`, and under `blind` whatever git ignores)
  is masked after those binds, and the receipt lists it.

quirework's `providers/blind.py` is the same jail. A change to one of
these invariants belongs in both, even while the code stays duplicated.
quirework has no `full` context, so J2's overlay clause has no
counterpart there, and J7 has not been carried to it. It holds its seats
to the same trust model as the next paragraph sets out: behaviour after a
turn is a warning, the session bus is a fact of the launch, and the web is
closed only where an independent opinion needs it, as for its blind
readers. A change to that model belongs in both as well.

Seats are trusted as much as the operator's own session. Isolation exists
for two reasons only: to keep an opinion independent of the caller's
hypotheses, and to keep a seat focused on its scope. It is not a defence
against the seat. So a turn fails only when its record is unreliable (the
wrong model served, no unique session or transcript, no completed result,
an empty answer, a resume that landed elsewhere, or delegation to a model
the receipt cannot name). Whatever else a seat did, such as using a tool
it was not given or reaching past its scope, is a warning on an answer
that is kept. A refusal before the turn, which costs no model call, may
stay. A receipt's warnings are reserved for what changes how its answer
is read; what the caller chose to give the seat is recorded under
`access` as a fact and printed as a `gave:` line, never as a warning.

How much of the operator's world a seat carries is the caller's choice on
every run, so `context` (`blind`, `project`, `full`, in `CONTEXTS` and
`DOORS` in `harnesses/__init__.py`) is required in every plan and on
every new ask, and a config file that sets it is refused. A default
would decide for the caller whether an opinion is independent. Each
context must be real in every harness, not a flag over an empty home:
`project` and `full` start the seat in the repository so the harness
finds its instruction files natively (`round.starting_point`), with the
seat's own directory passed beside it (`Place`, `--add-dir`, a writable
root for Codex) and named in the prompt; `full` overlays the operator's
harness home (J2). The private-home tier has no overlay and refuses
`full`, and a fanout's judge never takes it. Web and images are switches
beside the context, and `*_args` and `env` stay the escape hatch for
what has no name. Do not reintroduce grants.

A blind seat does not see what git ignores, because an ignored scratch
folder is where the caller's own earlier verdicts lie. That is a default
of the context and not a separate setting to remember; `ignored` is its
override. `workspace.withheld` is the one place that decides what a seat's
view leaves out. It reads the tree at each launch, since a scratch folder
can appear after prepare, and once at prepare, where a brief naming a
hidden path and a tree too large to mask are refused. A tier that cannot
hide refuses `hide` rather than recording a promise.

A phase's `materials` wait under `held/` in the run's environment, outside
every workspace, and `round.release` copies them in when the phase opens.
The jail is what keeps a later stage from a seat, so every other tier's
receipt says the staging is advisory, and `prepare` refuses a later file
the seat could read sooner: in its repository, in git history
(`workspace.in_history`) or in what the jail binds (`Enforced.shows`,
which must follow every bind `wrap` adds). Which materials a seat opened is
read from its tool calls (`Harness.file_access`, matched in
`staging.opened`), never from file access times, which a backup or an
indexer also moves. A Codex model that runs commands through its code tool
names them only in the native rollout, so its adapter reads that as well.

Codex turns tools on by default between releases, and some arrive with the
account rather than from any file. Every Codex seat, whatever its tool
set, turns off the account's connected apps and plugins (unless its
context is `full`), image generation (unless `images` is on), and
sub-agents. Multi-agent v2 ignores
`features.multi_agent=false`, so the seat's session is limited to one
thread. A switch closed in `harnesses/codex.py` is also reserved there
against raw args, because a seat's args come last and the last value of a
key wins. It is also probed by the doctor. A feature's probe reads
`codex features list` with the setting applied, because Codex type-checks
a feature's value whether or not the feature exists.

A harness whose stream does not name what it loaded proves it in
`preflight`, which runs inside the seat's own wrapper before the turn.
Codex's asks its app server for the seat's MCP inventory. Each also reads
what the account has left from the same exchange (`quota_left`), which
`min_quota` is held against in `quota.below`; a check that would need a
model call or a second login does not belong there. Below
`context = "full"`, any server refuses the turn, and so does an inventory that cannot be read.
The app-server protocol is experimental. When a release breaks the reader,
fix the reader; never let the seat run unchecked. The app server cannot
ignore `config.toml` as the seat does, so an unjailed seat that ignores it
is inventoried against a view of its home without that file.

A `clone` seat gets a private `git clone --local` of the operator's
repository, not a linked worktree, with its origin removed and the
operator's git identity (the generic one when the repository's config
names none, which the result says). Linked worktrees share the operator's
`.git`: the jail had to bind its object store read-only, so no seat could
commit, and on private-home one seat's `git log --all` showed every other
seat's commits. A seat's repository lives wholly inside its workspace; do
not go back to binding the operator's `.git` to give a seat one.

A clone seat's commits come back the way a subagent's worktree branch
does, through `landing.py` alone. Promotion records them as a bundle
beside the seat's receipt (a record, so it survives `prune`), and every
run but a fanout lands every round as `convene/<run>` or
`convene/<run>/<seat>` in the operator's repository. Landing unbundles
(never `fetch`, whose `FETCH_HEAD` concurrent runs would share), and
moves a branch only with a conditional `update-ref` while it still holds
the run's last landing and no worktree has it checked out. It never
merges, checks out or pushes. A fanout never lands by itself: a
branch named after a seat is the identity key, and a judge with
`scope = "repo"` would find it; `convene land` waits for `unseal`. A
refused landing never unpublishes a round; it is a trail event and a
`!` line naming `--branch`. Codex's `workspace-write` mounts every
`.git` under a writable root read-only, so a Codex clone seat names its
clone's `.git` as a writable root of its own; without it the seat edits
but never commits. Live seats credited a model they were not served, so
a clone seat's start text names its exact credit (`_credit_text`), and
every landing compares the new commits' `Assisted-by:` values with the
credits the seat's receipts prove, as `export` reads them, and prints a
`!` line per commit that matches none. Landing reports a wrong credit and
never rewrites a seat's commit. A fanout attempt is also told to keep
its identity out of its post and files: one that quoted its own trailer
named its model beside its letter.

Only a fanout is read sealed (`seal.blind`); a panel, a room and an ask
are read attributed, because who said what is part of their answer. Do
not tie sealing to a seat's visibility again: a room seat with
`visibility = "blind"` is independent of the board, not anonymous. Three
things are called blind and only one is anonymity: `context = "blind"`
is what a seat knows, `visibility = "blind"` is whether it reads the
board, and sealed reading is whether its reader knows who wrote it. A
room's digest names posts by persona and seat id, never by model, so
seats answer arguments rather than makers; the operator's board is
attributed. `seal` records in `seal.json` every letter whose own files
(never the patch) name a blind seat's model, harness, maker or persona,
and `seal`, `status` and `unseal` print it as a `!` line; it never rewrites a
letter, and its warning says a letter may identify its author, because a
match is a lead rather than proof. A Claude seat asks Claude Code for no
attribution of its own (`attribution` set to empty strings through
`--settings`) in every context, because a model is never a co-author and
the `Co-Authored-By` reminder made a live fanout attempt name its model;
a managed setting still outranks it, so the docs say requested, not
enforced.

A sealed round's guarantees each have one keeper. `plan.freeze` refuses
an attempt seat that overrides a fanout's visibility, scope or tools.
`follow` gates the one turn it resolves (an attempt, or the synthesizer
while attempts are pending), and a fanout's `status --json` always drops
trail rows that name a seat, decided by kind rather than by what is
withheld at that instant; `--reveal` shows them and records a `revealed`
event that `status` and `unseal` report, so no early look is silent.
`seal` gives each shuffle an id; a reseal moves the judgment written
against the old letters aside and is refused while a judge seat's held
turn reads them, and the judge's verdict is filed only against the
shuffle it was staged with. The CLI's `seal` and `unseal`, and
`continue`, take the run lock, which a playing round, `run` and
`promote` hold. Every selector (`seal`'s default, the judge, `status`)
picks the latest attempt round that has attempts; one with none is
never pending, and its judge rests. Attributed views name the served
version from the round's receipt: `promote` writes the operator's copy
of each digest (`attributed.md`) header by header, and only a run from
before it falls back to matching header lines.

A fanout's judge seat sees copies of the sealed letters and nothing else
of the run. It never gets the key or `seal.json`, and never the board,
which names every seat. It may read the repository (`scope = "repo"`), because
the attempts' clones leave no trace there until `unseal` lets the
operator land one. Only the enforced tier makes
that blindness more than the judge's good behaviour, so every other
tier's receipt says `judging is advisory`. Seats the engine appends to act
alone, the judge and the synthesizer, deliver through their post rather
than an outbox file, because their default read tool set cannot write
one; `prepare` refuses any phase that asks a seat without
`tools = "write"` for a file.

Models are named by family (`opus`, `terra`, `neon`), never by a
version, in defaults, templates and examples of what to write. A family
resolves at prepare to the newest version the harness's own catalog lists
(`newest_in_family` in `harnesses/__init__.py`) and the resolved id is
frozen with the family recorded beside it, so a release needs no change
here. Do not add a list of model versions to the engine; where a harness
has no catalog, as Claude Code has none, pass its own alias through and
let the receipt verify what was served. The seat's first turn whose
stream names a served model records that version in its state, whether
the turn answered or a quota cut it partway, and every resumed turn
names it exactly, because an alias on resume would follow a release
mid-run. `launch` refuses a fork, which would need its parent's version.

Codex reaches the engine without the plugin: `tools/install.py` links
`bin/convene` onto `PATH` as the `convene` command and links the plugin's
`skills/convene/` as a Codex skill. The plugin's `SKILL.md` is the one
authoritative operator procedure; `harnesses/codex/skills/convene/` holds
symlinks into it, never a copy. Install that skill as a directory link;
Codex's discovery skips symlinked `SKILL.md` files. Keep `agents/openai.yaml`
inside the shared skill so its explicit invocation policy survives native
path resolution. Antigravity seats are audited, not
confined: the adapter rejects tool sets it cannot enforce and checks the
transcript instead, and it has no private-home tier.

A brief, a follow-up or a chair note that names a host path a jailed
seat cannot see is refused before the turn (`hostpaths.py`), naming
each path and its fix (`--file`, the `materials/` name of a staged file,
a repository-relative path in a clone). The seat would otherwise spend
its turn looking for a file the jail hides; the mistake is the caller's
and fails loudly. Only paths that exist on the host are checked, and
only for seats under the enforced tier.

An ask (`convene ask`, `ask.py`) is a run of kind `ask`: one seat, built
from the command line through `plan.freeze` rather than a plan file, and
played one round per message. `--clone` makes it a delegated task: the
seat takes `scope = "clone"` and write tools, is told it carries out a
task and commits it, and its commits land after each round, so a failed
landing exits 1 as a missing `--out` file does. A follow-up is the next round's chair note,
filed under the run lock with the budget raised by one, and the seat
resumes its own session, so the served-model pin and every receipt rule
apply unchanged. Keep it one seat with no phases, judge or synthesizer; a plan that wants
more is a room. `--file` stages read-only materials into `materials/` and
`--out` collects a deliverable through `outbox/` (binary-safe on the board
and in exports). Its scope defaults to `repo` only in a git checkout, and `prepare` refuses any `repo`
seat whose project root is the home directory or above it, because an
ask may start anywhere. The `ask` skill is model-invocable on purpose,
and so is the operator skill; the commands stay user-typed. The Codex
installer links the `ask` skill as `convene-ask` with implicit invocation
allowed, while the operator skill keeps `allow_implicit_invocation: false`.

Tests drive the engine against the stub binaries in `tests/convene-stubs/`
with an isolated home under `~/tmp`; a scenario is chosen by a
`[[stub:NAME]]` token in the brief. The real bubblewrap jail test runs only
where `bwrap` exists. macOS paths are implemented as breadcrumbs and
unit-tested by patching the platform until someone runs them there.

## Statusline plugin

`harnesses/claude-code/plugins/statusline/` is a mod, a plugin of function
hooks, that draws the agent panel rows; the main line stays the
`statusline.sh` command in `harnesses/claude-code/settings/`. It exists
because Claude Code deprecated `subagentStatusLine` in favor of mods, and
the main `statusLine` setting carries no such notice, so the main line
moves into this plugin only when it does or a mod-only feature earns it.
The row's colors and thresholds (`tierColor`, `effortColor` in
`hooks/rows.ts`) mirror `tier_color` and `effort_color` in the script;
change both together. Its tests are TypeScript under `claude plugin test`,
and `tests/test_statusline_plugin.py` runs them with
`claude plugin validate --strict`, which is what fails on a type error:
plain `validate` reports one as a warning and exits 0.

## Portability

Consumers run Linux and macOS. Implement the platform you can test, and make
the untested path fail loudly instead of silently: detect the unsupported
platform and exit non-zero naming the command that works there. Prefer a
breadcrumb over an untested implementation, because a wrong implementation
fails in the user's session while a breadcrumb costs them one step.

Add a portable fallback where one is cheap. Convene's `platform.py` reads a
process start time from `/proc` on Linux and asks `ps` on macOS, and raises
anywhere else rather than guessing.
Where no such fallback exists, name the alternative: `codex-api-profile.sh`
implements the libsecret keyring only and prints the equivalent macOS
`security` commands when it runs on Darwin.

State the supported platform with the component, and do not claim support
for a platform without evidence that the code ran there.

## Agent-mediated use

Most consumers reach this repository through a coding agent rather than by
reading it themselves. That agent sees error output, `--help` text, and
README prose; it cannot see intent that was never written down.

Write failures so an agent can act on them unaided: name the missing tool,
the platform, and the command that would succeed. "Keyring not supported"
strands the agent, while a message naming `security find-generic-password`
lets it finish the task on macOS without asking the user.

Keep usage next to the component and keep help text able to stand alone,
because an agent may read only one of the two.

## Validation

Run `./tests/run.sh` for all automated checks, or
`./tests/run.sh session_resume` for a single shell suite. Tests use synthetic
data and isolated temporary directories under `~/tmp`; never use `/tmp`.
The shell assertions live in `tests/test_helper.sh`. Live integration checks
are described in `tests/INTERACTIVE.md`; report them separately from unit
tests and do not claim they ran without evidence.

Update paths, installation instructions, and relevant tests in the same
commit as a move or behavior change. Add regression coverage for meaningful
behavior and isolate fixtures from user profiles and concurrent test runs.

## Git history

Make incremental commits that explain the problem, reason for the change,
chosen approach, tradeoffs, and actual validation. Inspect recent messages
and the staged diff before committing. Target a 50-column subject with 60 as
the hard limit, wrap body paragraphs at 72 columns, and credit each model
that took part with one `Assisted-by: <harness> (<model-id>)` trailer naming
the API id it was served as, never `Co-Authored-By`. Include
`Claude-Session` only when this session has such a URL.

Fold follow-up fixes into their intended commit. Check `git log -1 --oneline`
before any amend or soft reset and never reuse an unrelated commit's subject.
Do not push without an explicit request.
