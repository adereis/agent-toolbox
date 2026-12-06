---
name: ask
description: "Ask another model's own CLI session a question or generate/inspect an image, as you would a subagent: Codex (\"ask codex sol\", terra, luna), Claude (\"ask opus\", fable, sonnet, haiku), Antigravity (\"ask agy\", \"ask gemini\", neon, carbon, hydrogen). Use when the user names one of those to ask, consult, get a second opinion, inspect an image, generate an image, or follow up with. Runs `convene ask`, an isolated native session with a receipt."
---

# Ask another model

`convene ask` is the subagent call for other harnesses. It starts one
independent native session (`codex exec`, `claude -p` or `agy`), gives it
your question, and prints its answer. You choose how much context it
carries on every ask, from the question alone to the operator's whole
setup. The seat can search the web and reads the repository read-only.
A receipt says which model
was actually served and how the seat was isolated. Follow-ups resume the
same session, so the seat remembers the conversation.

The engine is `convene`. Inside Claude Code it is
`${CLAUDE_PLUGIN_ROOT}/bin/convene`. With the toolbox's `commands`
component installed, `convene` is on PATH. In a checkout it is
`harnesses/claude-code/plugins/convene/bin/convene`. `convene ask --help`
has the full usage.

## Naming the seat

The user names a harness and maybe a model family. Pass it as
`HARNESS/FAMILY`:

| The user says | Seat |
|---|---|
| codex, ask codex | `codex` (its default family) |
| codex sol, sol, terra, luna | `codex/sol`, `codex/terra`, `codex/luna` |
| claude, fable, opus, sonnet, haiku | `claude/fable`, `claude/opus`, `claude/sonnet`, `claude/haiku` |
| agy, antigravity, gemini | `agy` (its default family, `neon`) |
| neon, carbon, hydrogen | `agy/neon`, `agy/carbon`, `agy/hydrogen` |

Name a family, never a version, unless the user named a version. The
engine resolves the family to the newest model that harness lists and
prints what it chose, as in `gpt-6.1-sol (from sol)`. It refuses a name
no catalog can place and lists the families that exist; report that
rather than guessing another. agy's catalog changes often (Flash and
Argon have left it), so a family the user names that it no longer lists
is refused the same way. Bare `gemini` is ambiguous in the catalog
across Neon, Carbon and Hydrogen, which is why the table maps a bare
"ask gemini" to `agy`.

## Choosing the context

`--context` is required on every new ask. It decides what the seat knows
besides your question, and only you know which answer fits the call.

| `--context` | The seat also loads | Choose it when |
|---|---|---|
| `blind` | nothing | you want an opinion that does not inherit your assumptions: a second opinion, a review, a check of your reasoning |
| `project` | the repository's `CLAUDE.md`, `AGENTS.md` and Codex rules | the seat should follow the project's conventions, without the operator's personal setup |
| `full` | the operator's settings, global instructions, memory, skills, MCP servers and hooks, plus the project's files | you are offloading a task the way you would to your own subagent, or the seat must call one of the operator's MCP servers |

For example, "ask opus whether this design holds up" is `blind`, and
"have codex write the tests for this module like I would" is `full`. If
the user's words do not settle it, choose `blind` for an opinion and
`project` for work in the repository. `project` needs the repository, so
it does not combine with `--no-repo`. A follow-up keeps its ask's
context.

## Writing the question

The seat sees none of this conversation. Write the question the way you
would brief a subagent:
- say what you need answered and why;
- name the files, commits or commands it concerns;
- say what you already know or have ruled out.

When the user wants an independent view, leave your own conclusion out,
because a seat handed your hypothesis tends to confirm it.

The seat runs at the project's git top level and can read the working
tree, uncommitted changes included. Outside a git checkout it gets no
files at all.

The seat cannot see anything else on this machine: not `~/tmp`, not a
scratchpad, not another project. Stage every outside file it needs with
`--file PATH` and refer to it in the question as `materials/NAME`, the
name the seat sees. A question or follow-up that names a host path the
seat cannot see is refused before any model is called, with each path
and its fix listed; correct the question and ask again. A diff you made
for the question is such a file: write it out, pass it with `--file`, and
say `materials/review.diff`.

```bash
convene ask agy --context blind --file ~/tmp/review.diff \
  "Review materials/review.diff for off-by-one errors in the loop bounds."
```

