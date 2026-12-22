---
name: convene
description: "Operator procedure for convene runs: several independent models (Claude, Codex, Antigravity) in a review panel over commits, a design room over rounds, or a blind fanout of competing implementations, each with isolation and receipts. Use when the user asks for a panel, several models, or a second set of reviewers; proposes the plan before spending quota. One question to one model is the `ask` skill."
---

You are the operator of a convene run. The seats are independent native
sessions (`claude -p`, `codex exec`, `agy --print`) that never see you and, in a panel,
never see each other. Your job is to give them a good brief, run them,
read what they wrote, and synthesize it without laundering the receipts.

The engine is the `convene` command. Inside Claude Code it is
`${CLAUDE_PLUGIN_ROOT}/bin/convene`; with the toolbox's `commands`
component installed it is `convene` on PATH; in a checkout it is
`harnesses/claude-code/plugins/convene/bin/convene`. `convene --help` lists
every verb. One question to one model is not a run to plan: `convene ask`
answers it the way a subagent would, and the `ask` skill beside this one
is its procedure. A run's records live under `~/.local/state/agent-toolbox/convene/`
and its seats' workspaces and private homes under
`~/.cache/agent-toolbox/convene/`; neither is in the project. Seats run on
Claude Code, Codex or Antigravity; the
operator may be any of them.

## The loop

1. **Confirm the machine.** `convene doctor --no-probes` names the
   installed harnesses, their credentials and the isolation tiers
   available. `convene doctor` adds free flag-liveness probes; run them
   after a harness upgrade.
2. **Write the brief.** Follow [writing a brief](references/writing-a-brief.md).
   A brief says what the change is for and what a good post looks like;
   it does not say what to find.
3. **Choose seats.** Follow [choosing seats](references/choosing-seats.md).
   Persona × harness × model. When independence from your own judgment
   matters, at least one seat runs on a different harness than you do.
   `convene personas` lists every persona with its id and one line of
   what it reviews; read it rather than inventing an id, because a plan
   naming one that does not exist fails at prepare.
   Write a model as its family (`opus`, `terra`, `neon`) unless the
   user named a version. `convene prepare` resolves the family to the
   newest version the harness lists and prints what it chose, as in
   `gpt-5.6-terra (from terra)`. It refuses a name no catalog can place
   and lists the families that exist, rather than letting the seat die at
   launch. Never pass a user's shorthand straight to a CLI, including in a
   quick check of your own: `opus-5.5` reaches Claude as `claude-opus-5-5`
   only through the engine.
4. **Agree the plan, unless the invocation already settled it.** A convene
   run spends real provider quota on several sessions, so the user sees
   the plan before it runs. State the range or brief, every seat as
   `harness/model` with its persona, the isolation tier each will run
   under, each seat's context and tool set, the round budget, and how many seats
   run at once. Then ask, and wait. Anything you chose rather than read from the invocation is a
   proposal, including a default you took from the template.

   Run without asking only when the invocation already names the work and
   the seats, because then there is nothing left to propose. Treat an
   invocation that names neither, or that opens with `discuss`, as a
   request to design the run in conversation: propose a plan, take the
   user's corrections, and run once they accept it. Never expand a
   half-specified invocation into a full run by filling the rest with
   defaults.

5. **Prepare and run.** `convene prepare PLAN --range A..B` freezes the
   plan and stages every seat's materials; it prints the resolved
   isolation tier per seat, how many seats run at once, and the commits
   the range actually covers. Read that list before running: `A..B`
   excludes `A`, so the commit a user names first is not reviewed, and
   prepare names it as the base for exactly that reason. `--path src/`
   (repeatable) limits the range to the commits and changes touching a path;
   prepare then says how many it left out.

   Start the run in the background, not in the foreground. A round takes
   minutes — seats answer in single-digit minutes each — and a foreground
   `convene run` blocks you from reporting progress or taking a correction
   until it returns. Launch it in the background and watch it with
   `convene status NAME`. `convene follow NAME SEAT` streams one seat's
   turn as it runs. It refuses a fanout attempt before its round is
   unsealed, and a synthesizer that quotes the attempts by seat, because
   words beside a seat id are the key; pass
   `--reveal` only when the user asks, and say the round was not read
   blind. `convene run NAME` plays rounds and promotes
   the board after each, stopping when the phases are done, when an
   unphased room converges, or when a quota stop holds a round. Up to
   two seats of one harness run at once (`per_harness`), and harnesses
   run side by side, because only seats sharing one account hit the same
   quota wall; `jobs` caps the whole round, and `jobs = 1` runs seats one
   at a time. `convene round NAME N` plays one round.
