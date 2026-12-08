# Settings

Claude Code settings configurations. Add these snippets to your `~/.claude/settings.json`.

## statusline.sh

A two-row columnar statusline with dim headers and colored values. Adapts to your setup — vim mode only appears if enabled, the quota columns only on a subscription, and memory detection works on both Linux and macOS. It mirrors the three windows `/usage` shows: the 5-hour session limit, the weekly all-models limit, and any per-model weekly limit.

**Illustrative output** (fictitious values, with vim mode enabled):
```
mode   workspace            branch   model    effort   context   limit   cost    @14:30   week   model-B   profile   memory
[NOR]  ~/projects/demo-app  main*    model-A  high     23%       400k    $1.23   42%      40%    17%       example   312.5 MB
```

The ASCII `@14:30` represents the reset-time header; the terminal uses a
clock-arrow symbol. Model and profile labels depend on the actual session.

Columns are grouped by what they describe: the conversation (`context`, `limit`, `cost`),
then the plan windows that outlive it (`↻14:30`, `week`, per-model).

The 5-hour quota column has no fixed header — it wears the wall-clock time it
resets at (`↻14:30`), so the deadline costs no extra width.

**Columns:**

| Column | Color | Description |
|--------|-------|-------------|
| mode | Bold magenta | Vim mode indicator, abbreviated to 3 letters (`[NOR]`/`[INS]`), only when vim mode is on |
| workspace | Bold blue | Working directory (`~` shorthand for `$HOME`), shortened to the room the other columns leave so it never pushes them off the edge — see *Workspace width* below. A control character in a directory name shows as `?`, the way `ls` shows it, and never reaches the terminal |
| branch | Yellow | Git branch + status indicators (`*` dirty, `+` staged, `?` untracked) |
| model | Green | Active model display name. On a 1M-context session the ` (1M context)` qualifier Claude Code appends for `[1m]` model ids is stripped — it is the ordinary case now and only widened the column. When the enforced window is smaller, the name wears its size instead (e.g. `Opus 4.8 [200k]`), read from `context_window_size` — this covers both the plain 200k model variant and a `[1m]` model whose 1M credits are spent |
| effort | Magenta (dim→bold) | Reasoning effort level (`low`/`medium`/`high`/`xhigh`/`max`), read from `.effort.level`. Brightness ramps with intensity — dim at `low`, bold at `max` — deliberately off the green→red tier scale, which is reserved for "distance to a limit". Hidden on models with no effort parameter |
| context | Green→Yellow→Red | How full the conversation is, as a percentage of the `limit` beside it. Claude Code's `used_percentage`, which has two bases: with auto-compact on it counts toward the auto-compact window, as `/context` does; with auto-compact off it counts toward the model's whole window. Not headed `session`, because the usage API and `/usage` give that name to the 5-hour limit |
| limit | Cyan | What `context` is a percentage of: the size at which auto-compact fires, or the model's window when auto-compact is off. The auto-compact window is configurable (`/autocompact`, the *Auto-compact window* row in `/config`, `CLAUDE_CODE_AUTO_COMPACT_WINDOW`), its default comes from Anthropic's server, and a conversation may raise it, so the same conversation can read 40% of `400k` or 16% of `1M`. See *Limit* below |
| cost | Cyan | Estimated session cost in USD to the cent, computed client-side (all backends). Reads `$0.00` until the session crosses a cent |
| ↻*HH:MM* | Green→Yellow→Red | 5-hour rate limit usage (subscription only — absent on API/Vertex). The header is the local time the window resets, read from `resets_at` in the same payload; it falls back to `quota` when that field is absent |
| week | Green→Yellow→Red | 7-day all-models rate limit usage (subscription only) |
| *model name* | Green→Yellow→Red | 7-day per-model limit, one column per bucket the API reports (e.g. `fable`). Requires `statusline-usage.sh` — see below. Shown only while the session rides the subscription login: a session on a key, gateway, or cloud backend drops these columns along with the plan |
| profile | Cyan/Yellow/Dim | Which account this session bills to: the exact plan on a subscription (`pro`, `max 5x`, `max 20x`, `team`, …) or the backend that replaces it — `vertex`/`bedrock`/`foundry` on a cloud switch, `oauth` for a `CLAUDE_CODE_OAUTH_TOKEN` setup token, the `ANTHROPIC_PROFILE` name, or a dim `api` for a key- or gateway-based session. The payload carries no account field, so the column mirrors the credential precedence Claude Code documents — cloud switches, `ANTHROPIC_AUTH_TOKEN`/`ANTHROPIC_API_KEY`, the setup token, `ANTHROPIC_PROFILE`, then a base URL off Anthropic's own API (a gateway needs its own key, so the login cannot be in play) — and reads the plan only when no signal names a backend, from `subscriptionType` + `rateLimitTier` in the login file (`${CLAUDE_CONFIG_DIR:-~/.claude}/.credentials.json`), the same pair Claude Code uses to tell Max 20x from Max 5x. A key from `apiKeyHelper` against Anthropic's own endpoint leaves no trace a child process can read, so there the column still shows the login's plan. Only those two fields are read; the access token beside them is never touched. The column disappears when nothing identifies the backend |
| memory | Cyan | Claude Code process RSS memory |