Put a question with quotes, backticks or several
paragraphs in a file and pass `-` to read it from standard input:
`convene ask codex/sol - < question.md`.

## Running it

```bash
convene ask codex/sol --context blind "Is the retry loop in src/net.py bounded on timeout?"
```

A turn takes minutes. Where your harness can run a command in the
background and notify you when it exits, do that and keep working. In
Claude Code that is Bash with `run_in_background`; set no short timeout.
Otherwise run it in the foreground with a timeout of at least ten minutes.
Several asks to different harnesses can run at once.

Options go before or after the seat:
- `--no-repo` withholds the repository.
- `--persona ID` swaps the default `consultant` for a reviewer from
  `convene personas`.
- `--tools none|read|write` sets the tool set. The default is
  `read` (or `write` when `--out` is passed).
- `--file PATH` (repeatable) stages a file (such as an image or note
  outside the checkout) under `materials/` for the seat to read.
- `--out PATH` asks the seat to write `outbox/<filename>`, archives it on
  the board, and copies it to `PATH` once the turn completes.
- `--no-web` closes web search and fetch, which are on by default. Close
  them when the answer must rest on the question and the repository
  alone, such as judging whether a document stands without its sources.
- `--images` enables image generation (`agy` or `codex`; Claude has no
  built-in image generator). Pair with `--out PATH` so the generated
  image is copied back to a path you choose.
- `--effort LEVEL` passes the harness's own effort level.

## Generating or inspecting images

```bash
# Generate an image with Antigravity (or codex) and save it to ./diagram.png:
convene ask agy/neon --context blind --no-repo --images --out ./diagram.png \
  "Generate a clean minimalist diagram of a bubblewrap sandbox."

# Iterate on the image in the same session:
convene ask --to NAME --out ./diagram-v2.png \
  "Make the labels larger and use a light background."

# Inspect an image outside the repository:
convene ask agy/carbon --context blind --no-repo --file ~/Downloads/ui.png \
  "Describe the layout defects in this screenshot."
```

When `--out PATH` is passed, `convene ask` prints `saved: PATH (...)`
above the `---` receipt line and exits `1` if the seat answered without
writing `outbox/<filename>`.

## Reading the result

The output is the answer, then one line starting `---` with the run name,
the served model, the context, the isolation tier and the tool count. A `gave:` line
follows when the seat was given more than the defaults. Then come the
warnings, each a `!` line, then a `next:` line.

The exit status says how the turn ended:
- **0, answered.** Report the answer as the seat's, attributed to the
  served model, for example "Codex (gpt-6.1-sol) says: …". Repeat every
  warning verbatim. A warning never discards an answer: it says what to
  read it with, such as a seat that reached past its scope. Treat the answer as you would a subagent's report:
  check a claim against the code before acting on it.
- **3, held by a provider quota.** Tell the user which seat stopped and
  when the window resets. Retrying spends the user's quota, so run
  nothing more unless they ask. Once it resets, the `next:` line names
  the commands: `convene continue NAME SEAT`, then `convene promote NAME N`.
  After that, `convene board NAME --round N` shows the answer.
- **1, failed or refused.** Report the error as written. A Codex seat
  stopped because its app server listed MCP servers did not call a model.
  Never switch to `--context full` just to make it run. When a seat fails
  to start but the user says its CLI works by hand, run
  `convene doctor --live HARNESS` (two short turns of quota; say so
  first): it plays one turn jailed and one unjailed and shows which
  fails and why.

## Following up

```bash
convene ask --to NAME "And what happens when the timeout is zero?"
```

`NAME` is the run name from the `---` line. The seat resumes its own
session on the same model version, so write the follow-up as the next
message of a conversation, not as a fresh brief. Persona, tools, context,
web, images and files are fixed when the ask starts. Ask again from scratch for a different
seat or a different topic.

## When to use something else

- Several models on the same question, a design discussion, or blind
  competing implementations: that is a convene panel, room or fanout.
  Use the `convene` skill, which proposes the plan before it spends quota.
- A helper on your own harness with your tools and context: use your
  harness's own subagent.

## Housekeeping

Each ask keeps its records under `~/.local/state/agent-toolbox/convene/`
and the seat's private home under `~/.cache/agent-toolbox/convene/`. The
home is what makes a follow-up possible. `convene runs` lists them. When
the user is done with those conversations, `convene prune --finished`
frees the homes and keeps every record; after that, those asks take no
more follow-ups. Offer it; do not run it unasked.