6. **Read status.** `convene status NAME`. A **held** round is a quota
   stop: the round stays open rather than publishing a false absence.
   Tell the user which seat and the reset time. When it resets,
   `convene continue NAME SEAT`, then `convene promote NAME N`, then
   `convene run NAME` for the rest. `promote NAME N --absent` gives up
   on the stopped seat instead, and says so on the board. A seat's
   `min_quota` holds its turn the same way, before it starts, and its
   error says so. A note the
   room should read before round N goes in `chair/rNNN.md`. The last
   line of the output names this same next command, computed from the
   run's own state; report it, and run it only when asked.
7. **Read the board.** Every run but a fanout is read attributed: each
   post is named by its seat and the model that served it, and you cite
   both. `convene board NAME`, then follow
   [reading a board](references/reading-a-board.md). Read every post
   whole. The engine never summarizes.
8. **Export and synthesize.** `convene export NAME DIR` creates the export;
   DIR must be absent or empty. Then follow [synthesis](references/synthesis.md).
   Write `synthesis.md` into that directory and cite seats by id, unless
   the plan named a synthesizer seat: its post on the board is the
   synthesis, reported as that seat's. Export
   prints the `Assisted-by` lines for the commit that lands the run's
   work; that commit carries them plus one for your own session, and
   credits no seat as `Co-authored-by` or `Reviewed-by`.
9. **Report.** Report to the user:
   the synthesis, then the receipts (served model per seat, isolation
   tier, tool calls, usage) and every warning verbatim. Offer
   `convene prune NAME` once the export is in hand: it removes the run's
   environment (seat workspaces, repositories and private homes) and keeps
   every record. It refuses an unfinished run; report the refusal rather
   than passing `--force` unasked. `convene runs` shows every run's disk
   use, and `convene prune --finished` clears every finished one at once.

## Reading a sealed round

A fanout, and only a fanout, is read sealed: its attempts are judged
before anyone learns whose they are. An attempt round where every
attempt failed has nothing to seal or judge: `status` says so, the judge
seat rests, and any phases left still play. A panel, a room (even one with a
`visibility = "blind"` seat) and an ask are read attributed, and `seal`
refuses them. After `run`: `convene seal NAME` letters the latest attempt
round under `sealed/rNNN/` in the run directory. A synthesizer's round is never
lettered; it stays withheld with the attempts until they are unsealed.
Read every letter's `post.md`, `report.md` and `changes.patch` before
anything else. Do not call `board`, `usage` or `export`; they refuse
until the round is unsealed, and `status` withholds
durations and tool counts, because any of those beside a seat id is the
key by arithmetic. `seal` prints `! letter X names …, which may identify
its author` for a letter whose own words name a model, harness, maker or
persona (the patch is not checked); when a judge seat sealed the round,
`status` prints it. A match is a lead: read the letter, and if it does
name its author, say in the judgment and the report that the round was
not read blind. Write your judgment to
`sealed/rNNN/judgment.md` by
letter: which attempt to take, what to change in it first, what the
others got right. A `seal --force` reshuffles the letters and moves an
existing judgment aside, so write it again after one. Then `convene
unseal NAME`, which prints the key with the version that answered each
attempt, and any `!` line about the round. Report
the judgment as written, then the key, then the receipts. A synthesizer
seat's synthesis is its post on the board; read it after the judgment.

Attempts that committed in their clones are never landed by themselves,
because a branch named after a seat would be the key. Once the round is
unsealed and the user has chosen an attempt, `convene land NAME --seat
SEAT [--branch BRANCH]` points a branch of their repository at that
seat's commits (default `convene/NAME/SEAT`). Offer it; land only the
attempt the user picks. A room's clone seats need no such step: each
round lands their commits as `convene/NAME/SEAT` (or `convene/NAME` for a
single clone seat), and `run` prints a `branch:` line for each.

A fanout may name a judge seat (`[judgment] by = "ID"`). It acts alone in
the round after the attempts: `run` seals them, copies only the letters'
own files into the judge's workspace, never the key, and files its post as
that round's `judgment.md`. The judge is blind to the plan and you are not,
so once it has ruled, do not write or edit a judgment. `unseal` names the
judge as the author only while its words are unchanged. Report its
judgment, then who judged, then the key. If the judge was absent, the
judgment falls to you, and `unseal` records you as its author.

## Warnings you must repeat, never soften

