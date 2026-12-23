# Plan reference

A plan is a TOML or JSON table. `convene prepare` validates it, resolves
every reference and freezes it as `plan.json` in the run directory. The
annotated template is `templates/panel.toml`.

| Field | Default | Meaning |
|---|---|---|
| `schema` | 1 | plan format version |
| `kind` | `panel` | `panel`, `room` or `fanout`; a fanout fixes `visibility = "blind"`, `scope = "clone"`, `tools = "write"` on every attempt seat (a seat that overrides one is refused), and is the only kind read sealed; when it declares no phases its one attempt phase asks for `report.md` |
| `title` | required | shown in status and export |
| `rounds` | 1 | rounds to play; phases must add up to it |
| `post_length` | 400 | words per post; a phase may override with `length` |
| `jobs` | per harness | seats in parallel per round; the default runs each harness's seats independently, up to `per_harness` each, because only seats sharing an account share a quota wall |
| `harness` | `claude` | seat default: `claude`, `codex` or `agy` |
| `model` | the harness's own | seat default; a family (`opus`, `terra`, `neon`) resolves at prepare to the newest version its harness's catalog lists and is frozen there, and a version (`opus-5.5`, `gpt-5.6-terra`, `gemini-4-carbon`) pins; unset means each harness's default family (`opus`, `terra`, `neon`); verified against the served model |
| `effort` | `high` | seat default; harness-specific values |
| `context` | required | what the seat knows besides the brief: `blind` (the brief and materials only), `project` (adds the repository's instruction files; needs `scope = "repo"` or `"clone"`), `full` (adds the operator's settings, global instructions, memory, skills, MCP servers and hooks; needs the enforced tier or a trusted seat, never the judge). Set at the plan's top or per seat, or with `prepare --context`; a config file may not set it |
| `tools` | `read` | seat default: `none`, `read`, `write` |
| `trusted` | `false` | seat default: `true` runs the seat on the host as the operator, under tier `none` (own harness home, logins and files) instead of the strongest tier; a config file may set it; refused in a fanout; a trusted agy seat takes `context = "full"`, widened from an inherited context and refused when the seat names a narrower one (`prepare --trusted`) |
| `dirs` | `[]` | trusted seats only: directories, absolute or relative to the project, that the seat works in; named in its assignment, `--add-dir` for Claude and agy, writable roots for Codex under `tools = "write"`; each must exist |
| `hide` | `[]` | seat default: files and directories of the repository a jailed `repo` seat sees empty, relative to the project; each must exist; a tracked one stays readable in git history unless `.git` is hidden too, and the receipt warns; refused outside the jail |
| `ignored` | `false` under `blind`, else `true` | seat default: whether a jailed `repo` seat sees the files git ignores |
| `min_quota` | none | seat default: the percent (1 to 99) of every quota window that must be exceeded for a turn to start; at or below it the turn is held as a quota stop before any model is called; codex and agy only, and a claude receipt warns that it was not checked; a config file may set it |
| `web` | `true` | seat default: web search and fetch; `false` closes them (`prepare --no-web`); a seat with `tools = "none"` has none |
| `images` | `false` | seat default: image generation (agy, codex; Claude has none unless an MCP server of the operator's makes images under `context = "full"`) (`prepare --images`) |
| `visibility` | `board` | seat default: `board` or `blind` (never reads the board, so its position stays independent; read attributed except in a fanout); matters from round 2 |
| `scope` | `none` (`repo` for a panel, and for an ask in a checkout) | what files the seat sees: `none`, `repo` (the repository read-only), `clone` (a private clone of it; needs `tools = "write"`) |
| `compaction` | `forbid` | `forbid` pins the whole context window; `allow` lets the harness compact |
| `persona` | none | seat default persona id |
| `per_harness` | 2 | seats of one harness running at once; the cap that protects a shared quota |
| `claude_args`, `codex_args`, `agy_args` | `[]` | raw arguments appended to that harness's command line; one that loads MCP servers needs `context = "full"` |
| `env` | `[]` | operator environment variable names passed through to seats |
| `instrument` | `review` for a panel | what every seat is asked to produce |
| `brief` | required | `{ text = "..." }` or `{ path = "brief.md" }` (relative to the plan) |
| `materials` | `[]` | common materials: `{ path, label?, as?, source?, relative_to? }` or `{ path, text, label? }`; a `path` may be a file or a directory, relative, absolute or `~/` |
| `panel.range` | none | `A..B` or `HEAD`; `--range` on the command line overrides it |
| `panel.paths` | `[]` | git pathspecs from the project's root (`src/`, `*.md`, `:!vendor`): the range's commits, log and diff hold only what touches them; `prepare --path` (repeatable) overrides it |
| `seats` | required | list of seats; every seat default above may be repeated per seat |
| `seats[].id` | required | an identifier; appears on the board |
| `seats[].persona` | plan default | persona id, `id@revision`, or `{ inline = {...} }` |
| `seats[].materials` | `[]` | private materials for this seat |
| `seats[].context`, `seats[].args`, `seats[].env` | plan default | this seat's own; `args` are for its own harness |
| `phases` | one phase | list of `{ name, rounds, seats?, deliverable?, instruction?, length?, materials? }`; a phase's `materials` (same entries as the plan's) reach its seats only when its first round opens; a `deliverable` is a file, so every seat the phase seats needs `tools = "write"` |
| `stop_novelty`, `stop_closing` | 55.0, 0.75 | convergence thresholds for an unphased room |
| `judgment.by` | `operator` | fanout only: `operator`, or a seat id: that seat acts alone in one extra round after the attempts, sees only the lettered attempts (never the key or the board, and the repository only with `scope = "repo"`), and its post is filed as the round's `judgment.md`; it takes `scope = "none"` (the default) or `"repo"` and may not act in any declared phase |
| `synthesis.by` | `operator` | `operator`, or a seat id: that seat acts alone in one extra final round, sees the board, and its post is the synthesis; it may not act in any declared phase |

