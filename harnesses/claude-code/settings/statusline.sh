#!/usr/bin/env bash
# Claude Code status line — two-row columnar layout
# Row 1: dim column headers  |  Row 2: colored values
#
# Fields (when available):
#   vim mode | workspace | branch | model | effort | context | limit | cost |
#   ↻HH:MM | week | <per-model weekly buckets> | profile | memory
#
# Order groups by what a column is about: the conversation (context, limit,
# cost), then the plan windows that outlive it (↻HH:MM, week, per-model).
#
# The 5-hour quota column has no word for a header: it wears the wall-clock time
# it resets at (↻14:30), so the deadline is visible without spending a column.
#
# The workspace path shrinks to the room the other columns leave, so a deep
# directory never pushes them off the edge; see "Workspace" below.
#
# Usage columns change color by tier:
#   green (<50%) → yellow (50-79%) → red (≥80%)
#
# Platform support: Linux and macOS (memory detection adapts automatically)
#
# Usage: Configure in ~/.claude/settings.json:
#   "statusLine": {
#     "type": "command",
#     "command": "~/.claude/statusline.sh",
#     "refreshInterval": 10
#   }
#
# With --subagent the same script renders the agent panel below the prompt,
# one aligned row per subagent (name, agent type, model, effort, context fill,
# tokens, elapsed, task label). Configure that mode as:
#   "subagentStatusLine": {
#     "type": "command",
#     "command": "~/.claude/statusline.sh --subagent"
#   }
#
# The per-model weekly columns need statusline-usage.sh alongside this script;
# see the "Weekly per-model quotas" section below for why.

# ── Mode ────────────────────────────────────────────────────────────
# No argument serves statusLine. --subagent serves subagentStatusLine, a
# different protocol (JSON lines per agent row, see "Subagent rows" below), so
# the mode is named by the caller rather than guessed from the payload shape.

_usage='usage: statusline.sh [--subagent] < payload.json
  (no argument)  render the main status line (Claude Code statusLine)
  --subagent     render agent panel rows (Claude Code subagentStatusLine)'

mode=main
case "$#:${1:-}" in
  0:)            ;;
  1:--subagent)  mode=subagent ;;
  1:-h|1:--help) printf '%s\n' "$_usage"; exit 0 ;;
  *)             printf 'statusline.sh: unexpected arguments: %s\n%s\n' "$*" "$_usage" >&2
                 exit 2 ;;
esac

input=$(cat)

# ── Platform detection (once) ───────────────────────────────────────
_PLATFORM=$(uname -s)

# Bash's ${#s} counts characters under a UTF-8 LC_CTYPE but *bytes* under C or
# POSIX. We emit two non-ASCII glyphs (↻ in the quota header, · in the stale
# marker), so column widths would come out 2 too wide for a status line launched
# with a stripped locale. Probe once instead of assuming the caller's.
_MB=0
_probe='·'; [ "${#_probe}" -eq 1 ] || _MB=1

# ── Helpers ──────────────────────────────────────────────────────────

# Display width of $1, into $_w. In a byte-counting locale the UTF-8
# continuation bytes (0x80–0xBF) are exactly the bytes that do not begin a
# character, so dropping them leaves the character count.
_w=0
_width() {
  local s=$1
  [ "$_MB" -eq 1 ] && s=${s//[$'\200'-$'\277']/}
  _w=${#s}
}

# Free text bound for the terminal, into $_p: every control character becomes
# ?, the way ls shows one, so a directory name can neither break the two rows
# nor start an escape sequence. A byte-counting locale's [[:cntrl:]] stops at
# ASCII, so the C1 controls (U+0080–U+009F) are matched as their UTF-8 bytes.
_p=""
_printable() {
  _p=${1//[[:cntrl:]]/?}
  _p=${_p//$'\302'[$'\200'-$'\237']/?}
}

pad() {
  _width "$1"
  local gap=$(( $2 - _w ))
  (( gap < 0 )) && gap=0
  printf '%s%*s' "$1" "$gap" ''
}

# Usage tier: green under half, yellow approaching, red at the point where the
# remaining headroom starts dictating what you can still do.
tier_color() {
  local i=${1%%.*}
  if   [ "${i:-0}" -ge 80 ] 2>/dev/null; then printf '\033[31m'
  elif [ "${i:-0}" -ge 50 ] 2>/dev/null; then printf '\033[33m'
  else                                        printf '\033[32m'
  fi
}

# Effort (reasoning) intensity as brightness on a single hue: dim when barely
# thinking, bold when flat out. Deliberately NOT the green→red tier ramp — that
# vocabulary means "distance to a limit", and effort is intensity, not a limit.
# medium/high/xhigh share the middle rung; only the extremes carry a marker.
effort_color() {
  case "$1" in
    low) printf '\033[2;35m' ;;   # dim magenta
    max) printf '\033[1;35m' ;;   # bold magenta
    *)   printf '\033[35m'   ;;   # medium / high / xhigh
  esac
}

_proc_comm() {
  case "$_PLATFORM" in
    Linux)  cat "/proc/$1/comm" 2>/dev/null ;;
    Darwin) ps -o comm= -p "$1" 2>/dev/null | xargs basename 2>/dev/null ;;
  esac
}

_proc_ppid() {
  case "$_PLATFORM" in
    Linux)  awk '/^PPid:/ {print $2}' "/proc/$1/status" 2>/dev/null ;;
    Darwin) ps -o ppid= -p "$1" 2>/dev/null | tr -d ' ' ;;
  esac
}

# Epoch seconds → local HH:MM. Claude Code rounds the
# anthropic-ratelimit-unified-5h-reset header to whole seconds before putting it
# in the payload, so this is a plain integer, not the ISO string the
# /api/oauth/usage endpoint returns for the same field.
_fmt_clock() {
  case "$_PLATFORM" in
    Darwin) date -r "$1" +%H:%M 2>/dev/null ;;
    *)      date -d "@$1" +%H:%M 2>/dev/null ;;
  esac
}

