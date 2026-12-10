# statusline

A Claude Code mod that draws the agent panel, the list of subagents and
teammates below the prompt, as aligned columns. It replaces each row's
default text (`name · description · token count`) with the agent's name,
type, model, effort, context fill, tokens, elapsed time and task. The
pointer and status glyph in front of each row stay Claude Code's.

It is the agent-panel half of the status line in
[`harnesses/claude-code/settings/`](../../settings/README.md). The main
status line is still the `statusline.sh` command. Claude Code deprecated
the `subagentStatusLine` setting that the script's old `--subagent` mode
served, in favor of mods, and this plugin is that mod.

**Supported:** Claude Code 2.1.341 or later, in the terminal, on Linux. The
mod has no platform-specific code, so macOS should behave the same, but it
has not been run there. In the desktop app, VS Code and mobile apps the
rows keep Claude Code's own text, because padded columns line up only in a
monospace grid.

## Install

The checkout is a local plugin marketplace:

```bash
claude plugin marketplace add /path/to/agent-toolbox
claude plugin install statusline@agent-toolbox
```

Or load it for one session without installing:

```bash
claude --plugin-dir /path/to/agent-toolbox/harnesses/claude-code/plugins/statusline
```

**Migrating from `statusline.sh --subagent`:** delete the
`subagentStatusLine` entry from `~/.claude/settings.json`. It is what
prints `subagentStatusLine is deprecated in favor of mods` at startup, and
the script no longer has that mode: it exits 2 with a message naming this
plugin.

## The row

**Illustrative rows** (fictitious values; the `◯` status glyph is Claude Code's):
```
◯ scout            Explore  Haiku 5.5        4%   39.6k  10s    Map the config loader
◯ general-purpose           Opus 5.5   high  12%  120k   2m05s  Write the parser tests
```

| Cell | Color | Description |
|------|-------|-------------|
| name | Bold blue | The name the agent was spawned with, or its agent type when it has none, as in the default row |
| agent type | Blue | The agent's type (`Explore`, `security-reviewer`, …), shown only for a named agent whose type differs from its name |
| model | Green | The display name rebuilt from the agent's model id (`claude-opus-5-5` reads `Opus 5.5`). An id of any other shape is shown unchanged. A window below 1M wears its size, as in the main line |
| effort | Magenta (dim→bold) | Effort level, or `budget 8k` for a numeric thinking budget. Hidden when the agent takes the session's |
| context | Green→Yellow→Red | The agent's own context fill, its token count over its context window. This is always the whole window, while the main line's `context` may count toward an auto-compact window, because an agent carries no auto-compact window |
| tokens | Cyan | The agent's token count |
| elapsed | Cyan | Time since the agent started, for running agents only. There is no end time, so a finished agent's duration cannot be shown honestly |
| label | Panel default | What the agent is doing: its latest progress summary, else its description |

The colors and thresholds are the main line's: the same green, yellow and
red tiers at 50% and 80%, and the same effort brightness ramp.

## Behavior worth knowing

- **Cells line up across rows.** Claude Code asks for one row at a time, so
  the mod reads every agent from `$.agent.list()` and pads each cell to its
  column's widest value. Only unfinished agents set those widths, because a
  finished agent keeps an undrawn row for a while after the panel hides it.
- **Rows are packed left with the label last.** Claude Code cuts a row at
  the panel edge, and a nested agent's tree connector takes columns the
  top-level width does not count. Right-aligned cells would lose their tail
  on nested rows; packed left, truncation cuts the label first.
- **Elapsed time ticks every second.** Claude Code re-asks a row when its
  agent's fields change, but the clock is not one of them. While any agent
  runs, the mod redraws its rows once a second; with none running it stays
  quiet.
- **Control characters in names and labels become spaces.** A label then
  cannot break the row or inject terminal escape sequences.
- **A failure falls back to the default row.** If the hook fails, Claude
  Code skips it and draws its own text. The reason goes to the debug log
  (`claude --debug`) as a `statusline: ui.render hook skipped` line.

## Development

`hooks/register.ts` holds the hooks; `hooks/rows.ts` holds the pure
formatting, which the tests call directly. Validate and test with Claude
Code's own tools:

```bash
claude plugin validate harnesses/claude-code/plugins/statusline
claude plugin test harnesses/claude-code/plugins/statusline
```

`tsconfig.json` extends the API types Claude Code writes into
`.claude-plugin/types/` each time it loads the mod (they ignore themselves
in git), so an editor or `tsc -p` type-checks against the running build.
`tests/test_statusline_plugin.py` runs both checks from `./tests/run.sh`. The live
check is IT-15 in [`tests/INTERACTIVE.md`](../../../../tests/INTERACTIVE.md).