**Color thresholds** (context, quota, week, per-model):
- **Green**: < 50% used
- **Yellow**: 50–79% used
- **Red**: ≥ 80% used

**Limit:**

The status line payload never names the limit, so the column infers it from
the token count of the same request, `current_usage`. Claude Code rounds the
percentage to a whole number first, so one reading only bounds the limit: at
2% a 400k limit could be anything from 320k to 533k. The column therefore
keeps the bounds of every reading in a conversation and intersects them. Each
time the percentage ticks over, the range closes in on the true value.

- `~400k` is approximate: the roundest number the range allows, since
  configured and default windows are round far more often than not.
- `400k` without the `~` means the range is within 1% of its top.
- A reading that contradicts the range means the limit changed (a model
  switch, `/autocompact`, a raise), and the range starts over from it.
  A change that lands inside the current range shows once later readings
  rule the old value out.
- A percentage that is not a whole number gives no bound, so the column
  stays empty.

Ranges are kept one file per session under
`${XDG_CACHE_HOME:-~/.cache}/agent-toolbox/statusline/limits/`, keyed by the
model and its window. A new session sweeps files untouched for a week. A
lost file costs only a few readings to rebuild, so backups can skip it.

**Workspace width:**

Claude Code sets `COLUMNS` to the terminal width before it runs the status
line, and draws the line two columns in from each edge. The workspace path
gets whatever that leaves after the other columns, and never less than its
header. Each step gives up the least useful part left. The leaf directory is
where you are, so it survives longest. Inside a git repository, the
repository's name replaces everything up to its root. Directories in the
middle go before either:

```
~/projects/demo-app/build/runs/run-01/records/02-lesson/attempt-000
demo-app/build/runs/run-01/records/02-lesson/attempt-000
demo-app/…/02-lesson/attempt-000
demo-app/…/attempt-000
…/attempt-000
attempt-000
attempt-0…
```

Outside a repository, `~` (or `/`) stays in front instead of a name:
`~/…/02-lesson/attempt-000`. Without `COLUMNS`, as from an older Claude Code
or when running the script by hand, the path is shown whole. On a terminal too
narrow for the other columns alone, Claude Code cuts the row's right end
with `…`.

**Installation:**

1. Copy `statusline.sh` to `~/.claude/` (or use `/agent-toolbox-sync`)
2. Make it executable: `chmod +x ~/.claude/statusline.sh`
3. Add to `~/.claude/settings.json`:

```json
{
  "statusLine": {
    "type": "command",
    "command": "~/.claude/statusline.sh",
    "refreshInterval": 10
  }
}
```

4. For the per-model weekly columns, also install `statusline-usage.sh` (below)
5. Optionally, register the agent panel rows too (see *Agent panel rows* below)

**Platform notes:**

- **Linux**: Memory detection reads `/proc/<pid>/status` (VmRSS)
- **macOS**: Memory detection uses `ps -o rss=`
- Requires `jq` and `git` in `$PATH` (plus `curl` for the per-model columns)

**Agent panel rows (`--subagent`):**

The same script also draws the agent panel, the list of subagents below the
prompt. Claude Code's `subagentStatusLine` setting replaces each panel row's
default body (`name · description · token count`) with what the command
prints, and `--subagent` selects that mode:

```json
{
  "subagentStatusLine": {
    "type": "command",
    "command": "~/.claude/statusline.sh --subagent"
  }
}
```