_proc_rss_kb() {
  case "$_PLATFORM" in
    Linux)  awk '/^VmRSS:/ {print $2}' "/proc/$1/status" 2>/dev/null ;;
    Darwin) ps -o rss= -p "$1" 2>/dev/null | tr -d ' ' ;;
  esac
}

# ── Subagent rows (--subagent) ───────────────────────────────────────
#
# With --subagent this script serves Claude Code's subagentStatusLine setting,
# which shares only the helpers above with the main line. Claude Code runs the
# command once per refresh tick with every visible agent row in one payload:
# the base hook fields, a `columns` width, and a `tasks` array. It reads back
# one JSON line per row, {"id": "<task id>", "content": "<row body>"}, and a
# row left unanswered keeps its default rendering.
#
# The content replaces the whole default row body (name · description ·
# elapsed · tokens). Only Claude Code's pointer and status glyph stay in front
# of it. So each row carries its own name, and because one invocation sees
# every row, the cells line up across rows the way the main line's columns do.
#
# The free-text label goes last and unpadded. Claude Code truncates a row at
# the panel edge, and `columns` does not count the tree connector a nested
# agent's row spends, so anything right-aligned against it would lose its tail
# on nested rows. Packed left, truncation eats the label first, which is the
# same priority the default row gives it.

# Widen the column width held in the variable named $1 to fit text $2.
_grow() {
  _width "$2"
  (( _w > ${!1} )) && printf -v "$1" '%d' "$_w"
  return 0
}

# Append one aligned cell to the caller's $row: text $3 padded to width $1 in
# color $2, then the gap. A column that no row fills has width 0 and vanishes,
# the same way an empty main-line column drops out.
_cell() {
  (( $1 > 0 )) || return 0
  local cell gap
  _width "$3"
  gap=$(( $1 - _w ))
  (( gap < 0 )) && gap=0   # a finished row may outgrow the live columns
  printf -v cell '%s%*s' "$3" "$gap" ''
  row+="$2$cell"$'\033[0m  '
}

