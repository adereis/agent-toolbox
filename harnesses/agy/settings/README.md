# Settings

Antigravity CLI (`agy`) settings configurations. Register the script in `~/.gemini/antigravity-cli/settings.json`.

## statusline.sh

A two-row columnar statusline with dim headers and colored values, modeled on [Claude Code's statusline](../../claude-code/settings/README.md) and adapted to Antigravity CLI's `statusLine` JSON payload.

**Illustrative output** (fictitious values, with vim mode, auto mode, and sandbox active):
```
mode    workspace                  branch   model           effort   context   cost    @18:30   week   cycle   sandbox   profile   memory
[INS]   ~/projects/agent-toolbox   main*    Gemini 4 Neon   medium   38%       $1.42   4%       42%    auto    on        pro       128.4 MB
```

The ASCII `@18:30` represents the reset-time header; the terminal uses a clock-arrow symbol (`↻18:30`).

**Columns:**

| Column | Color | Description |
|--------|-------|-------------|
| `mode` | Bold magenta | Vim mode indicator (`[NOR]`, `[INS]`, `[VIS]`, `[V-L]` for Visual Line), shown only when Vim editor mode is enabled |
| `workspace` | Bold blue | Working directory (`~` shorthand for `$HOME`), fitted into the room left by the other columns using `terminal_width` from the payload (falling back to `$COLUMNS`), with the same repo-aware shortening as Claude Code and Codex |
| `branch` | Yellow | Git branch + status indicators (`*` dirty, `+` staged, `?` untracked); skipped when `vcs.type` is non-git |
| `model` | Green | Active model display name. Strips a redundant trailing ` (<Effort>)` suffix when `.model.effort` is shown beside it, and appends `[Nk]` when `context_window_size` is positive and below 1M |
| `effort` | Magenta (dim→bold) | Reasoning effort level (`low` dim, `medium`/`high`/`xhigh` normal, `max` bold) from `.model.effort` |
| `context` | Green→Yellow→Red | Context window fill (`context_window.used_percentage`), rounded to whole percent |
| `cost` | Cyan | Estimated session spend (`cost.total_usd`) formatted to cents |
| `↻HH:MM` / `week` / *bucket* | Green→Yellow→Red | Account quota buckets from `.quota`, converted from `remaining_fraction` to **percent used** to match Claude Code and Codex. Unstarted buckets (0% used with no positive `reset_in_seconds`, e.g. unused model groups) are omitted. A lone short window (`-5h`, `-hourly`, `-session`) wears its local reset time (`↻HH:MM`) and sorts first (multiple short windows prefix their group name); a lone weekly bucket wears `week`, while multiple weekly buckets use their prefix. Disabled buckets render dim |
| `cycle` | Yellow / Cyan | Active Shift+Tab mode (`auto`, `plan`, `accept-edits`), omitted in default mode |
| `sandbox` | Cyan | `on` when `sandbox.enabled` is true; omitted otherwise |
| `profile` | Cyan / Dim | Account tier from `.plan_tier` (lowercased), or dim `api` when `GEMINI_API_KEY` / `GOOGLE_API_KEY` is set |
| `memory` | Cyan | Antigravity CLI process RSS memory (Linux `/proc`, macOS `ps`) |

**Color thresholds** (`context` and quota columns):
- **Green**: < 50% used
- **Yellow**: 50–79% used
- **Red**: ≥ 80% used

### Differences from Claude Code's statusline

- **No `limit` column**: Antigravity's `used_percentage` is against `context_window_size` directly rather than an inferred auto-compact window.
- **No quota sidecar script**: All quota buckets arrive directly in the `statusLine` JSON payload, so no OAuth polling script is needed.
- **Live terminal width in JSON**: Uses `.terminal_width` from the payload directly (with `$COLUMNS` as fallback).
- **Active CLI modes**: Includes `cycle` and `sandbox` columns when active, because a custom `statusLine` replaces Antigravity's built-in status line by default.
- **No agent panel rows**: Antigravity renders subagent rows natively above the prompt, so it has no counterpart to Claude Code's [statusline plugin](../../claude-code/plugins/statusline/README.md).

### Installation

Install the symlink into `~/.gemini/antigravity-cli/`:

```bash
python3 tools/install.py --harness agy --scope user --component settings --apply
```

Then register it in `~/.gemini/antigravity-cli/settings.json` (or run `/statusline ~/.gemini/antigravity-cli/statusline.sh` inside `agy`):

```json
{
  "statusLine": {
    "type": "command",
    "command": "~/.gemini/antigravity-cli/statusline.sh"
  }
}
```

Set `"stack_with_default": true` inside `"statusLine"` if you also want to keep Antigravity's built-in status line above it.

**Requirements:** `jq` and `git` in `$PATH`. Works on Linux and macOS.