**Illustrative rows** (fictitious values; the `◯` status glyph is Claude Code's):
```
◯ scout            Explore  Haiku 5.5        4%   39.6k  10s    Map the config loader
◯ general-purpose           Opus 5.5   high  12%  120k   2m05s  Write the parser tests
```

| Cell | Color | Description |
|------|-------|-------------|
| name | Bold blue | The name the agent was spawned with, or its agent type when it has none, as in the default row |
| agent type | Blue | The agent's type (`Explore`, `security-reviewer`, …), shown only for a named agent whose type differs from its name. Read from `agentType`, which needs Claude Code 2.1.293 or later |
| model | Green | The display name rebuilt from the task's model id (`claude-opus-5-5` reads `Opus 5.5`). An id of any other shape is shown unchanged. A window below 1M wears its size, as in the main line |
| effort | Magenta (dim→bold) | Effort level, or `budget 8k` for a numeric thinking budget. Hidden when the agent has none |
| context | Green→Yellow→Red | The agent's own context fill, `tokenCount` over `contextWindowSize`. This is always the whole window, while the main line's `context` may count toward an auto-compact window, because the task payload carries no auto-compact window |
| tokens | Cyan | The agent's token count |
| elapsed | Cyan | Time since the agent started, for running agents only. The payload has no end time, so a finished agent's duration cannot be shown honestly |
| label | Panel default | What the agent is doing: its progress label, else its description |

Behavior worth knowing:

- Cells line up across rows. One invocation receives every row, so each cell pads to its column's widest value. Only unfinished agents set those widths, because a finished agent stays in the payload for a while after the panel hides it.
- Rows are packed left with the label last. Claude Code truncates a row at the panel edge, and the `columns` width it passes does not count the tree connector a nested agent's row spends. Right-aligned cells would lose their tail on nested rows; packed left, truncation cuts the label first.
- Control characters in names and labels become spaces. Free text then cannot break the JSON-lines reply or inject terminal escape sequences.
- Claude Code reruns the command on each panel refresh, about every five seconds. The script reads only its stdin, touching no file, network, or git, and finishes in tens of milliseconds.
- If the payload is not valid JSON, the script exits 1 with a message on stderr. Claude Code logs that under `claude --debug` and keeps its default rows.
- Running the command needs a trusted workspace, the same as `statusLine`.

## statusline-usage.sh

Keeps the per-model weekly quota columns fed. Install it next to `statusline.sh` — the status line looks for it as a sibling and does nothing if it is absent.

**Why it is needed:** the JSON Claude Code pipes to a status line carries only two windows, `five_hour` and `seven_day`. Per-model weekly buckets are not in it. `/usage` gets those from `GET /api/oauth/usage`, and Claude Code persists that response to `~/.claude.json` (`cachedUsageUtilization`) **only when you open the `/usage` dialog** — no timer, no startup prefetch. Between visits that copy just sits there, so reading it alone would show a number that is usually hours old.

So this script fetches the same endpoint on a timer. The status line spawns it detached and never waits on the network itself.

```
Claude Code ──stdin──► statusline.sh ──► quota, week           (live, from response headers)
                            │
                            ├─ reads ──► ~/.claude/statusline-usage.json   (this script, refreshed on a timer)
                            │            ~/.claude.json                    (Claude Code's copy, whichever is newer)
                            │            (both inside $CLAUDE_CONFIG_DIR when it is set)
                            └─ spawns ─► statusline-usage.sh ──► GET /api/oauth/usage
```

**Behavior worth knowing:**

- Safe to call on every tick. It self-gates on a TTL and exits in ~10ms when a refresh is not due.
- The TTL gate keys on *attempt*, not success, so a bad token cannot cause one request per tick. Concurrent sessions collapse into a single request via an `mkdir` mutex, re-checked after acquiring it.
- A failed refresh never overwrites the last good snapshot.
- The bearer token is passed to `curl` via `--config` on stdin, never on the command line where `ps` would expose it.
- When the snapshot ages past 15 minutes the status line dims the value and appends its age (`17% ·2h`) instead of presenting stale data as current.

**Commands:**

```
statusline-usage.sh            # refresh if older than the TTL (what the status line calls)
statusline-usage.sh --force    # refresh now
statusline-usage.sh --status   # snapshot age, current buckets, last error
statusline-usage.sh --path     # print the snapshot path
```

**Environment:**

| Variable | Default | Purpose |
|----------|---------|---------|
| `CLAUDE_USAGE_CACHE` | `${CLAUDE_CONFIG_DIR:-~/.claude}/statusline-usage.json` | Snapshot path. It sits beside the login it is fetched with, so config directories signed into different accounts never share one |
| `CLAUDE_USAGE_TTL` | `300` | Seconds between refreshes (matches Claude Code's own throttle on this endpoint) |
| `CLAUDE_USAGE_STALE_AFTER` | `900` | Seconds before the status line marks a value stale |
| `CLAUDE_USAGE_CREDS` | `${CLAUDE_CONFIG_DIR:-~/.claude}/.credentials.json` | OAuth credentials |
| `CLAUDE_USAGE_API` | `https://api.anthropic.com` | API base |
| `CLAUDE_USAGE_FALLBACK` | `$CLAUDE_CONFIG_DIR/.claude.json`, else `~/.claude.json` | Claude Code's own usage cache, where Claude Code keeps it |
| `CLAUDE_USAGE_REFRESH` | sibling `statusline-usage.sh` | Refresher the status line spawns |

**Caveat:** `/api/oauth/usage` is an internal endpoint, not a documented API. It is the same call `/usage` makes, but its response shape can change between Claude Code releases. If a per-model column disappears, run `statusline-usage.sh --status` to see what the endpoint is actually returning.

If there are no OAuth credentials (API key, Bedrock, Vertex) the script exits silently and the per-model columns simply do not appear. The status line applies the same rule from its side: a session whose backend is not the login — cloud switch, key or token, setup token, profile, or gateway base URL — skips these columns and the refreshes that feed them, so a gateway session neither ticks the subscription's buckets nor spends requests on them.

**Customization:**

The script uses ANSI escape codes for colors. To change them, modify the `\033[XXm` sequences:
- `31` = red, `32` = green, `33` = yellow, `34` = blue, `35` = magenta, `36` = cyan
- `01;XX` = bold, `2m` = dim (used for headers)

To hide a column, comment out or remove its `col` call near the end of the script.
