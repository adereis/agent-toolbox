# Convene

Convene runs independent AI coding sessions on other models' own CLIs: one
seat that answers a question or carries out a task, or several on the same
brief. It brings back what each of them wrote, with a receipt for what
actually ran.
The seats are native CLIs (`claude -p`, `codex exec`, `agy --print`), each
with a declared persona, model, tool set and isolation tier. The foreground
session is the operator: it writes the brief, runs the seats, reads the
board and synthesizes. Claude Code operates through this plugin; Codex
operates through the toolbox installer, which puts `convene` on `PATH` and
links this plugin's operator procedure as a Codex skill (see the
[Codex integration](../../../codex/README.md#convene-from-codex)).

Three kinds ship. The **panel** is a one-round review of a commit range by
independent reviewers who do not see each other. The **room** has seats
discuss a brief over rounds on a shared board, one seat draft the change in
its own clone of the repository, and the room critique and revise it. The
**fanout** hands the same brief to N seats that each implement it blind in
their own clone. The operator, or a judge seat that sees nothing but the
attempts, reads them sealed under letters and records a judgment, and only
then does anyone learn who wrote what.

Beside the three runs is the **ask**: one seat answers one question the way
a subagent does, and takes follow-ups on the same session (see
[Ask one model a question](#ask-one-model-a-question)). With `--clone` an
ask delegates a task instead: the seat commits in its own clone and its
commits come back as a branch, as a subagent's do from a worktree (see
[Delegate a task](#delegate-a-task)).

## Why a seat rather than a subagent

A subagent shares its parent's model, memory and project instructions. A
seat is a separate process with its own harness home, its own model, only
the context the caller chose for it (`blind` carries nothing of the
caller's world, `full` carries all of it), and a receipt that proves it:
the served model is read from the harness's own evidence, the tool calls are
counted, compaction is detected, and the isolation tier is attested. Two
seats on two vendors' models reviewing the same diff independently is a
different instrument from one model asked twice.

## Who knows whom

Every run is read attributed except a fanout. An ask's answer, a panel's
findings, a room's posts and a delegated task's commits are each named by
the seat and the model that served it, because who said what is part of
the answer: the synthesis credits "the skeptic (gpt-6-terra)", and a
delegated commit carries the trailer of the model that wrote it. The
board's headers, the export and the `unseal` key name the version that
answered each round, read from its receipt, not the family the plan
asked for.

A fanout alone is read sealed. Its attempts are lettered A, B, C and
judged before anyone learns whose they are, because the point is to pick
an implementation on its merits rather than by its maker. Its attempt
seats are told to keep their model, harness, maker and persona out of their posts
and files, and `seal` reports any letter that names one anyway (`! letter
B names Claude Code, claude-haiku-5-5 in post.md, which may identify its
author`). A match is a lead, not proof, so the operator reads the letter
and says whether the judgment was still made blind.

Two other things are called blind, and neither is anonymity.
`context = "blind"` is what a seat knows: the brief and its materials,
none of the caller's instructions or memory, so its opinion does not
inherit the caller's assumptions. A room seat with `visibility = "blind"`
never reads the board, so its position stays independent of the room's;
it is still read attributed. Inside a room, seats read each other's posts
by persona and seat id and never by model, so they argue with a position
rather than defer to a maker's reputation; the operator sees the models.

## Ask one model a question

Say "ask this to codex sol" in any session, and the plugin's `ask` skill
runs it the way the session would start a subagent:

```bash
convene ask codex/sol --context blind "Is the retry loop in src/net.py bounded on timeout?"
convene ask --to 2026-11-15-ask-is-the-retry-loop-in-src-net-py-bounded "And at zero?"
```

The first line starts one independent native session, here `codex exec`
on the newest Sol, and prints its answer. After the answer come one
receipt line, what the seat was given beyond the defaults, every warning,
and the follow-up command. The second line
is that follow-up. The seat resumes its own session on the same model
version, so it remembers the question.

`--context` is required on every new ask, because only the asking session
knows whether it wants an independent opinion or a helper that works the
way it does. `blind` gives the seat the question and its files only,
`project` adds the repository's instruction files, and `full` adds the
operator's own harness setup (see
[Context, scope and abilities](#context-scope-and-abilities)). A follow-up
keeps its ask's context. Web search is on, and the seat runs under the
strongest isolation tier the machine has. From a git checkout it reads the
repository read-only, and `--no-repo` withholds it. Outside a checkout the
seat gets no files, and a directory holding the home directory is never
bound into a seat.

The seat is `HARNESS` or `HARNESS/FAMILY`: `codex/sol`, `codex/terra`,
`claude/opus`, `agy/neon`, `agy/carbon`. Its persona defaults to `consultant`,
which answers plainly and says when it thinks the question is wrong.
`--persona`, `--tools none|read|write`, `--file PATH`, `--out PATH`,
`--no-web`, `--images`, `--hide PATH`, `--ignored`, `--min-quota`, `--trusted`,
`--dir DIR` and `--effort` set the seat for the conversation. `--trusted` runs it on the host as you,
unsandboxed, with your logins and files, and `--dir` names a directory it
works in (see "Trusted seats"). `--file` stages input files under `materials/` (so an ask can
inspect or edit images outside the checkout; the seat sees each as
`materials/NAME`, a directory stages every file under it as
`materials/DIR/...`, an image (`.png`, `.jpg`, `.jpeg`, `.webp`, `.gif`)
is marked as one and the seat is told how to look at it, a Codex seat
getting it attached to its first message, and a question naming a host path the jailed seat
cannot see is refused before any model is called), and `--out PATH` collects a
file written to `outbox/<name>` and copies it to `PATH`, including binary
images (exiting 1 if the seat answered without writing it). A long question
can come from standard input: `convene ask codex/sol --context blind - < question.md`. The
exit status is 0 when the seat answered (and wrote `--out` when requested),
3 when a provider quota holds the turn, and 1 when it failed. On a hold, the
`next:` line names `continue` and `promote`, as for any held round;
`promote` then writes the `--out` file where the ask asked for it.

An ask is a run of kind `ask` like any other, so `status`, `board`,
`usage`, `export` and `prune` all work on it. A follow-up is filed as the
next round's chair note and raises the budget by one. `prune` removes the
private home that makes follow-ups possible, so a pruned ask takes no more.

### Delegate a task

```bash
convene ask codex/sol --clone --context project "Add tests for parse() and run the suite."
convene ask --to 2026-12-09-ask-add-tests-for-parse-and-run-the-suite "Cover empty input too."
```

`--clone` gives the seat a private clone of the repository instead of a
read-only view: detached at your last commit, with write tools and your
git identity (from `git config` in the repository, falling back to a
generic `convene seat` identity, which the result names). The seat is
told to commit its work by the project's conventions, so `--context
project` or `full` is the usual choice. Uncommitted changes in your
checkout never reach it; the result says so when there were any.

Each answered round lands the seat's commits as the branch `convene/NAME`
in your repository and prints `branch: convene/NAME created <sha>, N
commit(s) on <base>`. A follow-up resumes in the same clone and moves the
branch on. Nothing is merged, checked out or pushed, so review the branch
and merge, cherry-pick or rewrite it as you would a subagent's. Convene
moves the branch only while it still holds what convene last put there: a
branch you moved, or one checked out in any worktree, is left alone, the
ask exits 1, and `convene land NAME --branch OTHER` lands the same
commits under another name. Work the seat left uncommitted is not on the
branch; the result names the `changes.patch` that holds it all.

A delegated task is attributed like any other ask. The seat writes its own
commit messages, so convene tells it the credit
to use when the project asks for one: `Codex (gpt-6-luna)` for a seat
whose model resolved at prepare, or the versioned id its session reports
for a seat named by a family alias, as Claude's `haiku` is. Each landing
then reads the new commits' `Assisted-by:` trailers and prints a `!` line
for every commit whose credit no receipt of that seat proves, naming
both. It never rewrites the seat's commits; correct the trailer when you
merge. Several
delegated asks can run at once, each in its own clone with its own branch.

## Which entry points a session reaches by itself

Two skills are model-invocable. A session loads one when the user's words
match its description, with no slash command:
- **`ask`** covers one question, or one delegated task, to one named model.
- **`convene`** is the operator procedure for panels, rooms and fanouts. It
  proposes the plan and waits before it spends quota on several seats,
  unless the request already named both the work and the seats.

The `/convene:panel`, `/convene:room`, `/convene:fanout` and
`/convene:status` commands stay user-typed. Each skill's description is
loaded into every session, which is the cost of letting a session find it.

## Install

Claude Code discovers plugins through its own registry, so convene is not
installed by `tools/install.py`. From a checkout of this repository:

```bash
claude plugin marketplace add /path/to/agent-toolbox
claude plugin install convene@agent-toolbox
```

For development, load the checkout in place:

```bash
claude --plugin-dir /path/to/agent-toolbox/harnesses/claude-code/plugins/convene
```

Requirements: Python 3.11+ (the engine is stdlib-only), `git`, and the
harnesses you seat: `claude`, `codex` and/or `agy` on `PATH`, logged in. The
`enforced` isolation tier needs `bwrap` (bubblewrap) on Linux; macOS gets
`private-home`. `bin/convene doctor` reports all of this.

Antigravity (`agy`) is the least confinable seat: it has no tool
allow-list, no setting-source switch, no context ceiling and nothing that
relocates its home. An `agy` seat therefore always runs with `tools =
"write"`. Its declared file/path arguments and its tools are read back
from the transcript, and what lies outside the seat's scope becomes a
warning on its answer, never a failure. A path is in scope when it is
inside the seat's working directory, the declared read-only repository,
or the conversation's own directory under `~/.gemini`, where agy spills
long tool output and image files and reads them back. Relative paths and
`..` are normalized before checking. This reads tool arguments; it is not a trace of filesystem access inside
shell commands or through symlinks. Compaction is
detected rather than prevented (the plan records `compaction = "detected"`),
and its only tiers are `enforced` (the jail binds a private `~/.gemini`)
and `none`; `private-home` is refused by name. Its token lives in the login
keyring, or, when agy cannot read the keyring, in
`~/.gemini/antigravity-cli/antigravity-oauth-token`, which the jail binds
read-only at launch, so a sign-in made after `prepare` still reaches the
seat. `convene doctor` confirms the login by asking `agy usage`, which
reads the account's quota without calling a model, and every agy turn
asks it again inside the seat's own wrapper first: a seat that is not
signed in where it runs is refused before its turn with the fix, and its
receipt's `login` field says what the check found. To reach the keyring, the enforced jail runs `xdg-dbus-proxy` (Fedora: `dnf install
xdg-dbus-proxy`) filtered to `org.freedesktop.secrets` and binds only that
socket; the receipt flags it, because the secrets service exposes every
secret the keyring holds. Without the proxy, `enforced` is unavailable for
`agy`, which then runs under `none` and only with `context = "full"`. The proxy's socket lives in a
private directory under `$XDG_RUNTIME_DIR/agent-toolbox/`. A run killed
outright leaves that directory behind, and the next enforced agy launch
removes it once its proxy is gone.

## Use

In Claude Code:

```
/convene:panel discuss
/convene:panel discuss HEAD~3..HEAD
/convene:panel HEAD seat=codex/terra seat=claude/opus --persona sec-urity --persona quinn-t-shun
/convene:room Add a --json flag to the session browser that prints what --list prints
/convene:fanout seats=3 Implement --json for the session browser; verify with the existing tests
/convene:status
```

Start with `discuss` when the run is not settled yet. The operator then
designs the run with you in conversation and runs nothing until you accept
the plan. The plan names the range or brief, each seat as `harness/model`
with its persona, the isolation tier each seat resolves to, each seat's
context and tool set, the round budget, and how many seats run at once. Correct
any of it by answering, for example by moving a seat to another harness or
asking for a different persona. Whatever follows `discuss` is a starting
point, not the whole plan: `/convene:panel discuss HEAD~3..HEAD` fixes the
range and leaves the seats open. `panel`, `room` and `fanout` all accept it.

A command with no arguments behaves the same as `discuss`. A command that
names both the work and the seats, like the third line above, runs
straight away because nothing is left to propose. Anything in between, such
as a brief with no seats, gets a proposal and a question rather than a run
filled in from the template's defaults. A run starts several provider
sessions and spends real quota, so you see the plan before it spends any.

Name a seat's model by its family: `fable`, `opus`, `sonnet`, `haiku`,
`terra`, `sol`, `neon`, `carbon`, `hydrogen`. `prepare`
resolves a family to the newest version
that harness's own catalog lists, so a plan written today picks up next
month's release without an edit. The resolved version is frozen into the
run, and every round of that run uses it. For example, `seat=codex/terra`
prepares as `gpt-5.6-terra (from terra)`. A version, such as `opus-5.5` or
`gpt-5.6-terra`, pins the seat instead. Claude Code has no local catalog, so
a Claude family is passed as the CLI's own alias and the receipt records
the version that answered. Every later round of that seat resumes pinned to
that version, and its receipt shows the pin as `model_pinned`. So an Opus
released between rounds two and three does not change who is speaking.

Once the plan is agreed, the command writes it from `templates/panel.toml`,
prepares and runs it, reads the board, synthesizes, exports, and reports
the receipts. The same engine runs from a shell:

```bash
convene=/path/to/agent-toolbox/harnesses/claude-code/plugins/convene/bin/convene   # the checkout, which a local install runs
$convene doctor
$convene prepare templates/panel.toml --range HEAD~3..HEAD
$convene run 2026-09-21-panel-review-the-change
$convene status
$convene board
$convene export 2026-09-21-panel-review-the-change ~/tmp/panel-export
```

`--path PATHSPEC` (repeatable, or `paths = [...]` under the plan's
`[panel]`) limits the range to paths. The commit list, `log.txt` and
`diff.patch` then hold only what touches them, the brief says so, and
`prepare` counts the commits it left out. A pathspec is git's own, taken
from the project's root, so `':!vendor'` leaves a path out.

```bash
$convene prepare templates/panel.toml --range v1.2..HEAD --path src/ --path docs/api.md
```

A room plays rounds until its phases are done, until an unphased room
converges (two consecutive rounds of low novelty or closing language), or
until a provider quota stop holds a round open. Then:

```bash
$convene status NAME                 # HELD: round 2 waiting on skeptic
$convene continue NAME skeptic       # once the window resets
$convene promote NAME 2              # or: promote NAME 2 --absent
$convene run NAME                    # the remaining rounds
$convene extend NAME 6               # more rounds than the plan declared
$convene prune NAME                  # remove the run's environment; records stay
$convene runs                        # every run, its disk use, and whether it finished
$convene prune --finished            # every finished run's environment at once
```

`convene status` reads the records and changes nothing. Its header counts
published rounds against the budget, reports the room's novelty once there
are two rounds to compare, and counts the warnings marked `!` below it.
Each seat then reports how many of the rounds its phase lets it speak in it
answered, one line per turn, holding only the fields that turn's receipt
recorded. The last line names the command to run next. `convene status
--help` reads a worked example line by line.

An operator note for the next round goes in `chair/rNNN.md` inside the run
directory; every acting seat reads it that round and the digest records it.

A fanout is read sealed:

```bash
$convene seal NAME                   # sealed/r001/{A,B,C}/{post.md,report.md,changes.patch}
$EDITOR ~/.local/state/agent-toolbox/convene/*/NAME/sealed/r001/judgment.md
$convene unseal NAME                 # prints A = two (codex/gpt-5.6-terra), ...
$convene board NAME                  # attributed from here on
$convene land NAME --seat two        # the chosen attempt's commits as convene/NAME/two
```

Until `unseal`, `board`, `usage` and `export` refuse and say why, and
`status` withholds each seat's duration and tool count: those numbers are
near-unique per seat and would be the identity key by arithmetic. For the
same reason `convene follow` refuses an attempt seat, or the synthesizer
that quotes the attempts, and a fanout's `status --json` leaves out the
trail rows that name seats; `--reveal` on either looks anyway, and the
run then records and reports those rounds as not read blind. A reseal
is refused while a judge seat's held turn is reading the letters. The key file is written at `seal` and never printed before a
judgment is on file. A judgment belongs to the letters it was written
against: `seal --force` reshuffles them and moves an existing
`judgment.md` aside to `sealed/rNNN-previous/`, so `unseal` needs a new
one. An attempt seat may not override the fanout's visibility, scope or
tools, and a round where every attempt failed awaits no judgment: `status`
says so, and a judge seat rests.
A plan may name a seat as the synthesizer (`[synthesis] by = "ID"`): it
acts alone in one extra round, sees the board, and posts the synthesis;
the operator still reads the attempts sealed first.

The operator wrote the plan, so it knows which persona sits on which model
and is never fully blind. A plan may name a judge seat instead
(`[judgment] by = "ID"`). `run` then seals the attempts itself and plays
one more round, in which the judge alone reads the letters' own files:
no key and no board, and the repository only if the plan gives the judge
`scope = "repo"`. Its post is filed as `judgment.md`,
and `unseal` prints who judged. Only the `enforced` tier keeps the run
directory out of the judge's reach; on any other tier its receipt says
`judging is advisory`.

`convene follow NAME SEAT` tails a running seat: what it says, which tools
it calls, and its stderr when the turn ends; `--thinking` adds reasoning.
A fanout attempt, or a synthesizer quoting the attempts, is refused
until the attempts are unsealed, unless `--reveal`, which records those
rounds as not read blind. `convene
continue` takes the run lock, as `run` and `promote` do, so a second
`continue`, or a `promote` or `run` of the same round, is refused while
it retakes a turn rather than racing it.
Use `--round N` for a specific turn that has started. A missing turn fails
immediately with a pointer to `convene status`; it does not wait for a
future round.

`convene --help` lists every verb. A run's records (its plan, board,
receipts and transcripts) live under
`$XDG_STATE_HOME/agent-toolbox/convene/<project-key>/<run>/` (default
`~/.local/state`). Its environment, the seats' workspaces, repository
clones and private homes, lives under
`$XDG_CACHE_HOME/agent-toolbox/convene/<project-key>/<run>/` (default
`~/.cache`), on the `environment:` line of `convene status`. Neither is
ever inside the project, on both Linux and macOS.

`<project-key>` is the directory `prepare` or `ask` ran in (its git top
level), so a verb that takes a run looks up a bare name there first.
When that project has no run of the name and exactly one other project
does, the verb uses that one, so `convene run NAME` works from any
directory. Two other projects with the name are listed with their paths,
and you pass the run's path or `--project DIR`, which every verb takes
before or after its own name.

The split is for backups. The records are small and are the run's
evidence, so keep them. The environment is large, holds a harness login
while a turn runs, and is worth nothing once the run is over. Its root
carries a `CACHEDIR.TAG`, which `borg`, `restic` and GNU `tar` skip under
`--exclude-caches`, and some backup tools (Déjà Dup among them) leave out
`~/.cache` by default. On macOS, Time Machine leaves out `~/Library/Caches`
but not `~/.cache`; `tmutil addexclusion ~/.cache/agent-toolbox` adds it.

Nothing removes an environment by itself, because a finished run can
still be extended or played past its convergence. `convene run` ends by
naming how much a finished run's environment holds, and `convene runs`
lists every run of the project with its disk use and state. `convene prune
NAME` removes a run's environment and keeps its records. It refuses an
unfinished run, one with a held round, rounds left to play or a judge yet
to rule, because going on needs the seats' sessions; `--force` prunes it
anyway, and the trail records what it cut short. `convene prune
--finished` prunes every finished run of the project and lists the ones
it kept. Once the environment is gone, whether pruned or with a cleared
cache, the run refuses every further turn and promotion by name, and
`board` and `export` still work.

## What a seat gets, and what it cannot reach

Seats are trusted as much as the session that started them. Isolation
exists for two reasons only. It keeps an opinion independent of the
caller's hypotheses, and it keeps a seat focused on the scope it was given
instead of spending tokens elsewhere.

Below `context = "full"`, a seat is launched with the harness flags that
remove the operator's layer: no user setting sources (so no global
`CLAUDE.md`), a pinned output style, no hooks, no MCP servers, no Codex
user config, a personality pin, and a tool allow-list. Under `blind`,
project instruction files are off as well (`--setting-sources ""`, and
for Codex `project_doc_max_bytes=0` and `--ignore-rules`). In every
context a seat's output style and personality stay pinned. Unless the
context is `full`, a Codex seat also turns off what Codex turns on by
default: the account's connected apps (`features.apps=false`), which
arrive with the login rather than from any file, and the account's plugins
(`features.plugins=false`, `features.remote_plugin=false`), which would
otherwise install into every seat's private home on each launch. Image
generation stays off unless `images = true`, and sub-agents stay off in
every context. Codex offers most models a `spawn_agent` tool that
`features.multi_agent=false` does not remove, so every Codex seat is
limited to one thread, itself, and a spawn fails. Without that limit a seat
could hand its work to a model its receipt never names. Raw `codex_args`
cannot reopen any of these.

Codex has no start-up event that names what it loaded, so before each Codex
turn the engine asks Codex's own app server, inside the seat's wrapper and
under its settings, which MCP servers the seat would hold. Below
`context = "full"`, any server refuses the turn before a model is called,
and so does an inventory that cannot be read. Under `full`, the servers are
recorded in the receipt's `access` and printed on its `gave:` line. The protocol is marked experimental in Codex, so a
release that changes it stops Codex seats by name rather than letting them
run unchecked.

Those flags hide the operator's world from the seat's attention. The
isolation tier hides it from the seat's hands:

| Tier | Platform | What the OS enforces | Attestation |
|---|---|---|---|
| `enforced` | Linux with `bwrap` | root is an allow-list of system trees bound read-only (`/usr`, `/etc`, `/opt`, `/var/lib`, `/sys`, `/nix`, `/snap` where present); home blanked; only the private harness home, the launcher, credentials and the workspace bound back; own pid/ipc/uts namespaces, minimal `/dev`, no `/run/user` and no session bus; repository read-only when `scope = "repo"` | `enforced: true` |
| `private-home` | Linux, macOS | private `HOME`, `CLAUDE_CONFIG_DIR`/`CODEX_HOME`, environment allow-list, neutral working directory | `advisory: true`; a tool given an absolute path can open it |
| `none` | any | nothing; the seat runs in the operator's own harness home | `enforced: false` |

A repository that is a linked git worktree keeps its history inside the
jail. Its `.git` is a file pointing into the main checkout's `.git`, so
the jail binds that directory read-only too: `git log`, `git show` and
`git diff` work, and the main checkout's own files stay absent. The
receipt's `isolation` object names it under `repository_git_dirs`.

That directory also holds each checkout's own state, which may be work
nobody committed. The jail empties what belongs to the other checkouts:
their indexes, a merge or rebase in progress, their submodules'
directories. Two things stay readable because git shares them: a stash,
whichever checkout made it, and the bare contents of a file staged in
another checkout, which sit unnamed in the object store until git cleans
up. The receipt lists both sides under `repository_other_checkouts`. Hide
`.git` from a seat that must see neither.

The tier is not a setting. Every seat takes the strongest tier the machine
offers for its harness, resolved at prepare time, frozen into the plan and
stamped on every receipt, unless it is trusted (below), which chooses
`none` on purpose. A run never claims more than it enforced. An untrusted
agy seat that falls back to `none` reads the operator's own `~/.gemini`,
so it takes only `context = "full"`; a blind or project agy seat there is
refused with the package to install.

### Trusted seats

`trusted = true` runs a seat on the host as you, the way your own subagent
runs. Set it on a seat, on the plan, or in your config file to make it your
default; `convene ask --trusted` and `convene prepare --trusted` set it for
one run. The seat runs under the `none` tier, in your own harness home with
your own logins (agy's keyring sign-in included, over your session bus),
and every file you can open is reachable by its path. Use it when a task
needs your world rather than independence from it: a design review over
files spread across your machine, or a helper that writes into a real
directory. The receipt says tier `none` and records the choice on its
`gave:` line as `trusted`, not as a warning. The seat's environment is
still the allow-list plus the `env` names you pass, so your shell's
variables, tokens among them, stay out unless named.

A trusted seat keeps its context where its harness allows it. Claude and
Codex seats under `blind` still load none of your instructions or
settings. Nothing points agy away from `~/.gemini`, so a trusted agy seat
runs with `context = "full"`. A narrower context inherited from the plan
widens, and the receipt says so; one named on the seat itself is refused.

`dirs = ["/path", ...]` (`ask --dir`) names directories a trusted seat
works in. Its assignment lists them. Claude and agy get each as
`--add-dir`, and under `tools = "write"` Codex gets them as writable
roots, so the seat edits there in place. A directory must exist, and only
a trusted seat takes `dirs`. Under `scope = "repo"` the repository stays
read-only by instruction alone, unless it lies under one of the seat's
`dirs` and the seat has write tools.

A fanout refuses trusted seats, because its attempts must not see each
other and its judge must not see who made which, and only the jail
enforces either. The check for host paths in a brief applies to jailed
seats only, so a trusted seat may be sent to any path.

When a seat fails in convene but its CLI works by hand,
`convene doctor --live HARNESS` plays one tiny turn under the strongest
tier with `context = "blind"` and one under `none` with `context = "full"`,
and prints each outcome and error side by side. It spends two short turns
of that harness's quota, so it runs only when asked.

What the enforced jail does not cut off is the network, which a seat needs
for its provider: anything listening on this machine, such as a container
socket or a local MCP server, is reachable from inside. The receipt's
`isolation` object lists the trees bound read-only, the namespaces, and a
`session_bus` entry that is `null` unless a bus was proxied in.

Credentials: a Claude seat receives only the short-lived access token from
`~/.claude/.credentials.json` as `CLAUDE_CODE_OAUTH_TOKEN`; the refresh
token never enters a seat. On macOS that file is in the Keychain, so export
`CLAUDE_CODE_OAUTH_TOKEN="$(security find-generic-password -s "Claude Code-credentials" -w)"`
before running; the engine names that command when the token is missing. A
Codex seat in `private-home` gets `auth.json` copied 0600 into its private
home for the turn and removed afterwards; in `enforced` the file is bound
read-only.

## Context, scope and abilities

Three choices shape a seat. Its context is what it knows besides the
brief, its workspace is which files it sees, and its abilities are what it
can do.

The context is chosen by the caller for every run and is never a default.
A plan names it at the top or on each seat, `convene ask` takes
`--context`, and a config file that sets it is refused. A panel that wants
an unbiased second opinion and an ask that offloads a task the way the
caller's own subagent would need opposite answers, and no default can know
which one the caller wants.

| `context` | The seat loads | Choose it for |
|---|---|---|
| `blind` | the brief, its materials and its workspace, nothing else | second opinions, review panels, fanouts: an opinion that must not inherit the caller's assumptions |
| `project` | `blind` plus the repository's instruction files (`CLAUDE.md`, `AGENTS.md`, Codex rules), found the way the harness always finds them | work that should follow the repository's conventions without the operator's personal setup |
| `full` | `project` plus the operator's harness home: settings, global instructions, memory, skills, plugins, MCP servers and hooks | offloading a task to a helper that works as the caller's own session would |

`project` needs a repository (`scope = "repo"` or `"clone"`). Under
`project` and `full`, a seat starts in the repository (the read-only
checkout, or its own clone), so its harness discovers the instruction
files there. Its own directory, holding `materials/`, `outbox/` and
`board/`, is then a second working directory, and the prompt names its
absolute path.

Under the enforced tier, `full` shows the seat the operator's harness home
through an overlay. The real home is the read-only lower layer, and the
seat's private home is the upper layer, so whatever the seat writes
(sessions, memory, plugin caches) lands in its own home and is removed by
`prune`. Claude's `.credentials.json` is masked with an empty file there,
because a seat refreshing its rotating token would revoke the operator's;
the seat still gets the access token as before. A link from the home to a
checkout elsewhere (a global instruction file, a hook, a skill) is bound
read-only at its own path, so it resolves inside the jail. The
`private-home` tier has no overlay, so it refuses `full` by name. The
judge of a fanout may not take `full`, because the operator's memory may
hold the run it is judging.

| `context` | Claude seat | Codex seat |
|---|---|---|
| `blind` | `--setting-sources ""`, an empty strict MCP config, hooks off | `--ignore-user-config`, `--ignore-rules`, `project_doc_max_bytes=0`, apps and plugins off |
| `project` | `--setting-sources project`, an empty strict MCP config, hooks off | `--ignore-user-config`, apps and plugins off; `AGENTS.md` and rules load |
| `full` | every setting source, the operator's MCP servers and hooks | `config.toml`, apps, plugins and MCP servers |

An agy seat reads its private `~/.gemini` under `blind` and `project`, and
the operator's through the overlay under `full`.

### What a repository seat does not see

A `blind` seat reads the repository without the files git ignores, those
inside a submodule or another nested repository included. Ignored folders are where a caller keeps scratch notes and the verdicts of earlier
reviews, and an opinion that has read them is no longer independent.
Under `project` and `full` the seat sees them. `ignored = true` or `false`
on the plan or a seat (`ask --ignored`, `ask --no-ignored`) decides it for
one run: show them to a blind seat that must run the project's own
virtual environment, or hide them from a `project` reviewer.

`hide = ["PATH", ...]` (`ask --hide PATH`, repeatable) hides any other file
or directory of the repository, such as a tracked folder of past reviews.

```bash
convene ask codex/terra --context project --no-ignored --hide docs/reviews "Is this design sound?"
```

A hidden file reads as empty and a hidden directory holds nothing; the
seat is told that some may be, so it does not report them as defects. The
receipt's `gave:` line names each hidden path and counts the ignored ones,
and its `isolation.repository_hidden` lists all of them. Git history is a
second copy: a tracked path hidden this way can still be read with `git
show`, so the receipt warns about it. `--hide .git` withholds the history
as well. Hiding covers the repository, never the materials you stage,
a panel's `diff.patch` among them; `prepare --path ':!PATH'` keeps a path
out of that.

Only the jail can hide anything, so `hide` and `ignored = false` are
refused on another tier. A clone never holds ignored files, and refuses to
hide a tracked one. A tree with several thousand separately ignored files
(object files built beside their sources) is more than one jail can mask;
it is refused before any model is called, naming the ways out.

The abilities and the escape hatches:

| Where | Field | Effect |
|---|---|---|
| plan, seat, config file, `prepare --no-web` / `--images` | `web = false`, `images = true` | web search and fetch (on by default), image generation (off by default) |
| plan, seat, config file | `claude_args = [...]`, `codex_args = [...]`, `agy_args = [...]` (a seat may write `args`) | raw arguments appended to that harness's command line, for anything without a name, such as `--mcp-config path` or `-c mcp_servers.x.command=...` under `context = "full"` |
| plan, seat, config file | `env = ["NAME", ...]` | operator environment variables passed through by name, on every tier |
| plan, seat, config file, `prepare --tools` | `tools = "write"` | a wider tool set |
| plan, seat, config file, `prepare --trusted`, `ask --trusted` | `trusted = true` | run on the host as you, under tier `none` (see "Trusted seats") |
| plan, seat, `ask --hide` | `hide = ["path", ...]` | files and directories of the repository a jailed seat sees empty |
| plan, seat, `ask --ignored` / `--no-ignored` | `ignored = true` | whether a jailed seat sees the files git ignores (default: not under `blind`) |
| plan, seat, config file, `ask --min-quota` | `min_quota = 10` | hold a codex or agy turn before it starts when a quota window has this percent or less left |
| plan, seat, `ask --dir` | `dirs = ["/path", ...]` | directories a trusted seat works in, writable with `tools = "write"` |

A seat that uses something it was not given (an MCP call below `full`, a
web fetch after `web = false`) keeps its answer, and the receipt warns
about it. The seat's context is a receipt fact on its `---` line. What the
plan opened or closed beyond it (`web = false`, `images`, extra arguments,
passed-through variables) is recorded in the receipt's `access` and
printed on its `gave:` line, so it is never invisible in the synthesis.

Defaults that should apply to every plan go in a config file:
`$XDG_CONFIG_HOME/agent-toolbox/convene.toml` for the user (default
`~/.config`), `<project>/.convene/config.toml` for a project. Both accept the
seat-default keys (`harness`, `model`, `effort`, `tools`,
`visibility`, `scope`, `compaction`, `web`, `images`, `trusted`, `persona`,
`claude_args`, `codex_args`, `agy_args`, `env`, `jobs`, `per_harness`,
`min_quota`) and nothing else.
`context` is refused there, because it is the caller's choice for each
run. The project file wins over
the user file, the plan over both, a seat over the plan, and `prepare`'s
flags over the seat defaults. `prepare` prints which files it read.

## Receipts

`records/<seat>/rNNN/receipt.json` records, per turn: the session id, the
served model against the requested one (Claude: assistant message model plus
non-zero output tokens for that model; Codex: `turn_context` rows in the
native rollout), effort and its evidence, usage, tool calls, compaction
markers, the isolation attestation, whether the materials were intact after
the turn, which of them the seat opened, the quota classification when a provider limit stopped the turn,
for Codex the MCP servers the seat held by its app server's count
(`mcp_servers`), what the seat was given beyond the defaults (`access`:
a closed web, images, extra arguments, passed environment, hidden paths, a proxied
session bus, a widened tool set, MCP servers held), and a list of warnings. A warning is
reserved for what changes how the answer is read: compaction, an advisory
tier, a seat that used a tool it was not given or reached past its scope,
materials that changed under it. No behaviour of a seat discards its
answer; only an unreliable record fails a turn. `convene status` prints
`access` as a `gave:` line and each warning as a `!` line; the operator
skill requires the warnings to be repeated to the user verbatim.

`convene export` turns the receipts into the `Assisted-by` trailers for the
commit that lands the run's work: one per model that answered a turn, named
by the version that answered, as in `Assisted-by: Codex (gpt-6.1-sol)`, not
the `terra` the plan asked for. It prints them and writes them into the
export's `README.md` and into `summary.json` under `credits`. A seat that
answered without naming its model is listed to be credited by hand rather
than guessed. The session that ran the run adds its own line, because no
receipt records it. Every seat is credited the same way, as drafter, critic,
reviewer or judge, and none as `Co-authored-by` or `Reviewed-by`: those are
statements a person makes. A Claude seat therefore asks Claude Code, in
every context, to add no commit or pull-request attribution of its own
(`--settings` with `attribution` set to empty strings), so it adds no
`Co-Authored-By` line. A managed setting outranks `--settings`, so a
machine whose policy forces attribution still gets it; check a seat's
commits there.

A provider quota stop holds the round open instead of publishing an absence:
the seat's turn is recorded as `quota`, with the reset time when the provider
gives one and the provider's own words as its error, which is where some name
the reset (Codex's "try again at 4:05 PM"), and the board is not written. A
stop is read from a harness's error code or its words, since Codex 0.172.0
sends its usage limit with no code. `continue` retakes the turn: a refused
stop (nothing ran) rewinds the native session to its pre-submission mark and
delivers the same prompt again; an interrupted stop (the model ran) resumes
the session with a task-free continuation note. The stopped attempt is
archived beside the new one, so the round reads as two submissions rather
than one that changed its mind.

`min_quota = 10` (`ask --min-quota 10`) holds a turn the same way before it
starts, when any window of the account has 10% or less left, so a long turn
is not cut in the middle. Codex and agy already ask their account something
before every turn, and the same answer carries the number; the receipt
records it as `quota_left` whether or not a floor is set. Claude Code gives
no such reading, so a Claude seat runs and its receipt says the floor was
not checked. `continue` on a turn held this way runs it whatever is left,
because asking again is your decision to spend.

## Rounds, phases and clones

From round two a `board` seat finds the previous round's digest under
`board/round-NNN/digest.md` in its working directory and is told the board
has moved; a seat with `visibility = "blind"` never sees one. Sessions are resumed, so a turn
costs one line of prompt on top of the seat's own context. A seat whose
earlier turn produced nothing joins cold, is told it missed the opening, and
is marked `JOINED LATE` in `status`.

Phases divide the rounds: each may seat a subset (the rest listen), release
its own `materials` (see [Staged reading](#staged-reading)), ask for
a `deliverable` file written to `outbox/NAME` beside the post, add an
`instruction`, or set a post `length`. Promotion moves deliverables to
`board/made/<seat>/rNNN/` and prints them under the post on the digest. A
seat that posts without its file is named at the end of the digest
(`No draft.md this round from: …`), marked `NOT MADE` on that turn in
`status`, and counted in the summary `run` prints; while a fanout round is
withheld, status leaves the mark out, since it would name the letter. A
`clone` seat (`tools = "write"`) gets a private clone of the repository
at `repo/`, checked out detached at the run's base commit, with no remote
and the operator's git identity (or a generic one when the repository's
git config names none), so it can commit on any tier. Whatever it changes
is captured against the base commit as `changes.patch` on every round it
acts, committed and untracked files included, and what it committed is
kept as `commits.bundle` beside its receipt. The operator's checkout is
never touched and no seat can reach another's commits through git.

Every run but a fanout (an ask, a room) lands each clone seat's commits
after every round as a branch of the operator's repository:
`convene/NAME`, or `convene/NAME/SEAT` when several seats have clones.
`run`, `round` and `promote` print a `branch:` line for each. A fanout
never lands by itself, because a branch named after a seat would be the
identity key, and a judge with `scope = "repo"` could read it; `convene
land NAME --seat SEAT` lands the chosen attempt once its round is
unsealed. A branch is created when absent and moved only while it still
holds the run's last landing, and one checked out in any worktree is
never moved. A refused landing is printed with the command that lands
the commits under another `--branch`. A fanout attempt is told to keep
its model, harness, maker and persona out of its post and files, because a credit
quoted beside a letter is the key; its commit messages, which the sealed
reader never sees, keep the credit the project asks for.

### Staged reading

A phase may hold its own `materials`. They wait outside the seat's
workspace and are copied into its `materials/` when the phase's first
round opens, so a reader meets a long text in parts, answers after each,
and answers without knowing what comes next. One seat with one phase per
part is a blind first reader:

```toml
schema = 1
kind = "room"
title = "First read of the guide"
rounds = 3
context = "blind"
scope = "none"
visibility = "blind"

[brief]
text = "You are reading this guide for the first time, in parts. After each, say where you were lost and what you expect next."

[[seats]]
id = "reader"
harness = "codex"
model = "terra"
persona = "consultant"

[[phases]]
name = "opening"
rounds = 1
materials = [{ path = "docs/guide/01-start.md" }]

[[phases]]
name = "middle"
rounds = 1
materials = [{ path = "docs/guide/02-use.md" }, { path = "docs/guide/03-tune.md" }]

[[phases]]
name = "whole"
rounds = 1
instruction = "You have now read all of it. What did it teach you, in your own words?"
```

Each turn names only the files it releases. `prepare` prints the
schedule, and nothing the seat is given mentions a later part. A later
file the seat could already read is refused. In the repository, give the
seat `scope = "none"`, or hide both the file and `.git`, since git
history holds a second copy of anything committed. A file under a system
directory that every jail holds (`/usr`, `/etc`, `/opt`) has to be staged
from somewhere else. Outside the jail nothing keeps a
seat from the waiting files, so those turns warn that `staged reading is
advisory`.

A seat that answers without having read is the failure this kind of run
exists to catch. Every receipt with materials records which of them the
seat's tool calls opened so far (`materials.opened`, `not_opened`), and
`status` prints `opened 2 of 3 materials`. A turn that leaves a file of
its own phase unopened carries a warning naming it. The record is read
from the calls the seat made that succeeded, each matched against the
files that turn had. It shows that a file was opened, not that
it was read to its end, and it misses a file opened through a name built
at run time.

## Personas and instruments

`personas/` holds ten fictional software-review perspectives (the names
follow quirework's pun catalog; the prompts are new): a skeptic, an
adversary, a maintainer, a measurer, a threat modeler, a reader of the
outside, an architect, a tester, a domain expert and a performance reviewer. A project adds its own
under `.convene/personas/<id>.json`; `convene personas list` prints the
catalog; `consultant`, the ask's default, answers plainly rather than
reviewing from one angle. `instruments/` holds what a seat is asked to
produce: `review` (numbered findings with severity, location and failure
scenario), `design`, `implement`, and the judge's and synthesizer's
`judge` and `synthesize`. Personas and instruments are plain JSON with a
`revision` integer.

## Platform notes

Tested on Linux (Fedora). The macOS paths (`ps` for process identity, the
Keychain hint, `private-home` as the strongest tier) are implemented and
unit-tested by patching the platform, not by running there; a wrong turn on
macOS exits non-zero naming the alternative.

## Attribution

Convene ports the generic core of [quirework](https://github.com/adereis/quirework):
the bubblewrap jail, the flag-liveness probes, the quota classifier, the
session rewind marks and the room's board and promotion invariants.