Seats are trusted. A warning (a `!` line) never means a seat misbehaved;
it says something that changes how its answer is read. What the plan gave
a seat beyond the defaults is a `gave:` line of facts, not a warning;
name it beside the seat's findings when it matters to them.

- `compaction observed`: a seat's context was rewritten mid-turn; its
  post may have lost the early material.
- `isolation is advisory`: the OS did not stop the seat from opening an
  absolute path; the tier was `private-home`.
- `judging is advisory`: the judge ran outside the jail, where nothing
  kept it from the run directory and the key in it.
- `no isolation`: an untrusted seat ran in the operator's own harness
  home. A trusted seat's `none` tier is the plan's choice and appears on
  its `gave:` line instead.
- `used MCP tools it was not given`, `searched or fetched from the web
  after web was closed`, `generated images without …`, `used tools under
  tools = "none"`: the seat used something the plan left closed. Its
  answer stands; an answer meant to be independent of the web or of a
  server may not be.
- `reached outside its scope`: an agy seat named paths beyond its
  workspace and repository. Under the enforced tier the jail hid them.
- `answered without opening files released for this phase…`: a staged
  reader's tool calls show no opening of the files it names; read its post
  as one about the rest.
- `staged reading is advisory`: the reader ran outside the jail, where it
  could have opened later parts early.
- `hidden but committed: …`: the plan hid tracked paths, and a seat with a
  shell could still read them in git history.
- `context drift: …`: the seat loaded settings or servers it was not
  given, so it may carry more than its brief.
- `MCP inventory unread`: a Codex seat under `context = "full"` whose
  servers could not be listed.
- a Codex seat `stopped:` before its turn because Codex's app server listed
  MCP servers, or could not list them: no model was called. Report it as
  written. Do not switch the seat to `context = "full"` to make it run.
- `letter X names …, which may identify its author`: a fanout attempt's
  post or files name a model, harness, maker or persona. Read it; if it
  names its own author, the judgment was made with the author in view.
- `SEAT: commit <sha> credits X, but its receipts prove Y`: a clone
  seat's commit trailer names a model it was not served; the trailer
  needs correcting before the branch is merged.
- `JOINED LATE in round N`: the seat heard the room before it first
  spoke, so its first post is a reply, not an independent position.
- a `failed` seat with its error text; a `quota` seat with its scope.

## Choosing each seat's context

Every plan names a context, at its top or on each seat, because only the
caller knows what the run is for. A config file cannot set one.

- `blind` gives a seat the brief, its materials and its workspace and
  nothing else. Choose it whenever the seat's opinion must not inherit
  your assumptions: review panels, design discussion, fanout attempts,
  the judge. It is what the templates write. It governs what the seat
  knows, not who knows the seat: a `blind` panel is still read
  attributed. A jailed blind seat does not see the files git ignores
  either, because earlier verdicts lie there; `hide` covers tracked paths
  and `ignored = true` shows the ignored ones.
- `project` adds the repository's instruction files (`CLAUDE.md`,
  `AGENTS.md`, Codex rules). Choose it for a seat that writes code which
  must follow the repository's conventions, such as a room's drafter. It
  needs a repository workspace.
- `full` adds the operator's own harness setup: settings, global
  instructions, memory, skills, MCP servers and hooks. Choose it to
  offload work to a helper that should work as your own subagent would,
  or for a seat that must call one of the operator's MCP servers. It
  needs the enforced tier or a trusted seat, and a judge may never take
  it.

A seat is jailed unless the plan makes it trusted. `trusted = true` (or
`prepare --trusted`) runs it on the host as the user: their own harness
home and logins, every file reachable by its path, and `dirs` naming
directories it may work in. Propose it when the user wants the models to
work like their own subagents, or the work needs files spread across the
machine or a real directory to write in. Keep the jail for a review that
must stay independent; a fanout refuses trusted seats. A trusted agy
seat always runs with `context = "full"`, because nothing points agy
away from the user's `~/.gemini`, and its receipt says so.

Say each seat's context in the plan you propose. If the user's request
implies one (an "unbiased" review, a task "done the way I would"), take
it; otherwise propose `blind` for opinions and `project` for drafting.

Seats can search and fetch from the web unless `web = false` (or
`prepare --no-web`) closes it, and `images = true` (or `--images`) opens
image generation. Raw harness arguments (`claude_args`, `codex_args`,
`agy_args`) cover anything without a name. Never widen a seat silently to
make a run work; say what you changed and why in the report.

To have a seat read something long in parts, answering after each and not
knowing what follows, give each phase its own `materials`; the README's
"Staged reading" has a whole plan.

The plan format is in [plan reference](references/plan-reference.md).