Defaults for every plan come from `$XDG_CONFIG_HOME/agent-toolbox/convene.toml`
and `<project>/.convene/config.toml`, which accept the seat-default keys
above except `context`, `dirs`, `hide` and `ignored`, and nothing else.
`prepare --context C`,
`--tools SET`, `--no-web` and `--images` override the defaults for one
run. A plan, seat or config file naming `grants` is refused with the new
spelling, and so is one naming `workspace` (now `scope`) or `isolation`
(no longer a setting: every seat takes the strongest tier the machine
has unless `trusted = true`). `prepare --trusted` makes every seat that
does not name its own trusted.

Material paths are relative to the project root unless
`relative_to = "plan"`; an absolute or `~/` path names a file anywhere
on the machine, such as a render in a scratchpad. A material lands under
`materials/` at its relative `path`, or at `as` when given, or under its
own name when its path is absolute (`/home/me/tmp/proposal.md` lands as
`materials/proposal.md`). A directory stages every file under it at the
same relative paths, skipping hidden files and folders, so `path = "m"`
gives `materials/m/a.jpg`; a symlink inside it is refused, and a `label`
is repeated for each file with its relative name. Two entries landing on
one path are refused; give one an `as`. Instruction files (`AGENTS.md`,
`CLAUDE.md`, `GEMINI.md`, `.claude/`, `.codex/`, `.gemini/`) are refused
as materials. A `label` is what the seats are told about the file.

An image material (`.png`, `.jpg`, `.jpeg`, `.webp`, `.gif`) is marked
`image` in the seat's list of materials, and the seat is told to open
and look at every one. A Codex seat also gets them attached to its first
message (`codex exec --image`), so it sees them without a tool (Codex
splits that argument at commas, so prepare refuses a Codex seat whose
image path holds one; rename it or give it `as`); a Claude
seat opens them with Read and an agy seat with `view_file`. A folder of
screenshots is therefore reviewed as pictures, not as file names.

## Run directory

```
plan.json  plan-digest.json  budget.json  run.log  run.lock
chair/rNNN.md                          operator notes, read before round NNN
work/<seat>/{START.md, materials/, outbox/, board/, repo/}
homes/<seat>/{claude,codex,agy}/       private harness homes
held/NN/                               files phase NN (from 00) releases when it opens
board/posts/<seat>/rNNN.md             promoted posts
board/made/<seat>/rNNN/<file>          deliverables and changes.patch
board/rounds/rNNN/{digest.md,digest.json,convergence.json}
board/rounds/rNNN/attributed.md        the operator's copy: headers name harness/served model
sealed/rNNN/{A,B,...}/                 a fanout round's attempts under letters
sealed/rNNN/{identity-key.json,seal.json,judgment.md,unsealed.json}
                                       seal.json's `named` lists letters naming an author;
                                       unsealed.json's `warnings`, how the round may be read
sealed/rNNN/{judge-staged.json,judge.json}  the shuffle a judge seat read, and its filed verdict
sealed/rNNN-previous/judgment-N.md     judgments a `seal --force` set aside
records/<seat>/state.json
records/<seat>/rNNN/{prompt.md,launch.json,events.jsonl,stderr.log,receipt.json,answer.md}
records/<seat>/rNNN/commits.bundle     a clone seat's commits since the base, for landing
records/<seat>/rNNN/attempts/NN/       a quota-stopped attempt, archived whole
```

`launch.json` records the harness argv, the isolation wrapper, the tier
attestation and the names (never the values) of the environment
variables the seat received. `receipt.json` records what actually ran:
session id, served model against the requested one, usage, tool calls,
compaction markers, quota classification, `quota_left` (codex and agy:
what each window had left before the turn), `materials` (which staged
files its tool calls opened, over every turn so far), `access` (what the seat was
given beyond the defaults) and warnings.
