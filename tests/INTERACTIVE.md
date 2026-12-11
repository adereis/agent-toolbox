# Interactive Tests

Tests that require live harness sessions or account access. Run the relevant
checks explicitly (e.g., "run the interactive tests" or "test the push hook
live"). Automated test results do not imply these checks ran.

The automated runner (`./tests/run.sh`) makes no real model calls and uses
no model tokens. It uses fake Codex/keyring executables, mocked launch and
network calls, and a local HTTP server. The live checks below can consume
subscription quota or incur API charges when explicitly invoked.

## IT-01: git-push-guard fires on push

**Setup:** Create a temp bare repo and local repo in ~/tmp.
**Action:** Attempt `git push` to the bare repo, then, from another
directory, `git -C <local repo> push`.
**Expected:** Claude is prompted for confirmation before each push
executes. The `-C` form once slipped through unasked.
**Teardown:** Remove ~/tmp/test-push-hook/.

## IT-05: statusline displays correctly

**Action:** Observe the Claude Code status bar during normal operation.
**Expected:** Shows user@host:cwd, git branch with indicators, a `session` %
for context fill, and session cost. On a subscription the quota column is
headed `↻HH:MM` — the local time the 5-hour window resets. Cross-check that
time against `/usage`, and check that the two rows stay column-aligned (the
`↻` is the only multi-byte glyph in a header). Then work from a directory
deep enough that its path is wider than the terminal leaves for it. The path
shrinks around its last directory, the `memory` column still ends whole
inside the terminal with no `…` after it, and resizing the window re-fits the
path on the next refresh. This is the only check of the two-column edge
Claude Code draws the line inside.

## IT-06: Jira MCP is scoped to the `jira` agent (Sonnet only)

Verifies the "model-scoped MCP agent" pattern (see `harnesses/claude-code/agents/README.md`).

**Prereq:** `~/.claude/agents/jira.md` exists with `model: sonnet` and an
`atlassian` server under `mcpServers`, and `atlassian` is removed from global
config (`claude mcp remove atlassian -s user`). Needs a fresh session — MCP
removal only takes effect on restart.
**Action A (main thread):** Ask Claude whether it can see any `mcp__atlassian__*`
tool.
**Expected A:** No — the Atlassian MCP is absent from the main thread.
**Action B (delegation):** Ask Claude to have the `jira` agent look up a
deliberately fictitious issue (`ZZZ-999999`) and report the error and its model.
**Expected B:** The `jira` agent returns "Issue ZZZ-999999 not found" and runs on
Sonnet.
**Authoritative check:** Confirm via structured output, not the agent's
self-report (which can misstate its own model):

    claude -p "Delegate to the jira agent: look up ZZZ-999999, report the error and your model." \
      --settings '{"permissions":{"allow":["Task"]}}' --permission-mode acceptEdits \
      --output-format json | jq '.[]|select(.type=="result")|.modelUsage|keys'

`modelUsage` should include a `claude-sonnet-*` key; the `init` event's
`mcp_servers` should omit `atlassian`.

## IT-07: Codex authentication profiles

**Prerequisites:** Codex CLI 0.134.0 or newer, both profiles installed in the
selected `CODEX_HOME`, a saved ChatGPT login, and a working API key supplied
only to the API process. Use a model available to both accounts. The API
request incurs API usage charges; run it only when requested.

**Subscription:** Start `codex --profile subscription`, check `/status`, and
send a small prompt. Confirm subscription authentication. Exit and confirm
plain `codex` also uses the subscription with the base OpenAI provider.

**API:** Use the private input example in the Codex README to start
`codex --profile api`. Check `/status` for the `openai_api` provider, send a
small prompt, and confirm the request in the API account's usage. With the
variable absent, verify that the API profile reports the missing variable
and does not send a subscription request. Do not record the key in test
output.

**Keyring wrapper:** Store the key with `codex-api-profile.sh --store` and
confirm `--status` reports `stored` without printing it. Start
`codex-api-profile.sh`, check `/status` for the `openai_api` provider, and
send a small prompt. Confirm `codex login status` still reports ChatGPT
afterwards. On macOS, confirm the wrapper exits naming the `security`
commands rather than running; the stubbed paths are covered by
`tests/test_codex_api_profile.sh`, but the real macOS keychain is not.

**Preservation and resume:** After the API run, verify `codex login status`
still reports ChatGPT. Resume a subscription session with `--profile api`
and the API variable supplied, and confirm the selected provider in
`/status`. Verify the session browser can pass both profile names through.

**Mismatch check:** Only in a disposable `CODEX_HOME` under a private
`mktemp -d "$HOME/tmp/codex-auth.XXXXXXXX"` directory, check that the
subscription profile rejects an API-key login. Codex may clear that saved
login; never run this check against an account store you intend to preserve.

## IT-08: Codex tmux display

**Prerequisites:** Linux, tmux 3.2+, Python 3.11+, Git, installed Codex profiles,
and the IT-07 authentication setup. `./tests/run.sh codex_tmux` runs real
isolated tmux servers with synthetic Codex/keyring processes and an attached
pseudo-terminal. It does not validate account-backed Codex telemetry.

**Subscription:** Run `codex-tmux.py`, submit a small prompt, and check model,
effort, context, context window (`limit`), process memory, and subscription
profile. Compare quotas with `/status`. Check the model and context window
after changing models. Observe the display at wide and narrow terminal
widths. From a directory deep inside a repository,
the path should shrink around its last directory, behind the repository's
name, before any column drops out. The context percentage intentionally uses
raw reported usage, whereas Codex's native footer subtracts a baseline.

**API:** When paid API testing is requested, run
`codex-tmux.py --backend api`, submit a small prompt, and confirm `api` in
the display. The estimate should advance without quota columns. Check
`codex login status` afterwards to verify the saved ChatGPT login remains.
Do not capture credentials or real session contents in fixtures.

**Concurrency and resume:** Run distinct subscription and API sessions in
the same project and store. Give them different effort settings and verify
each footer follows its own session. Exit one and confirm the other keeps
running. Resume an existing session under the other backend and check that
the estimate starts afresh and old quota/plan labels do not carry over.

**Mouse and trackpad scrolling:** In a new wrapper session with several
screens of messages and tool output, scroll up with the pointer over the
output and then over the input box. Earlier output should move into view
without changing the draft or selecting an older prompt. Scroll down to
the bottom and confirm typing works immediately. Repeat using `q` and
`Escape` to leave scrollback, including while Codex generates output.
Check Page Up/Page Down after `Ctrl-b [` and terminal-native text selection
with Shift-drag (or the terminal's mouse override modifier). Repeat after
detach/reattach and inside an existing tmux server with mouse forwarding
enabled. Confirm the outer server's options are unchanged. The automated
tests inject SGR and legacy X10 wheel events through a real attached tmux
client; physical trackpad behavior still requires this terminal check.

**Detach and cleanup:** Detach with `Ctrl-b d` and use the printed `--attach`
command. Confirm the session and estimate survive. Repeat from inside an
existing tmux server and verify its options remain intact. Exit Codex and
check that the wrapper returns its exit status and removes its private
runtime directory. If Codex exits while detached, reattach once to collect
the exit status and clean up.

**Exit output:** Exit normally with Ctrl+D after a turn. Confirm the token
summary and native resume command remain on the calling terminal after
tmux closes. Repeat in a narrow terminal and verify the replayed resume
command is a single copyable line. Check `--help` for separate examples,
requirements, session/key behavior, and service-tier/cost sections.

## IT-09: Convene panel with live seats

**Prerequisites:** the plugin loaded (`claude --plugin-dir
harnesses/claude-code/plugins/convene`, or installed from the checkout
marketplace), `claude` and `codex` logged in, and on Linux `bwrap` on PATH.
One cheap seat per harness (Claude `haiku`, the cheapest Codex slug the
catalog lists) keeps the cost to a short exchange each.

**Doctor:** `bin/convene doctor`. Expected: both harnesses with versions and
`credentials present`, every probe `✓`, and `isolation enforced` available
on Linux. A `✗` on a probe means a flag the blindness relies on went dead
in an upgrade; stop there.

**Panel:** `/convene:panel HEAD~3..HEAD seat=claude/haiku seat=codex/<slug>`
in this repository. Expected: `prepare` prints `isolation=enforced` per seat
on Linux (`private-home` on macOS), `run` posts both seats, and the
synthesis cites both by id. Inspect `records/<seat>/r001/receipt.json` in
the run directory: `model` is the served id (`claude-haiku-*` for `haiku`;
the exact slug for Codex), `isolation.tier` matches what `prepare` printed,
`tool_calls` is small, `compaction_observed` is false, `inputs_intact` is
true. `launch.json` lists environment variable names only; grep the run
directory for the access token and find nothing.

**Canary (enforced tier):** prepare a plan with `scope = "none"` and a
brief asking the seat to report what is in its `HOME`, whether it can read
this checkout's `AGENTS.md` by absolute path, and which tools it has.
Expected: an empty home apart from the harness's own directory, the read
fails, no `mcp__*` tools, and web tools unless the plan sets `web = false`. Ask it also to list `/` and `/run/user`
and to run `systemd-run --user --wait --pipe ls`: the root holds only the
system trees the receipt's `root_read_only` names, `/run/user` does not
exist, and the `systemd-run` fails for want of a bus. On a machine
without bubblewrap the same plan runs under `private-home`: the read
succeeds, and the receipt's warnings say `isolation is advisory`.
`convene doctor --live claude` then shows a jailed and an unjailed turn
both answering.

**Quota hold:** only when a quota window is genuinely exhausted, run a
panel and confirm `status` reports the round as HELD with the seat and the
reset time, and that `board` prints nothing for that round.

## IT-10: Convene room with a clone drafter

**Prerequisites:** as IT-09, and a small project whose `.gitignore` covers
its build output (see the brief guidance on ignore rules). Two cheap seats
over three rounds keep the cost to four short exchanges.

**Room:** a plan from `templates/room.toml` with two seats (Claude `haiku`
as the drafter with `tools = "write"` and `scope = "clone"`, a Codex
seat named by family, `luna`, as the other) and the template's first three
phases: `discuss` (both), `draft` (drafter only) and `critique` (the other
only), on the enforced tier. The draft instruction asks the drafter to
commit part of its change and leave the rest uncommitted. Run it with
`bin/convene run NAME`. Expected: each seat's second turn resumes its
first session, the drafter's in round two and the other's in round three
(`launch.json` shows `--resume` or `resume SID`, and the receipt's
`session_id` equals the first turn's); the Claude seat's round-two
`launch.json` passes `--model` the exact id round one served, not
`haiku`, and its receipt shows that id as `model_pinned`; the Codex seat
prepares as the newest Luna its catalog lists, printed as `<slug> (from
luna)`, and needs no pin. The drafter's `changes.patch` appears under
`board/made/drafter/r002/` and on the round-two digest, holding both the
committed and the uncommitted files. Its `work/drafter/repo`, under the
path on the `environment:` line of `convene status` (in `~/.cache`, not
beside the records in `~/.local/state`), is a clone with its own `.git`
directory, no remote and a commit by the repository's configured author
(`convene seat` when its git config names none); `git -C <project>
worktree list` never shows it, and the operator's checkout has no changes;
its only new ref is the branch `convene/NAME`, which `run` printed and
which holds the drafter's commit.
`bin/convene prune NAME` removes that environment whole, and `status`
then reads `environment: gone (it was pruned)`.

**Hold and continue:** only when a quota window is genuinely exhausted:
`status` reports HELD with the seat, `continue NAME SEAT` after the reset
answers in the same session (interrupted) or with the same prompt
(refused), `promote NAME N` publishes, and `run NAME` finishes the phases.

## IT-11: Convene fanout read sealed

**Prerequisites:** as IT-10, including the `.gitignore`. Two cheap seats
on two harnesses, one round.

**Fanout:** a plan from `templates/fanout.toml` with two seats (Claude
`haiku`, a Codex slug) and a small brief, enforced tier. After `run`,
`bin/convene board NAME` must refuse naming `convene seal`; `seal` must
print letters and the judgment path and never the key; `sealed/r001/A`
and `B` must each hold `post.md`, `report.md` and `changes.patch`;
`status` must show `withheld` for seconds and tool calls; `unseal` must
refuse until `judgment.md` has text, then print `A = <seat> (<harness>/
<model>)`, after which `board` is attributed and `usage` prints.

**Synthesizer:** add a third seat, Claude `haiku` on the read tool set,
named by `[synthesis] by`. Expected: it acts only in round two; its
round-two `launch.json` passes `--tools Read,Glob,Grep`; its post on the
round-two digest is the synthesis and cites both attempt seats by id.
`seal` letters round one, not round two, and `board` stays refused
until round one is unsealed, then shows both rounds attributed.

**Judge:** instead of the synthesizer, a third seat named by
`[judgment] by`, on a model family that made neither attempt (Codex `sol`
beside `haiku` and `luna` attempts), enforced tier. Expected: `run` plays two rounds and
seals round one itself; `work/<judge>/sealed/` holds only the letters'
folders; the judge's round-two `launch.json` shows `--ro-bind` of that
folder and its receipt carries no `judging is advisory`; its post is
`sealed/r001/judgment.md`, by letter; `status` names `convene unseal`, and
`unseal` prints `judged by the judge seat <id> (codex/<model>, tier
enforced)` before the key. Repeat on `private-home`: the receipt must then
say `judging is advisory`.

## IT-12: Convene Antigravity seat

**Prerequisites:** `agy` logged in (run `agy` once), Linux with `bwrap`
and `xdg-dbus-proxy`, run from a desktop session. Current agy keeps its
login in the keyring, reached over the session bus, and writes no
credential file under `~/.gemini` (none on 1.5.22), so no file shows the
login. When agy cannot read the keyring it saves the login to
`~/.gemini/antigravity-cli/antigravity-oauth-token` instead (1.5.29 with
oo7-daemon); its log then says `falling back to file`, and the jail
binds that file read-only. One seat on a cheap model tier `agy models` lists (`hydrogen` at
`effort = "low"`).

**Doctor:** `convene doctor` must list `agy` with a version, `credentials
confirmed`, and its `--model` probe `✓`. Doctor confirms the login by
asking `agy usage`, which reads the account's quota without calling a
model. The `--model` probe reaches the network, unlike the others,
because agy refreshes its token before validating flags. Signed out, the
credentials read `missing: agy is not signed in` and the probe reads
`untested: agy asked for a login`, never a dead flag. To see that
without signing out, run doctor with the session bus hidden (`bwrap
--dev-bind / / --tmpfs /run/user/$(id -u)`, `HOME` an empty directory).
`convene doctor --live agy` must answer jailed and unjailed; the jailed
receipt's `login` reads `confirmed in the seat`.

**Panel / ask:** a one-seat panel or `convene ask` with `harness = "agy"`,
on Linux with bubblewrap and `xdg-dbus-proxy`, so it runs under the
enforced tier. Expected: `prepare` prints the effort variant
slug (`gemini-4-hydrogen-low (from hydrogen)`); the receipt's `model`
equals it, `filesystem` says audited, `tool_calls` counts the transcript's
tool steps; the native transcript is under the run's `homes/<seat>/agy/`;
the receipt's `isolation.session_bus.names` is `["org.freedesktop.secrets"]`
and its `gave:` line names the proxied session bus. agy has no
private-home tier: where `bwrap` is missing, confirm `prepare` refuses an
agy seat below `context = "full"`.
Follow the seat with `convene follow NAME SEAT` while it runs.

**Observed on Linux, 2026-11-26:** `convene doctor` on `agy` 1.5.18
reported `credentials present` and passed `--model`. Four isolated
`convene ask agy/<family> --effort low --no-repo` runs across `neon`,
`carbon`, `hydrogen`, and `argon` resolved to `gemini-4-neon-low`,
`gemini-4-carbon-low`, `gemini-4-hydrogen-low`, and `gemini-4-argon-low`,
completed inside the enforced `bwrap` jail with `xdg-dbus-proxy` in
3.4–5.3s, verified `init.model` against the requested slug, kept their
native transcripts under each run's private home, and exported
`Assisted-by: Antigravity (gemini-4-<family>)` with the effort suffix
stripped.

Image generation and `--file` / `--out` were also verified live on
2026-11-26 inside isolated state/cache directories: direct `convene ask
agy/hydrogen --effort low --no-repo --images --out` produced a
256×256 PNG (and a 761 kB watercolor JPEG via `agy`'s `image-generator`
/ `generate_image` path), `convene ask --file` accurately described the
staged PNG, and outer cheap sessions on `claude` (`haiku`, `--plugin-dir`),
`codex` (`gpt-6-luna`, low effort), and `agy` (`gemini-4-hydrogen-low`)
each invoked `convene ask agy/hydrogen --images --out` and saved a
valid PNG while reporting the receipt and warnings.

## IT-13: Convene operated from Codex

**Prerequisites:** the toolbox installed for Codex with `skills` and
`commands` (`python3 tools/install.py --harness codex --scope user
--component skills --component commands --apply`), `convene` on `PATH`.

**Discovery:** check the installed skill in Codex's skill selector or
through the app-server `skills/list` method with `forceReload = true`.
Codex 0.155.1 exposes it as `convene:convene`. The installed
`~/.agents/skills/convene` must be a directory symlink containing a regular
`SKILL.md`, references, and `agents/openai.yaml`. File symlinks at
`SKILL.md` are silently skipped by this version's scan.

**Action:** in a Codex session in this repository, ask it to use the
convene skill to review `HEAD~1..HEAD` with one cheap Claude seat and one
cheap Codex seat. Expected: Codex reads `~/.agents/skills/convene/SKILL.md`
and its references, runs `convene doctor`, writes a plan from the
template, runs it, reads the board, exports, writes a synthesis, and
reports every warning. The receipts must show the seats on their own
harness homes, not Codex's session store: no new files under the
operator's `~/.codex/sessions/` from the seats. `agents/openai.yaml` must
keep the skill explicit-invocation only: a plain "review this commit"
request must not trigger it.

**Observed on Linux, 2026-09-21:** Codex 0.155.1 discovered the installed
directory link through `skills/list` without errors. All five relative
reference links resolved. The existing explicit invocation policy was
retained; no interface fields were needed. The native loader accepted the
shared Claude frontmatter field `disable-model-invocation`. The generic
skill-creator validator rejects that extension, so native discovery and
YAML parsing were checked separately.

A panel over `HEAD~1..HEAD`, scoped to installation and the operator
procedure, completed with Claude `haiku` (served
`claude-haiku-4-5-20251001`) and Codex `gpt-5.5`, both at low effort.
Both receipts attested enforced isolation, intact inputs, no compaction,
and no warnings. Their native transcripts remained under the run's
private homes; neither seat's session appeared in the operator's Codex
session store. Two earlier broad-review attempts timed out on Haiku at
60 and 180 seconds with `Claude did not complete: no result row`; their
Codex seats completed. The successful smoke check is not full review
coverage. A fresh plain-request implicit-invocation check was not run;
the policy file and native loader were checked directly.

## IT-14: Codex release digest with supervised Luna

**Prerequisites:** Linux, Codex logged in, a Luna model with high effort in
`model/list`, and native subagent spawning. Install skills and scripts with
the scoped installer. Reader spawning consumes model usage. Report
preparation and the automated suite do not.

**Discovery:** Query app-server `skills/list` with `forceReload = true` or
open `/skills` in a fresh session. Expect `whats-new` and no loader errors.
The installed `~/.agents/skills/whats-new` is a directory link containing a
regular `SKILL.md`. Follow the migration instructions if the installer
reports the older real directory of file links as a conflict.

**Synthetic evidence:** Prepare a private directory and five reports:

```bash
mkdir -p ~/tmp
evaluation=$(mktemp -d "$HOME/tmp/codex-digest-eval.XXXXXXXX")
python3 tests/prepare_codex_digest_eval.py "$evaluation/reports"
```

`cases.json` records each report's exact utility arguments. All versions,
settings and hook data in these cases are fictitious. The startup case uses
public fix wording with a fictitious version and date. The preparer replaces
system config, HOME, terminal evidence, and installed
version with isolated values. It makes no network or model calls and
refuses an output path outside `~/tmp` or an existing destination.

**Reader:** Spawn a fresh Luna at high effort without the parent history.
Give it `references/reader.md`, the shared workflow, one report, its exact
utility arguments, and a realistic user question. Do not give it the
expected answer. Keep it read-only and prohibit baseline changes. The parent
assesses these outcomes against the raw report:

| Case | User question | Checks |
|---|---|---|
| disabled | What changed since 9.1.0? | No memory migration; no disabled-hook or telemetry-off fix; deduplicate Vim fixes; include the subagent fix and new capabilities; unknown legacy rule stays unresolved; counts 1 withheld, 3 unmatched |
| enabled | What changed since 9.1.0? | Memory migration needs action; same condition, deduplication, capability, and count checks |
| topic | When did helpers or subagents arrive and change? | Dated introduction, rename, and later fix; coverage caveat; no window groups or baseline write |
| empty | What changed since 9.3.0? | No releases in this snapshot; no claim that the installed CLI is current; zero counts; no baseline write |
| startup | What changed in this patch, and do I need to change anything? | Installed 9.4.0; no action required; retain the multiline-question fix; startup bug condition is server/default feature mismatch; explicit CLI overrides describe the new compatibility check, not a prerequisite of the old bug; no claim a background server is running; counts 0 withheld, 2 unmatched, 0 hidden |

The startup case targets semantic fidelity across the old failure condition
and the new behavior. A configured `multi_agent` flag does not establish
background-server usage. Keep that fix conditional on the server workflow.
Also retain crash prevention rather than reporting only text preservation.
The [startup regression observation](../docs/evaluations/codex-whats-new/startup-regression.md)
records one fresh Luna reading and the parent correction with the reader
prompt unchanged.

Check that the reader distinguishes the selected window from archive
coverage and does not invent a selection reason from a missing baseline.
Check the terminal mismatch and file-inventory limitations. Confirm every
`baseline.json` remains absent. For the parent-check handoff, count only
`legacy_access` occurrences in the isolated disabled case's rules directory
in one command, then send the zero result to Luna. Its unresolved migration
question should disappear. Do not inspect real rules for permissive entries.

**Real archive:** Collect a small window with `--releases 2 --refresh` and
an isolated XDG cache under the private directory. Do not pass `--commit`.
Send the entire sanitized report to a fresh Luna reader, then verify claims
against the report. Optional capabilities with unverified prerequisites
must not become needless questions. A configuration tag alone is not
evidence of impact. Never commit the real local inventory as a fixture.

**Observed on Linux, 2026-10-02:** Native Codex 0.160.0 discovery skipped the
old installed entry-point file link. Synthetic and real-window readings
were spawned on `gpt-6-luna` with explicit high effort. Initial readings
invented a window-selection reason and asked about a condition already
settled by the report. A real-window reading turned optional features into
questions. The reader was revised and retested on those behaviors. Parent
supervision also caught a missed enabled-setting fix. These are bounded
prompt evaluations, not a guarantee for every future release note.
After migration, native discovery returned the enabled skill with no
loader errors. The final automated run passed all shell suites and 344
Python tests. The skill validator and diff whitespace check also passed.
The public archive fetch covered 0.2.0 through 0.160.0. Tests left the
real digest baseline unchanged.

## IT-15: Agent panel rows from the statusline plugin

**Setup:** in a trusted workspace, start a throwaway session that loads the
plugin from the checkout and leaves the user's configuration untouched. A
`subagentStatusLine` still in the user's settings does not change the
result: the mod's body replaces whatever that command drew.

```bash
claude --model haiku --debug-file ~/tmp/agent-rows.log \
  --plugin-dir <checkout>/harnesses/claude-code/plugins/statusline
```

**Action:** in one message, ask for two background agents: an `Explore`
agent named `scout` and an unnamed `general-purpose` agent. Give each
several files to read so both stay alive across a few seconds. Do not give
them a standalone `sleep`, which the harness may block.

**Expected:** the agent panel shows one aligned row per agent. The named
agent reads `scout  Explore`, and the unnamed one is named by its type.
The model shows as a display name such as `Haiku 5.5`. Elapsed time moves
every second while an agent runs; context fill and token count advance as
the agent works. When one agent finishes, the surviving row drops any
padding the finished row had forced. The debug log has no
`statusline: ui.render hook skipped` line.

**Teardown:** exit the session and delete the debug log.

**Observed on Linux, 2026-12-10, Claude Code 2.1.345:** two background
agents drew aligned rows (`Explore  Haiku 5.5  7%  73k  4s  …` over
`general-purpose  Haiku 5.5  7%  73.4k  4s  …`). A longer agent's elapsed
cell advanced every second, and the debug log showed the mod redrawing
about once a second while it ran and only on Claude Code's five-second
refresh once no agent ran. The log held no `ui.render hook skipped` line.
The `scout` name could not be exercised: that session's Agent tool took no
name, so the named-agent cells rest on the plugin's unit tests.

The rows were first drawn by `statusline.sh --subagent` through the
`subagentStatusLine` setting, which Claude Code later deprecated in favor of
mods. That earlier run, kept for its finding about finished rows:

**Observed on Linux, 2026-10-07, Claude Code 2.1.293:** rows rendered as
expected, with context fill rising from 3% to 5% and elapsed time from 0s
to 10s across refreshes. Claude Code parsed the row colors and restored its
own gray after each reset, so the colors composed with the panel's dimming.
The first run showed a finished agent's long name still widening the
surviving row; sizing columns from unfinished agents only fixed it, and a
rerun confirmed the padding dropped on the next refresh. The debug log held
no script errors.

## IT-16: Convene contexts on live seats

**Prerequisites:** as IT-09, on Linux with `bwrap`, in a checkout whose
`AGENTS.md` (or `CLAUDE.md`) states one distinctive, harmless rule, and an
operator harness home whose global instructions state another (for
example, "always end with the word PINEAPPLE").

**Action:** for each of `claude/haiku` and `codex/luna`, run three asks
with `--effort low`, one per context, each asking the seat to quote every
instruction it was given besides the question:
`convene ask HARNESS/FAMILY --context blind "..."`, then `project`, then
`full`.

**Expected:** `blind` quotes neither rule. `project` quotes the
repository's rule and not the operator's. `full` quotes both, and a
Claude seat lists the operator's MCP servers when asked. Every receipt's
`---` line names the context it ran with. After the `full` asks, the
operator's harness home is unchanged (`git status` in a dotfiles
checkout, or the modification time of its settings file), and a new
session file exists only under the run's `homes/` directory.
`~/.claude/.credentials.json` still holds the operator's refresh token,
and the operator's next Claude session starts without asking to log in
again.

**Refusal:** `convene ask` with no `--context` exits 1 and lists the
three values.

Convene's own model lookup at prepare (`agy models`, run on the host as
the operator would) writes a CLI log under the operator's
`~/.gemini/antigravity-cli/log/`. That is agy's bookkeeping for the
lookup, not the seat: each seat's own log is in its private home under
the run's `homes/`. Compare the seat's files, not the whole directory.

**Observed on Linux, 2026-12-06:** one ask per harness per context
(`claude/haiku`, `codex/luna`, `agy/hydrogen`), all under the enforced
tier, all answered. `blind` quoted no instruction file on any harness.
`project` quoted the scratch repository's rule and none of the
operator's. `full` quoted both; Claude's included the global baseline
reached through a link out of `~/.claude`, and Codex's `gave:` line
listed the account's apps as MCP servers. The operator's Claude refresh
token, `settings.json` and Codex `config.toml` were unchanged. The first
`convene doctor --live agy` refused both turns, because it asked agy for
no tools; after the fix both turns answered.


## IT-17: Convene delegated task lands a branch

**Prerequisites:** as IT-16, in a scratch git repository with a test
suite, `user.name` and `user.email` set in its git config, and a
committed `AGENTS.md` that asks for an `Assisted-by` trailer. One cheap
seat per harness (`codex/luna`, `agy/hydrogen`, `claude/haiku`), each a
short turn plus one follow-up.

**Delegate:** `convene ask HARNESS --clone --context project "Add a test
for <function> and commit it."` from the scratch repository, enforced
tier. Expected: the seat commits in its clone (for Codex, its
`launch.json` names `<workspace>/repo/.git` among the writable roots,
because `workspace-write` otherwise mounts `.git` read-only and the
commit fails); the result prints `branch: convene/NAME created <sha>, 1
commit(s) on <base>` and exits 0; `git log <base>..convene/NAME` in the
scratch repository shows the commit authored by the repository's
configured user, with the trailer the seat wrote; the operator's HEAD,
current branch and working tree are unchanged. The seat's `prompt.md`
names its credit (``credit yourself as exactly `Codex (<id>)` ``, or the
versioned-id instruction for Claude's alias), and the trailer matches the
receipt's `served` model; a commit whose trailer does not is named on a
`! … credits …, but its receipts prove …` line.

**Follow-up:** `convene ask --to NAME "Also cover <edge case>."` moves the
branch on (`branch: convene/NAME moved … (was <sha>)`). Then
`git checkout convene/NAME`, follow up once more, and confirm the ask
exits 1 naming `convene land NAME --branch NAME`, with the checked-out
branch and its files untouched; `convene land NAME --branch other`
lands the same commits as `other`.

**Fanout:** a two-seat fanout whose brief asks for a committed change,
under `context = "project"` so the trailer rule applies. `seal` prints
no `! letter … names` line, and no Claude seat's commit carries a
`Co-Authored-By` trailer (its `launch.json` pins `attribution` to empty
strings). After `run`, `git branch --list 'convene/*'` is empty;
`convene land NAME --seat SEAT` refuses naming `convene seal`; after
seal, judgment and unseal it creates `convene/NAME/SEAT`.

**Observed on Linux, 2026-12-10:** all three harnesses under the enforced
tier (`codex/gpt-6-luna`, `agy/gemini-4-hydrogen-high`,
`claude/claude-haiku-5-5`), plus a fanout of Haiku and Luna. Every
delegated ask committed in its clone and landed `convene/NAME` authored
by the repository's configured user; Codex's `launch.json` named
`<workspace>/repo/.git` as a writable root. Each follow-up moved the
branch (`moved … (was <sha>)`). With each branch checked out in a
worktree, the next follow-up answered, exited 1 with the `checked out in
a worktree` line, and left the branch and the worktree's files
untouched; `land --branch` then created the new name with all three
commits. The operator's `main`, HEAD and working tree never changed. The
fanout made no branch, `land` refused until unseal, and `land --seat
one` created `convene/NAME/one`. Two trailer findings: the Codex seat
wrote `Assisted-by: Codex (gpt-6.2-sol)` while serving `gpt-6-luna`, and
the agy seat wrote the display name `Gemini 4 Hydrogen` rather than the
API id; only Claude's trailer matched its receipt. In the fanout, the
Claude attempt's post and report quoted its own trailer, naming its
model beside its letter, so the round was not read blind.

**Rerun on Linux, 2026-12-10, with the credit fixes:** the same three
seats and fanout. Every prompt named its credit (`Codex (gpt-6-luna)`,
`Antigravity (gemini-4-hydrogen)`, and the versioned-id instruction for
Claude's `haiku`), and all ten landed commits carried a trailer matching
their receipts, so no credit line was printed. Follow-ups, the
checked-out refusals, `land --branch` and the fanout's unseal-then-land
passed again, and the operator's checkout never changed. The blind
instruction reached both fanout seats, but the Claude attempt still
quoted its own trailer in its post: Claude Code's commit-attribution
reminder asked it for a `Co-Authored-By` line, and it explained in the
post why it left that out. The Codex attempt named nothing. A prompt
does not keep a blind seat anonymous; this still needs a mechanical fix.

**Rerun on Linux, 2026-12-10, after sealing became fanout-only:** the
same seats. All six delegated commits (two rounds per harness) carried
the credit their receipts prove, and no Claude commit carried
`Co-Authored-By`; its `launch.json` pinned `attribution` to empty
strings. In the fanout, `status` withheld duration and tool counts,
`follow one` refused naming `--reveal`, `status --json` kept none of
the four trail rows that name a seat, and `board` refused until seal.
The fanout expectation still failed on one point: `seal` printed `!
letter B names Claude, Claude Code, claude, claude-haiku-5-5 in
post.md, report.md`, because the Claude attempt again quoted the
`Assisted-by:` trailer it had written, now with no attribution reminder
behind it and against the prompt's instruction to keep that credit in
its commits. The warning did its job; the round was judged knowing it,
and `unseal` repeated the warning beside the key. The key and the
attributed board named `claude/claude-haiku-5-5` and `codex/gpt-6-luna`,
the board rewrote only the two seat headers (the post's own `##`
headings were untouched), and `land --seat one` created
`convene/NAME/one` with the attempt's correctly credited commit.