subagent_rows() {
  local rows
  # One record per task, fields joined by the unit separator (0x1f). A tab
  # would collapse under IFS like the bug noted at the main extraction; 0x1f
  # is not IFS whitespace, so an empty field survives. Arithmetic happens in
  # jq, so no float ever reaches bash printf.
  rows=$(printf '%s' "$input" | jq -r '
    def val: if . == null then "" else tostring end;
    # Names and labels are free text. Dropping control characters keeps the
    # framing intact and stops a label from smuggling escape sequences into
    # the terminal.
    def oneline: val | gsub("[[:cntrl:]]+"; " ");
    def two: tostring | if length < 2 then "0" + . else . end;
    def compact:
      if   . >= 1000000 then "\((. / 100000 | floor) / 10)M"
      elif . >= 100000  then "\(. / 1000 | floor)k"
      elif . >= 1000    then "\((. / 100 | floor) / 10)k"
      else "\(floor)" end;
    def clock:
      floor as $s
      | if   $s < 60   then "\($s)s"
        elif $s < 3600 then "\($s / 60 | floor)m\($s % 60 | two)s"
        else                "\($s / 3600 | floor)h\($s % 3600 / 60 | floor | two)m" end;
    # A task carries the resolved model id, not the display name the main
    # line gets, so rebuild that name from the id shape current Claude ids use
    # (claude-opus-5-5 reads Opus 5.5). Any other id passes through intact
    # rather than being flattened into a wrong guess.
    def model_name:
      sub("\\[1m\\]$"; "") as $id
      | ([$id | capture("^claude-(?<fam>[a-z]+)-(?<maj>[0-9]+)(-(?<min>[0-9]{1,2}))?(-[0-9]{8})?$")]
         | first) as $m
      | if $m == null then $id
        else ($m.fam[:1] | ascii_upcase) + $m.fam[1:] + " " + $m.maj
             + (if $m.min then "." + $m.min else "" end) end;
    (.tasks // [])[]
    | (.tokenCount // 0) as $tok
    | (.contextWindowSize // 0) as $win
    | [ (.id | val),
        (if .status == "completed" or .status == "failed" or .status == "killed"
         then "" else "1" end),
        # .name exists only for an agent spawned with a name; otherwise the
        # agent type is the name, as in the default row.
        ((.name // .agentType // "agent") | oneline),
        # agentType (Claude Code 2.1.293+) tells custom agent types apart. It
        # earns its own cell only when a name is already in the first one.
        (if .name != null and .agentType != null and .agentType != .name
         then .agentType | oneline else "" end),
        # Same rule as the main model column: 1M is the ordinary window and
        # stays bare, a smaller one wears its size.
        (if .model == null then ""
         else (.model | model_name)
              + (if $win > 0 and $win < 1000000 then " [\($win / 1000 | floor)k]" else "" end) end),
        # Effort is a level word or a numeric thinking budget.
        (if .effort == null then ""
         elif (.effort | type) == "number" then "budget \(.effort | compact)"
         else .effort | oneline end),
        # Fill of the whole window of the agent. The main context column may
        # count toward an auto-compact window instead, but a task carries no
        # such window, so the whole window is the only exact basis here.
        (if $tok > 0 and $win > 0 then "\($tok * 100 / $win | round)%" else "" end),
        (if $tok > 0 then $tok | compact else "" end),
        # startTime is wall-clock milliseconds. There is no end time in the
        # payload, so only a running agent can show an honest duration.
        (if .status == "running" and (.startTime | type) == "number"
         then (now - .startTime / 1000) | if . >= 0 then clock else "" end
         else "" end),
        ((.label // .description) | oneline) ]
    | join("\u001f")') || {
    echo "statusline.sh --subagent: cannot read the subagentStatusLine payload (jq failed above)" >&2
    return 1
  }

  local -a ids=() lives=() names=() kinds=() models=() efforts=() pcts=() toks=() ages=() labels=()
  local id live name kind model effort pct tok age label any_live=""
  while IFS=$'\x1f' read -r id live name kind model effort pct tok age label; do
    [ -n "$id" ] || continue
    ids+=("$id")         lives+=("$live")     names+=("$name")
    kinds+=("$kind")     models+=("$model")   efforts+=("$effort")
    pcts+=("$pct")       toks+=("$tok")       ages+=("$age")
    labels+=("$label")
    [ -n "$live" ] && any_live=1
  done <<< "$rows"
  [ "${#ids[@]}" -gt 0 ] || return 0

  # Size the columns from the agents still working. A finished agent stays in
  # the payload for a while after the panel stops showing its row, so letting
  # it count would pad the visible rows to fit one nobody can see.
  local i wn=0 wk=0 wm=0 we=0 wp=0 wt=0 wa=0
  for i in "${!ids[@]}"; do
    [ -n "$any_live" ] && [ -z "${lives[i]}" ] && continue
    _grow wn "${names[i]}";   _grow wk "${kinds[i]}"; _grow wm "${models[i]}"
    _grow we "${efforts[i]}"; _grow wp "${pcts[i]}";  _grow wt "${toks[i]}"
    _grow wa "${ages[i]}"
  done

  # Colors follow the main line: green model, the effort brightness ramp, the
  # usage tier on context fill, cyan for the counters that only grow.
  local row out=""
  for i in "${!ids[@]}"; do
    row=""
    _cell "$wn" $'\033[1;34m' "${names[i]}"
    _cell "$wk" $'\033[34m'   "${kinds[i]}"
    _cell "$wm" $'\033[32m'   "${models[i]}"
    _cell "$we" "$(effort_color "${efforts[i]}")" "${efforts[i]}"
    _cell "$wp" "$(tier_color "${pcts[i]%\%}")"   "${pcts[i]}"
    _cell "$wt" $'\033[36m'   "${toks[i]}"
    _cell "$wa" $'\033[36m'   "${ages[i]}"
    out+="${ids[i]}"$'\x1f'"${row}${labels[i]}"$'\n'
  done
  # jq does the JSON string escaping, including the ESC bytes of the colors.
  printf '%s' "$out" | jq -Rc 'split("\u001f") | {id: .[0], content: .[1]}'
}

if [ "$mode" = subagent ]; then
  subagent_rows
  exit $?
fi

# ── Extract all fields in one jq call ────────────────────────────────
# Each value ends in a NUL and is read whole with IFS emptied. Splitting on
# tabs once dropped empty fields and shifted the rest; lines did the same for a
# directory name holding a newline, and trimmed one ending in a space. No path
# holds a NUL, and val drops one from any other string, so the framing holds.

{
  IFS= read -r -d '' vim_mode
  IFS= read -r -d '' cwd
  IFS= read -r -d '' model_val
  IFS= read -r -d '' ctx_pct
  IFS= read -r -d '' ctx_size
  IFS= read -r -d '' ctx_tok
  IFS= read -r -d '' session_id
  IFS= read -r -d '' model_id
  IFS= read -r -d '' q
  IFS= read -r -d '' q_reset
  IFS= read -r -d '' wk
  IFS= read -r -d '' cost_val
  IFS= read -r -d '' effort_lvl
} < <(printf '%s' "$input" | jq -j '
    def val: if . == null then "" else tostring | explode | map(select(. != 0)) | implode end;
    # Tokens the last request sent, which is what the conversation holds now,
    # and the same usage used_percentage was computed from. Summed from
    # current_usage, not read from total_input_tokens: that field is the same
    # sum today, but older releases made it a running total for the session.
    def ctx_tokens:
      .context_window.current_usage
      | if type == "object"
        then [.input_tokens, .cache_creation_input_tokens, .cache_read_input_tokens]
             | map(numbers) | add // 0 | floor
        else 0 end;
    ((.vim.mode | val),
    (.workspace.current_dir | val),
    ((if .model | type == "array" then .model[0].display_name
      elif .model | type == "object" then .model.display_name
      else .model end) | val),
    (.context_window.used_percentage | val),
    (.context_window.context_window_size | val),
    (ctx_tokens | if . > 0 then tostring else "" end),
    (.session_id | val),
    ((if .model | type == "array" then .model[0].id
      elif .model | type == "object" then .model.id
      else null end) | val | gsub("[[:cntrl:]]+"; "")),
    (.rate_limits.five_hour.used_percentage | val),
    (.rate_limits.five_hour.resets_at | val),
    (.rate_limits.seven_day.used_percentage | val),
    (.cost.total_cost_usd | val),
    (.effort.level | val)) + "\u0000"')

# ~ stands for $HOME only on a whole-directory match: /home/user2 is not under
# /home/user. HOME is compared as a string, never as a pattern, and a trailing
# slash on it is ignored. A HOME of / names no directory worth abbreviating.
home=${HOME%/}
short_cwd=$cwd
if [ -n "$home" ]; then
  case "$cwd" in
    "$home")   short_cwd="~" ;;
    "$home"/*) short_cwd="~${cwd#"$home"}" ;;
  esac
fi
# cwd itself stays raw, for git; only what is shown is made printable.
_printable "$short_cwd"; short_cwd=$_p

# Claude Code builds this name as display_name + " (1M context)" whenever the
# model id ends in [1m] — the registry's display_name is always the short form.
# A million tokens is the ordinary case now, so drop the qualifier and keep the
# column narrow. Matching the literal suffix, not any trailing parenthetical, so
# a future qualifier that does carry information still shows up.
model_val="${model_val% (1M context)}"

# The inverse is worth surfacing. context_window_size is the window Claude Code is
# actually enforcing this session: 1e6 on a 1M model, 200000 otherwise — and also
# 200000 for a [1m] model once its 1M credits are spent. So a size below a million
# means "not on 1M", whatever the reason, and the field says so. 1M stays bare as
# the ordinary case; a smaller window wears its size, e.g. Opus 4.8 [200k]. The
# suffix strip above and this flag cooperate: a credit-capped [1m] model loses its
# "(1M context)" name yet still gains [200k], reading as the demotion it is.
ctx_size="${ctx_size%%.*}"
if [ -n "$model_val" ] && [ -n "$ctx_size" ] && [ "$ctx_size" -lt 1000000 ] 2>/dev/null; then
  model_val="$model_val [$(( ctx_size / 1000 ))k]"
fi

# ── Git branch + dirty state ────────────────────────────────────────

git_val="" repo_top="" repo_sub=""
if [ -n "$cwd" ] && git -C "$cwd" rev-parse --git-dir >/dev/null 2>&1; then
  branch=$(git -C "$cwd" --no-optional-locks symbolic-ref --short HEAD 2>/dev/null ||
           git -C "$cwd" --no-optional-locks rev-parse --short HEAD 2>/dev/null || true)
  d="" s="" u=""
  git -C "$cwd" --no-optional-locks diff --quiet 2>/dev/null || d='*'
  git -C "$cwd" --no-optional-locks diff --cached --quiet 2>/dev/null || s='+'
  git -C "$cwd" --no-optional-locks ls-files --others --exclude-standard 2>/dev/null \
    | head -1 | grep -q . && u='?' || true
  git_val="${branch}${d}${s}${u}"
  # For the workspace column: the repository's root, and where cwd sits under
  # it. git reports the prefix against the root it resolved, so the pair holds
  # even when cwd reached the repository through a symlink. Inside .git itself
  # there is no work tree, and both stay empty. One call per answer, because a
  # directory name may hold a newline; the / sentinel keeps $(...) from eating
  # one at the end of a name along with git's own.
  repo_top=$(git -C "$cwd" --no-optional-locks rev-parse --show-toplevel 2>/dev/null && echo /)
  repo_sub=$(git -C "$cwd" --no-optional-locks rev-parse --show-prefix 2>/dev/null && echo /)
  repo_top=${repo_top%$'\n/'} repo_sub=${repo_sub%$'\n/'}
  repo_sub=${repo_sub%/}
  _printable "$repo_top"; repo_top=$_p
  _printable "$repo_sub"; repo_sub=$_p
fi

# ── Profile — backend, or the exact subscription plan ────────────────
#
# The status line payload carries no account information — its documented
# fields stop at model, context, cost, effort, rate limits and the like — so
# the column works the answer out from the credential precedence Claude Code
# documents, mirrored rank for rank wherever a rank leaves a trace this
# process can read:
#
#   1. a cloud switch (CLAUDE_CODE_USE_VERTEX / _BEDROCK / _FOUNDRY)
#      replaces the account outright;
#   2. an explicit ANTHROPIC_AUTH_TOKEN or ANTHROPIC_API_KEY overrides the
#      login — "unset ANTHROPIC_API_KEY to fall back to your subscription";
#   4. CLAUDE_CODE_OAUTH_TOKEN, a setup token that outranks the stored login;
#   6. ANTHROPIC_PROFILE, whose own credentials are not this file's.
#
# Rank 3 (apiKeyHelper) leaves nothing a child process can read — the
# helper's output never enters the environment, and a --settings file named
# on the command line lives nowhere the status line scans — so a helper key
# against Anthropic's own endpoint is a blind spot and the column falls
# through to the login there. A helper key for a gateway is still caught,
# because a base URL anywhere but Anthropic's own API means a gateway, and a
# gateway wants its own key however it is delivered, so the login cannot be
# what this session rides.
#
# That order is the fix, not the ingredients. The credentials file says what
# the last login was, not what this session uses, and it stays on disk after
# the session moves to a key or a gateway — reading it first reported a plan
# the session was not on.
#
# The plan itself lives in that file, split across two fields —
# subscriptionType is the family (pro / max / team / enterprise) and
# rateLimitTier carries the Max multiplier. Claude Code decides "is this
# Max 20x" from exactly that pair, so we read the same two, and only those
# two: the access token sits beside them in the file and never enters a
# variable, a command line, or the output.
#
# Its own jq call rather than a field on one of the calls above — sharing an
# invocation would mean feeding the credentials file to a filter that also
# handles data we print, for no saved work.
#
# ~/.claude.json's oauthAccount.organizationType looks like it would answer this
# in one field, but it reads "claude_pro" on a Max account: it names the org's
# product, not the seat's plan.

CREDS_FILE="${CLAUDE_USAGE_CREDS:-${CLAUDE_CONFIG_DIR:-$HOME/.claude}/.credentials.json}"

profile_val="" profile_clr=$'\033[36m' sub_type="" rl_tier=""

# A CLAUDE_CODE_USE_* switch reads as on for any value but the empty string
# and an explicit 0: a profile can export 0 to pin a switch off over one it
# inherited, and that must not count as on.
_switch_on() {
  [ -n "${!1:-}" ] && [ "${!1}" != '0' ]
}

if _switch_on CLAUDE_CODE_USE_VERTEX; then
  profile_val="vertex"   profile_clr=$'\033[33m'
elif _switch_on CLAUDE_CODE_USE_BEDROCK; then
  profile_val="bedrock"  profile_clr=$'\033[33m'
elif _switch_on CLAUDE_CODE_USE_FOUNDRY; then
  profile_val="foundry"  profile_clr=$'\033[33m'
elif [ -n "${ANTHROPIC_AUTH_TOKEN:-}" ] || [ -n "${ANTHROPIC_API_KEY:-}" ]; then
  profile_val="api"  profile_clr=$'\033[2m'
elif [ -n "${CLAUDE_CODE_OAUTH_TOKEN:-}" ]; then
  profile_val="oauth"
elif [ -n "${ANTHROPIC_PROFILE:-}" ]; then
  profile_val="$ANTHROPIC_PROFILE"
else
  # The base URL's host, with scheme, port, path and case normalized away, so
  # only the name decides. Anthropic's own API host is deliberately not a
  # signal: a profile can pin it to undo an inherited gateway, the same way a
  # 0 above pins a switch off, and then the login is back in play.
  base_host=${ANTHROPIC_BASE_URL#*://}
  base_host=${base_host%%[:/]*}
  base_host=$(printf '%s' "$base_host" | tr '[:upper:]' '[:lower:]')
  base_host=${base_host%"${base_host##*[!.]}"}
  if [ -n "${ANTHROPIC_BASE_URL:-}" ] && [ "$base_host" != "api.anthropic.com" ]; then
    profile_val="api"  profile_clr=$'\033[2m'
  else
    # No signal named a different backend, so as far as anything can read,
    # this session rides the OAuth login (the apiKeyHelper blind spot
    # included: a helper key on Anthropic's own endpoint is
    # indistinguishable from it). The usage snapshot is fetched with that
    # login's token, so its buckets describe this session's account
    # exactly while that holds — the per-model section gates on this flag.
    login_in_play=1
  fi
fi

if [ -z "$profile_val" ] && [ -r "$CREDS_FILE" ]; then
  { read -r sub_type; read -r rl_tier; } < <(jq -r '
      def val: if . == null then "" else tostring end;
      (.claudeAiOauth.subscriptionType | val),
      (.claudeAiOauth.rateLimitTier | val)' "$CREDS_FILE" 2>/dev/null)
  case "$sub_type" in
    # Match the multiplier by suffix, not the whole tier string: the prefix is
    # Anthropic's internal plan id (default_claude_max_20x today) and only the
    # ×N part is what the column is reporting.
    max) case "$rl_tier" in
           *_20x) profile_val="max 20x" ;;
           *_5x)  profile_val="max 5x"  ;;
           *)     profile_val="max"     ;;
         esac ;;
    # pro / team / enterprise need no decoding — the API's own word is the name
    # a user would use for the plan. An unrecognised future value passes through
    # intact rather than being flattened into a wrong guess.
    "") ;;
    *)  profile_val="$sub_type" ;;
  esac
fi

# ── Context and limit — how full the conversation is, and of what ────
#
# used_percentage has two meanings, and the payload does not say which. With
# auto-compact on it counts toward the auto-compact window, like /context;
# with auto-compact off it counts toward the model's whole window
# (context_window_size). The auto-compact window is configurable
# (/autocompact, the Auto-compact window row in /config,
# CLAUDE_CODE_AUTO_COMPACT_WINDOW), its default comes from the server, and a
# conversation may raise it. The same conversation can read 40% of 400k or
# 16% of 1M.
#
# So "context" shows the percentage as given, and "limit" names what it is a
# percentage of: the size at which auto-compact fires, or the model's window
# when auto-compact is off. Neither is headed "session": the usage API
# (kind:"session") and /usage give that name to the 5-hour limit.
#
# The payload never names the limit, so it is inferred from the same request's
# token count. Claude Code rounds the percentage to a whole number before
# sending it, so one reading only bounds the limit. Rounding half up gives
#   p - 0.5 <= 100·tokens/limit < p + 0.5   (p = 100 means "at least 99.5",
#                                            p = 0 means "below 0.5")
# A 2% reading of a 400k limit allows anything from 320k to 533k. The bounds
# of every reading in a conversation are intersected in a small file per
# session, which pins the limit to the token every time the percentage ticks
# over. When a reading contradicts the stored range the limit has changed
# (a model switch, /autocompact, a raise), and the range starts over from
# that reading.
#
# The range lives in XDG cache: it is rebuilt from the next few readings when
# lost, so it is nothing a backup should keep.

ctx_val="" ctx_clr=""
if [ -n "$ctx_pct" ]; then
  ctx_clr=$(tier_color "$ctx_pct")
  ctx_val=$(printf '%.0f%%' "$ctx_pct")
fi

# The upper bound when a reading has none: a 0% reading with no model window.
LIMIT_UNBOUNDED=1000000000000

# Bounds one reading puts on the limit, inclusive, into _lo and _hi. $1 is the
# percentage, $2 the tokens, $3 the model window or empty. Fails when the
# reading carries no usable bound. Integer arithmetic throughout: L > x is
# L >= floor(x) + 1, and L <= x is L <= floor(x).
_limit_bounds() {
  local p=$1 t=$2 w=$3
  [[ $p =~ ^[0-9]+$ && $t =~ ^[0-9]+$ ]] || return 1
  (( p <= 100 && t > 0 )) || return 1
  if   (( p == 0 ));   then _lo=$(( 200 * t + 1 )); _hi=$LIMIT_UNBOUNDED
  elif (( p == 100 )); then _lo=1;                   _hi=$(( 200 * t / 199 ))
  else _lo=$(( 200 * t / (2 * p + 1) + 1 )); _hi=$(( 200 * t / (2 * p - 1) ))
  fi
  # Claude Code caps the auto-compact window at the model's window, so the
  # model's window caps the limit too. A reading the cap would contradict
  # keeps its own bounds: an unexpected payload must not erase the reading.
  if [[ $w =~ ^[0-9]+$ ]] && (( w > 0 && _lo <= w && _hi > w )); then
    _hi=$w
  fi
  (( _lo <= _hi ))
}

# The value to show for a range: the roundest number inside it, since a
# configured or default window is a round number far more often than not.
# Takes the largest power of ten with a multiple in range, and of its
# multiples the one nearest the middle. Into _pick.
_limit_pick() {
  local lo=$1 hi=$2 pow m last c
  for pow in 1000000000 100000000 10000000 1000000 100000 10000 1000; do
    m=$(( (lo + pow - 1) / pow * pow ))
    (( m <= hi )) || continue
    last=$(( hi / pow * pow ))
    c=$(( ((lo + hi) / 2 + pow / 2) / pow * pow ))
    (( c < m )) && c=$m
    (( c > last )) && c=$last
    _pick=$c
    return 0
  done
  _pick=$(( (lo + hi) / 2 ))
}

# A limit as a short number: 400k, 1M, 1.5M. A value off those steps is
# floored to the step: only the approximate form, marked ~, can carry one.
_fmt_limit() {
  local n=$1
  if (( n >= 1000000 )); then
    if (( n % 1000000 == 0 )); then _fmt="$(( n / 1000000 ))M"
    elif (( n % 100000 == 0 )); then _fmt="$(( n / 1000000 )).$(( n / 100000 % 10 ))M"
    else _fmt="$(( n / 1000 ))k"
    fi
  else
    _fmt="$(( n / 1000 ))k"
  fi
}

limit_val=""
if _limit_bounds "$ctx_pct" "$ctx_tok" "$ctx_size"; then
  lo=$_lo hi=$_hi
  # One file per session, named by its id, so concurrent sessions never mix.
  # An id that is not a plain token gets no file rather than a path built
  # from it; the column then shows what this one reading supports.
  limit_dir="${XDG_CACHE_HOME:-$HOME/.cache}/agent-toolbox/statusline/limits"
  if [[ $session_id =~ ^[A-Za-z0-9_-]{1,128}$ ]]; then
    limit_file="$limit_dir/$session_id"
    # The model and its window are part of the key: another model has its
    # own auto-compact window, so its readings must not narrow this range.
    limit_key="$model_id $ctx_size"
    s_key="" s_lo="" s_hi=""
    if [ -r "$limit_file" ]; then
      { IFS= read -r s_key; read -r s_lo s_hi; } < "$limit_file" 2>/dev/null
    fi
    if [ "$s_key" = "$limit_key" ] && [[ $s_lo =~ ^[0-9]+$ && $s_hi =~ ^[0-9]+$ ]]; then
      n_lo=$(( lo > s_lo ? lo : s_lo ))
      n_hi=$(( hi < s_hi ? hi : s_hi ))
      (( n_lo <= n_hi )) && { lo=$n_lo hi=$n_hi; }
    fi
    if [ "$s_key" != "$limit_key" ] || [ "$s_lo" != "$lo" ] || [ "$s_hi" != "$hi" ]; then
      # Written only when the range moves, through a rename so a concurrent
      # refresh never reads half a file. Old sessions' files are swept when
      # a new one starts; a session idle that long relearns in a few turns.
      [ -e "$limit_file" ] || {
        mkdir -p "$limit_dir" 2>/dev/null &&
          find "$limit_dir" -maxdepth 1 -type f -mtime +7 -delete 2>/dev/null
      }
      printf '%s\n%s %s\n' "$limit_key" "$lo" "$hi" > "$limit_file.$$" 2>/dev/null &&
        mv -f "$limit_file.$$" "$limit_file" 2>/dev/null ||
        rm -f "$limit_file.$$" 2>/dev/null
    fi
  fi
  # A range with no upper bound names no limit worth showing.
  if (( hi < LIMIT_UNBOUNDED )); then
    _limit_pick "$lo" "$hi"; _fmt_limit "$_pick"
    # Exact once the range is within 1% of its top; ~ until then.
    if (( (hi - lo) * 100 <= hi )); then limit_val=$_fmt; else limit_val="~$_fmt"; fi
  fi
fi

# ── Effort — reasoning effort level, when the model exposes one ───────
#
# .effort.level is absent (not null) on models without an effort parameter, so
# `val` yields "" and the column drops out on its own — the same idiom the vim
# and git columns use. Brightness ramp, not the tier ramp — see effort_color.

effort_val="" effort_clr=""
if [ -n "$effort_lvl" ]; then
  effort_val="$effort_lvl"
  effort_clr=$(effort_color "$effort_lvl")
fi

# ── Quota — 5-hour and 7-day rate limits (subscription only) ─────────
#
# Both ride on the anthropic-ratelimit-unified-* response headers, so Claude
# Code refreshes them on every API call: these are live to within one tick.
#
# The 5-hour header doubles as its own reset clock. resets_at comes from the
# same headers, so it costs nothing extra; when it is missing (older payload,
# no rate limit info yet) the column falls back to the plain word.

quota_val="" quota_clr="" quota_hdr="quota"
if [ -n "$q" ]; then
  quota_clr=$(tier_color "$q")
  quota_val=$(printf '%.0f%%' "$q")
  if [ -n "$q_reset" ]; then
    clock=$(_fmt_clock "${q_reset%%.*}")
    [ -n "$clock" ] && quota_hdr="↻$clock"
  fi
fi

week_val="" week_clr=""
if [ -n "$wk" ]; then
  week_clr=$(tier_color "$wk")
  week_val=$(printf '%.0f%%' "$wk")
fi

# ── Weekly per-model quotas (e.g. Fable) ─────────────────────────────
#
# These are not in the status line payload — it carries only five_hour and
# seven_day. /usage gets them from GET /api/oauth/usage, and Claude Code only
# persists that response (~/.claude.json, cachedUsageUtilization) when you open
# the /usage dialog, so its copy is usually hours old. statusline-usage.sh keeps
# a snapshot refreshed on a timer; we read whichever source is newer and kick
# off a detached refresh when the winner is aging. The status line itself never
# touches the network, so it cannot stall on a slow request.
#
# When a refresh is failing (expired token, offline, rate limited) the value
# goes dim and picks up an age suffix (17% ·2h) rather than quietly presenting
# old data as current.
#
# The snapshot is fetched with the login's OAuth token, so its buckets
# describe the subscription account, not whichever backend a session rides:
# on a key or a gateway the login stays on disk and its bucket would keep
# ticking beside a profile that says api. So both the read and the refresh
# run only while no signal identified a different backend (login_in_play,
# set in the profile section); a sibling session still on the subscription
# keeps the snapshot fresh on its own ticks.

# Both snapshots belong to the login in the config directory, so both follow
# CLAUDE_CONFIG_DIR: a second config directory signed into another account
# must not read, or refresh into, the first one's numbers. Claude Code keeps
# its own .claude.json inside CLAUDE_CONFIG_DIR when that is set, and in the
# home directory otherwise.
USAGE_CACHE="${CLAUDE_USAGE_CACHE:-${CLAUDE_CONFIG_DIR:-$HOME/.claude}/statusline-usage.json}"
USAGE_FALLBACK="${CLAUDE_USAGE_FALLBACK:-${CLAUDE_CONFIG_DIR:+$CLAUDE_CONFIG_DIR/.claude.json}}"
USAGE_FALLBACK="${USAGE_FALLBACK:-$HOME/.claude.json}"
USAGE_REFRESH="${CLAUDE_USAGE_REFRESH:-$(dirname "$0")/statusline-usage.sh}"
USAGE_TTL="${CLAUDE_USAGE_TTL:-300}"
USAGE_STALE_AFTER="${CLAUDE_USAGE_STALE_AFTER:-900}"

snap_files=()
[ -r "$USAGE_CACHE" ]    && snap_files+=("$USAGE_CACHE")
[ -r "$USAGE_FALLBACK" ] && snap_files+=("$USAGE_FALLBACK")

snap_ms="" scoped_pairs=""
if [ "${login_in_play:-}" = 1 ] && [ "${#snap_files[@]}" -gt 0 ]; then
  # Our snapshot is {fetchedAtMs, utilization}; Claude Code nests the same shape
  # under .cachedUsageUtilization — so one expression reads both.
  { read -r snap_ms; read -r scoped_pairs; } < <(jq -rs '
      [ .[]
        | (.cachedUsageUtilization // .)
        | select(type == "object" and (.fetchedAtMs | type) == "number") ]
      | (max_by(.fetchedAtMs) // {})
      | ((.fetchedAtMs // "") | tostring),
        ([ (.utilization.limits // [])[]
           | select(.kind == "weekly_scoped" and .percent != null)
           | select(.scope.model.display_name != null)
           | "\(.scope.model.display_name)=\(.percent)" ] | join(","))' \
      "${snap_files[@]}" 2>/dev/null)
fi

snap_age=""
[ -n "$snap_ms" ] && snap_age=$(( $(date +%s) - ${snap_ms%%.*} / 1000 ))

if [ "${login_in_play:-}" = 1 ] && [ -x "$USAGE_REFRESH" ] && { [ -z "$snap_age" ] || [ "$snap_age" -ge "$USAGE_TTL" ]; }; then
  # Detached, all three descriptors closed — the status line must reach EOF on
  # stdout immediately regardless of how long the refresh takes.
  ( "$USAGE_REFRESH" >/dev/null 2>&1 </dev/null & )
fi

scoped_hdrs=() scoped_vals=() scoped_clrs=()
if [ -n "$scoped_pairs" ]; then
  age_sfx=""
  if [ -n "$snap_age" ] && [ "$snap_age" -ge "$USAGE_STALE_AFTER" ]; then
    if [ "$snap_age" -ge 3600 ]; then
      age_sfx=" ·$(( snap_age / 3600 ))h"
    else
      age_sfx=" ·$(( snap_age / 60 ))m"
    fi
  fi
  IFS=',' read -ra scoped_list <<< "$scoped_pairs"
  for pair in "${scoped_list[@]}"; do
    name=${pair%%=*} pct=${pair##*=}
    if [ -n "$age_sfx" ]; then clr=$'\033[2m'; else clr=$(tier_color "$pct"); fi
    scoped_hdrs+=("$(printf '%s' "$name" | tr '[:upper:]' '[:lower:]')")
    scoped_vals+=("$(printf '%.0f%%%s' "$pct" "$age_sfx")")
    scoped_clrs+=("$clr")
  done
fi

# ── Cost — estimated session cost (all backends) ─────────────────────
#
# Cents are the useful resolution here; the extra two digits only ever changed
# how wide the column was. Sub-cent sessions therefore read $0.00 until they
# cross a cent.

cost_disp=""
[ -n "$cost_val" ] && cost_disp=$(printf '$%.2f' "$cost_val")

# ── Process memory (walk up to find Claude Code's node process) ──────

mem_val=""
cc_pid=$PPID
comm=$(_proc_comm "$cc_pid")
case "$comm" in
  node|claude) ;;
  *) cc_pid=$(_proc_ppid "$cc_pid") ;;
esac
if [ -n "$cc_pid" ]; then
  vmrss=$(_proc_rss_kb "$cc_pid")
  if [ -n "$vmrss" ] && [ "$vmrss" -gt 0 ] 2>/dev/null; then
    mem_val=$(awk "BEGIN {printf \"%.1f MB\", $vmrss / 1024}")
  fi
fi

# ── Workspace — fit the path into the room the other columns leave ───
#
# A deep working directory would otherwise push every column after it off the
# right edge. The payload carries no width, but Claude Code sets COLUMNS to the
# terminal width before it runs the script, so the path gets whatever the other
# columns leave, and never less than its header. Without COLUMNS (an older
# Claude Code, or a run by hand) the path is shown whole.
#
# Claude Code draws the line two columns in from each edge and cuts what
# overflows with "…": on a 120-column terminal (2.1.306) a row ends at column
# 118 and holds 116 characters. Both insets come off the width first.
EDGE=4

# Each step gives up the least useful part left. The leaf is where you are, so
# it survives longest; inside a repository its name stands in for everything up
# to its root; the directories in the middle go before either:
#   ~/projects/demo-app/build/runs/run-01/records/02-lesson/attempt-000
#   demo-app/build/runs/run-01/records/02-lesson/attempt-000
#   demo-app/…/02-lesson/attempt-000
#   demo-app/…/attempt-000
#   …/attempt-000
#   attempt-000
#   attempt-0…
# Outside a repository the anchor is ~ (or /) instead of a name: ~/…/attempt-000.
# fit_path in harnesses/codex/_statusline.py is the same rule, tested at the
# same boundaries; a change to one belongs in both.

# Drop characters from the end of $_cut until it is at most $1 wide. In a
# byte-counting locale ${s%?} drops one byte, but a continuation byte does not
# count toward the width, so the loop only stops after dropping a character's
# lead byte: a cut never splits a character.
_trim() {
  _width "$_cut"
  while (( _w > $1 )) && [ -n "$_cut" ]; do
    _cut=${_cut%?}
    _width "$_cut"
  done
}

# The workspace path fitted into $1 columns, into $_fit.
_fit_path() {
  local room=$1 anchor rest leaf tail up next marker mw
  _fit=$short_cwd
  _width "$_fit"; (( _w <= room )) && return 0
  if [ -n "$repo_top" ]; then
    anchor=${repo_top##*/} rest=$repo_sub
    _fit=$anchor${rest:+/$rest}
    _width "$_fit"; (( _w <= room )) && return 0
  elif [[ $short_cwd == */* ]]; then
    anchor=${short_cwd%%/*} rest=${short_cwd#*/}
  else
    anchor=$short_cwd rest=""
  fi
  # At the repository root the name is all there is, so it is the leaf.
  leaf=${rest##*/}
  [ -n "$rest" ] || leaf=$anchor
  # The longest run of trailing directories that fits behind the anchor, then
  # behind no anchor at all. A marker never stands for nothing. Behind the
  # anchor and in front of every directory it would be wider than the whole
  # path, which did not fit; on its own it stands at least for the anchor.
  if [ -n "$rest" ]; then
    for marker in "$anchor/…/" "…/"; do
      _width "$marker"; mw=$_w
      _width "$leaf"; (( mw + _w <= room )) || continue
      tail=$leaf up=$rest
      while [[ $up == */* ]]; do
        up=${up%/*}
        next=${up##*/}/$tail
        _width "$next"; (( mw + _w <= room )) || break
        tail=$next
      done
      _fit=$marker$tail
      return 0
    done
  fi
  _fit=$leaf
  _width "$_fit"; (( _w <= room )) && return 0
  _cut=$leaf; _trim $(( room - 1 )); _fit=$_cut…
}

# ── Build two-row output ────────────────────────────────────────────
#
# Columns are collected first and drawn after, because the workspace's width
# depends on every column that follows it.

DIM=$'\033[2m'  RST=$'\033[0m'  BOLD=$'\033[1m'
SEP="   "
heads=() vals=() clrs=()

# Headers and values go in printable: the per-model headers come from the usage
# API and the profile from the credentials file, and neither is ours to trust.
col() {
  _printable "$1"; heads+=("$_p")
  _printable "$2"; vals+=("$_p")
  clrs+=("$3")
}

# Width of column $1, its header or its value, whichever is wider, into $_w.
_colw() {
  _width "${vals[$1]}"; local w=$_w
  _width "${heads[$1]}"; (( _w < w )) && _w=$w
  return 0
}

[ -n "$vim_mode" ] && col "mode" "[${vim_mode:0:3}]" $'\033[1;35m'
ws_i=${#heads[@]}
col "workspace" "$short_cwd" "$BOLD"$'\033[34m'
[ -n "$git_val" ]   && col "branch"     "$git_val"     $'\033[33m'
[ -n "$model_val" ] && col "model"      "$model_val"   $'\033[32m'
[ -n "$effort_val" ] && col "effort"    "$effort_val"  "$effort_clr"
[ -n "$ctx_val" ]   && col "context"    "$ctx_val"     "$ctx_clr"
[ -n "$limit_val" ] && col "limit"      "$limit_val"   $'\033[36m'
[ -n "$cost_disp" ] && col "cost"       "$cost_disp"   $'\033[36m'
[ -n "$quota_val" ] && col "$quota_hdr" "$quota_val"   "$quota_clr"
[ -n "$week_val" ]  && col "week"       "$week_val"    "$week_clr"
for i in "${!scoped_vals[@]}"; do
                       col "${scoped_hdrs[$i]}" "${scoped_vals[$i]}" "${scoped_clrs[$i]}"
done
# profile last — a near-fixed plan marker earns less width than the live
# columns, so it sits out of the way beside memory rather than up front. It
# drops out when nothing identifies the backend, like every other column.
[ -n "$profile_val" ] && col "profile" "$profile_val" "$profile_clr"
[ -n "$mem_val" ]   && col "memory"     "$mem_val"     $'\033[36m'

if [[ ${COLUMNS:-} =~ ^[0-9]+$ ]]; then
  room=$(( COLUMNS - EDGE ))
  for i in "${!heads[@]}"; do
    (( i == ws_i )) && continue
    _colw "$i"; room=$(( room - _w - ${#SEP} ))
  done
  _width "${heads[ws_i]}"; (( room < _w )) && room=$_w
  _fit_path "$room"; vals[ws_i]=$_fit
fi

# Separators go between columns only: a trailing one would spend three of the
# columns Claude Code can draw on padding nobody sees.
hdr="" val=""
for i in "${!heads[@]}"; do
  _colw "$i"; w=$_w
  (( i > 0 )) && { hdr+=$SEP; val+=$SEP; }
  hdr+="${DIM}$(pad "${heads[i]}" "$w")${RST}"
  val+="${clrs[i]}$(pad "${vals[i]}" "$w")${RST}"
done

# Colors are escape bytes already, so the rows print as data: %b would expand a
# backslash in a directory name, and \c in one would end the line there.
printf '%s\n%s' "$hdr" "$val"
