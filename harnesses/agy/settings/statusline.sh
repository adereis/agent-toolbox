#!/usr/bin/env bash
# Antigravity CLI (agy) status line — two-row columnar layout
# Row 1: dim column headers  |  Row 2: colored values
#
# Mimics harnesses/claude-code/settings/statusline.sh adapted to Antigravity
# CLI's statusLine JSON payload.
#
# Fields (when available):
#   mode | workspace | branch | model | effort | context | cost |
#   ↻HH:MM / week / <quota buckets> | cycle | sandbox | profile | memory
#
# Order groups by what a column is about: the conversation (context, cost),
# then the account quota windows (↻HH:MM, week, other buckets), then active
# CLI modes (cycle, sandbox), then account/process metadata (profile, memory).
#
# Usage columns change color by tier (percent used):
#   green (<50%) → yellow (50-79%) → red (≥80%)
#
# Platform support: Linux and macOS (memory detection adapts automatically)
#
# Usage: Configure in ~/.gemini/antigravity-cli/settings.json:
#   "statusLine": {
#     "type": "command",
#     "command": "~/.gemini/antigravity-cli/statusline.sh"
#   }

_usage='usage: statusline.sh < payload.json
  Render the two-row columnar status line for Antigravity CLI (agy).'

case "$#:${1:-}" in
  0:)            ;;
  1:-h|1:--help) printf '%s\n' "$_usage"; exit 0 ;;
  *)             printf 'statusline.sh: unexpected arguments: %s\n%s\n' "$*" "$_usage" >&2
                 exit 2 ;;
esac

input=$(cat)

# ── Platform detection (once) ───────────────────────────────────────
_PLATFORM=$(uname -s)

# Bash's ${#s} counts characters under a UTF-8 LC_CTYPE but *bytes* under C or
# POSIX. We emit non-ASCII glyphs (↻ in reset headers, … in shortened paths),
# so probe once instead of assuming the caller's locale.
_MB=0
_probe='·'; [ "${#_probe}" -eq 1 ] || _MB=1

# ── Helpers ──────────────────────────────────────────────────────────

# Display width of $1, into $_w. In a byte-counting locale the UTF-8
# continuation bytes (0x80–0xBF) are dropped so the character count holds.
_w=0
_width() {
  local s=$1
  [ "$_MB" -eq 1 ] && s=${s//[$'\200'-$'\277']/}
  _w=${#s}
}

# Free text bound for the terminal, into $_p: every control character becomes
# ?, so a directory name or field value can neither break the two rows nor
# start an escape sequence.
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

# Usage tier: green under half, yellow approaching, red at 80%+.
tier_color() {
  local i=${1%%.*}
  if   [ "${i:-0}" -ge 80 ] 2>/dev/null; then printf '\033[31m'
  elif [ "${i:-0}" -ge 50 ] 2>/dev/null; then printf '\033[33m'
  else                                        printf '\033[32m'
  fi
}

# Effort (reasoning) intensity as brightness on a single hue: dim when low,
# bold when max, normal in between. Off the green→red tier ramp on purpose.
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

_proc_rss_kb() {
  case "$_PLATFORM" in
    Linux)  awk '/^VmRSS:/ {print $2}' "/proc/$1/status" 2>/dev/null ;;
    Darwin) ps -o rss= -p "$1" 2>/dev/null | tr -d ' ' ;;
  esac
}

# Epoch seconds → local HH:MM.
_fmt_clock() {
  case "$_PLATFORM" in
    Darwin) date -r "$1" +%H:%M 2>/dev/null ;;
    *)      date -d "@$1" +%H:%M 2>/dev/null ;;
  esac
}

# ── Extract all fields in one jq call ────────────────────────────────
# Each value ends in a NUL and is read whole with IFS emptied so empty fields,
# spaces, and newlines in paths survive intact.

{
  IFS= read -r -d '' vim_mode
  IFS= read -r -d '' cwd
  IFS= read -r -d '' model_val
  IFS= read -r -d '' effort_lvl
  IFS= read -r -d '' ctx_pct
  IFS= read -r -d '' ctx_size
  IFS= read -r -d '' cost_val
  IFS= read -r -d '' vcs_type
  IFS= read -r -d '' cycle_mode
  IFS= read -r -d '' sandbox_on
  IFS= read -r -d '' plan_tier
  IFS= read -r -d '' term_width
  IFS= read -r -d '' quota_rows
} < <(printf '%s' "$input" | jq -j '
    def val: if . == null then "" else tostring | explode | map(select(. != 0)) | implode end;
    def clean: val | gsub("[[:cntrl:]]+"; " ");
    def clamp_pct: if . < 0 then 0 elif . > 100 then 100 else . end;
    # Format quota buckets as unit-separator records joined by newlines, sorted
    # with short windows (5h/hourly/session) before weekly/longer buckets.
    # Unstarted buckets (0% used with no positive reset countdown, e.g. unused
    # model groups whose reset_time is epoch 0) are omitted.
    def quota_list:
      (.quota // {})
      | if type != "object" then ""
        else
          to_entries
          | map(select(.value | type == "object" and (.remaining_fraction | type) == "number"))
          | map({
              key: (.key | clean),
              used: (((1 - .value.remaining_fraction) * 100) | round | clamp_pct),
              reset_s: (if (.value.reset_in_seconds | type) == "number" and .value.reset_in_seconds > 0
                        then (.value.reset_in_seconds | floor) else null end),
              disabled: (if .value.disabled == true then "1" else "" end),
              short: (if (.key | test("(weekly|7d)$"; "i")) then false
                      elif (.key | test("(5h|hourly|session)$"; "i")) then true
                      elif (.value.reset_in_seconds | type) == "number" and .value.reset_in_seconds > 0
                      then (.value.reset_in_seconds <= 86400)
                      else false end)
            })
          | map(select(.used > 0 or .reset_s != null))
          | sort_by([(if .short then 0 else 1 end), (.reset_s // 999999999), .key])
          | map([.key, (.used | tostring), (if .reset_s != null then (.reset_s | tostring) else "" end), .disabled, (if .short then "1" else "" end)] | join("\u001f"))
          | join("\n")
        end;
    ((.vim.mode | val),
    ((.workspace.current_dir // .cwd) | val),
    ((if .model | type == "object" then (.model.display_name // .model.id)
      else .model end) | val),
    ((if .model | type == "object" then .model.effort else null end) | val),
    (.context_window.used_percentage | val),
    (.context_window.context_window_size | val),
    (.cost.total_usd | val),
    (.vcs.type | val),
    (.cycle_mode | val),
    (if .sandbox.enabled == true then "1" else "" end),
    (.plan_tier | val),
    (.terminal_width | val),
    quota_list) + "\u0000"')

# ── Vim mode ─────────────────────────────────────────────────────────

vim_disp=""
if [ -n "$vim_mode" ]; then
  case "$vim_mode" in
    "VISUAL LINE") vim_disp="[V-L]" ;;
    *)             vim_disp="[${vim_mode:0:3}]" ;;
  esac
fi

# ── Workspace path ───────────────────────────────────────────────────
# ~ stands for $HOME only on a whole-directory match; HOME is compared as a
# literal string, never as a pattern, and a trailing slash is ignored.

home=${HOME%/}
short_cwd=$cwd
if [ -n "$home" ]; then
  case "$cwd" in
    "$home")   short_cwd="~" ;;
    "$home"/*) short_cwd="~${cwd#"$home"}" ;;
  esac
fi
_printable "$short_cwd"; short_cwd=$_p

# ── Model and effort ─────────────────────────────────────────────────
# agy often includes the effort in display_name, e.g. "Gemini 4 Argon (Medium)",
# while also sending .model.effort. Strip the redundant trailing qualifier so
# the model and effort columns do not repeat each other.

effort_val="" effort_clr=""
if [ -n "$effort_lvl" ]; then
  effort_val=$(printf '%s' "$effort_lvl" | tr '[:upper:]' '[:lower:]')
  effort_clr=$(effort_color "$effort_val")
  if [ -n "$model_val" ]; then
    model_lower=$(printf '%s' "$model_val" | tr '[:upper:]' '[:lower:]')
    suffix=" ($effort_val)"
    if [[ $model_lower == *"$suffix" ]]; then
      model_val=${model_val:0:$(( ${#model_val} - ${#suffix} ))}
    fi
  fi
fi

model_val="${model_val% (1M context)}"

ctx_size="${ctx_size%%.*}"
if [ -n "$model_val" ] && [[ $ctx_size =~ ^[0-9]+$ ]] && (( ctx_size > 0 && ctx_size < 1000000 )); then
  model_val="$model_val [$(( ctx_size / 1000 ))k]"
fi

# ── Git branch + dirty state ────────────────────────────────────────

git_val="" repo_top="" repo_sub=""
if [ -n "$cwd" ] && { [ -z "$vcs_type" ] || [ "$vcs_type" = "git" ]; } &&
   git -C "$cwd" rev-parse --git-dir >/dev/null 2>&1; then
  branch=$(git -C "$cwd" --no-optional-locks symbolic-ref --short HEAD 2>/dev/null ||
           git -C "$cwd" --no-optional-locks rev-parse --short HEAD 2>/dev/null || true)
  d="" s="" u=""
  git -C "$cwd" --no-optional-locks diff --quiet 2>/dev/null || d='*'
  git -C "$cwd" --no-optional-locks diff --cached --quiet 2>/dev/null || s='+'
  git -C "$cwd" --no-optional-locks ls-files --others --exclude-standard 2>/dev/null \
    | head -1 | grep -q . && u='?' || true
  git_val="${branch}${d}${s}${u}"
  repo_top=$(git -C "$cwd" --no-optional-locks rev-parse --show-toplevel 2>/dev/null && echo /)
  repo_sub=$(git -C "$cwd" --no-optional-locks rev-parse --show-prefix 2>/dev/null && echo /)
  repo_top=${repo_top%$'\n/'} repo_sub=${repo_sub%$'\n/'}
  repo_sub=${repo_sub%/}
  _printable "$repo_top"; repo_top=$_p
  _printable "$repo_sub"; repo_sub=$_p
fi

# ── Context and cost ─────────────────────────────────────────────────

ctx_val="" ctx_clr=""
if [ -n "$ctx_pct" ]; then
  ctx_clr=$(tier_color "$ctx_pct")
  ctx_val=$(printf '%.0f%%' "$ctx_pct")
fi

cost_disp=""
[ -n "$cost_val" ] && cost_disp=$(printf '$%.2f' "$cost_val")

# ── Quota buckets ────────────────────────────────────────────────────
# agy reports remaining_fraction; jq converted it to percent used so the
# green→yellow→red scale matches Claude Code and Codex. Unstarted buckets
# (0% used with reset_in_seconds <= 0) were already dropped. A lone short
# window wears its local reset time (↻HH:MM) as the header; multiple short
# windows prefix it with their group name. A lone weekly bucket wears "week".

quota_hdrs=() quota_vals=() quota_clrs=()
if [ -n "$quota_rows" ]; then
  now_epoch=$(date +%s)
  short_count=0
  weekly_count=0
  q_keys=() q_useds=() q_resets=() q_disables=() q_shorts=()
  while IFS=$'\x1f' read -r qk qu qr qd qs; do
    [ -n "$qk" ] || continue
    q_keys+=("$qk") q_useds+=("$qu") q_resets+=("$qr") q_disables+=("$qd") q_shorts+=("$qs")
    qk_low=$(printf '%s' "$qk" | tr '[:upper:]' '[:lower:]')
    if [ "$qs" = "1" ]; then
      short_count=$(( short_count + 1 ))
    elif [ "$qk_low" = "weekly" ] || [[ $qk_low == *-weekly ]]; then
      weekly_count=$(( weekly_count + 1 ))
    fi
  done <<< "$quota_rows"

  for i in "${!q_keys[@]}"; do
    qk=${q_keys[i]} qu=${q_useds[i]} qr=${q_resets[i]} qd=${q_disables[i]} qs=${q_shorts[i]}
    qk_low=$(printf '%s' "$qk" | tr '[:upper:]' '[:lower:]')
    hdr="$qk_low"
    if [ "$qs" = "1" ] && [[ $qr =~ ^[0-9]+$ ]] && (( qr > 0 )); then
      clock=$(_fmt_clock "$(( now_epoch + qr ))")
      if [ -n "$clock" ]; then
        if [ "$short_count" -eq 1 ]; then
          hdr="↻$clock"
        else
          prefix=${qk_low%-5h}; prefix=${prefix%-hourly}; prefix=${prefix%-session}
          if [ -n "$prefix" ] && [ "$prefix" != "$qk_low" ]; then
            hdr="${prefix}↻$clock"
          else
            hdr="↻$clock"
          fi
        fi
      fi
    elif [ "$qk_low" = "weekly" ] || [[ $qk_low == *-weekly ]]; then
      if [ "$weekly_count" -eq 1 ]; then
        hdr="week"
      else
        hdr=${qk_low%-weekly}
      fi
    fi
    if [ "$qd" = "1" ]; then
      clr=$'\033[2m'
    else
      clr=$(tier_color "$qu")
    fi
    quota_hdrs+=("$hdr")
    quota_vals+=("${qu}%")
    quota_clrs+=("$clr")
  done
fi

# ── Active CLI modes (cycle_mode, sandbox) ───────────────────────────

cycle_val="" cycle_clr=""
if [ -n "$cycle_mode" ]; then
  cycle_val="$cycle_mode"
  case "$cycle_mode" in
    auto|plan) cycle_clr=$'\033[33m' ;;
    *)         cycle_clr=$'\033[36m' ;;
  esac
fi

# ── Profile ──────────────────────────────────────────────────────────

profile_val="" profile_clr=$'\033[36m'
if [ -n "$plan_tier" ]; then
  profile_val=$(printf '%s' "$plan_tier" | tr '[:upper:]' '[:lower:]')
elif [ -n "${GEMINI_API_KEY:-}" ] || [ -n "${GOOGLE_API_KEY:-}" ]; then
  profile_val="api" profile_clr=$'\033[2m'
fi

# ── Process memory (walk up to find agy's process) ───────────────────

mem_val=""
agy_pid=""
walk=$PPID
for _ in 1 2 3 4; do
  [ -n "$walk" ] && [ "$walk" -gt 1 ] 2>/dev/null || break
  comm=$(_proc_comm "$walk")
  case "$comm" in
    agy|antigravity*) agy_pid=$walk; break ;;
  esac
  walk=$(_proc_ppid "$walk")
done
[ -n "$agy_pid" ] || agy_pid=$PPID
if [ -n "$agy_pid" ]; then
  vmrss=$(_proc_rss_kb "$agy_pid")
  if [ -n "$vmrss" ] && [ "$vmrss" -gt 0 ] 2>/dev/null; then
    mem_val=$(awk "BEGIN {printf \"%.1f MB\", $vmrss / 1024}")
  fi
fi

# ── Workspace — fit the path into the room the other columns leave ───
# Same repo-aware shortening rule as harnesses/claude-code/settings/statusline.sh
# and harnesses/codex/_statusline.py; a change to one belongs in all three.

EDGE=4

_trim() {
  _width "$_cut"
  while (( _w > $1 )) && [ -n "$_cut" ]; do
    _cut=${_cut%?}
    _width "$_cut"
  done
}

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
  leaf=${rest##*/}
  [ -n "$rest" ] || leaf=$anchor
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

DIM=$'\033[2m'  RST=$'\033[0m'  BOLD=$'\033[1m'
SEP="   "
heads=() vals=() clrs=()

col() {
  _printable "$1"; heads+=("$_p")
  _printable "$2"; vals+=("$_p")
  clrs+=("$3")
}

_colw() {
  _width "${vals[$1]}"; local w=$_w
  _width "${heads[$1]}"; (( _w < w )) && _w=$w
  return 0
}

[ -n "$vim_disp" ]    && col "mode"      "$vim_disp"    $'\033[1;35m'
ws_i=${#heads[@]}
col "workspace" "$short_cwd" "$BOLD"$'\033[34m'
[ -n "$git_val" ]     && col "branch"    "$git_val"     $'\033[33m'
[ -n "$model_val" ]   && col "model"     "$model_val"   $'\033[32m'
[ -n "$effort_val" ]  && col "effort"    "$effort_val"  "$effort_clr"
[ -n "$ctx_val" ]     && col "context"   "$ctx_val"     "$ctx_clr"
[ -n "$cost_disp" ]   && col "cost"      "$cost_disp"   $'\033[36m'
for i in "${!quota_vals[@]}"; do
                         col "${quota_hdrs[$i]}" "${quota_vals[$i]}" "${quota_clrs[$i]}"
done
[ -n "$cycle_val" ]   && col "cycle"     "$cycle_val"   "$cycle_clr"
[ "$sandbox_on" = 1 ] && col "sandbox"   "on"           $'\033[36m'
[ -n "$profile_val" ] && col "profile"   "$profile_val" "$profile_clr"
[ -n "$mem_val" ]     && col "memory"    "$mem_val"     $'\033[36m'

width_limit=""
if [[ $term_width =~ ^[0-9]+$ ]] && (( term_width > 0 )); then
  width_limit=$term_width
elif [[ ${COLUMNS:-} =~ ^[0-9]+$ ]] && (( COLUMNS > 0 )); then
  width_limit=$COLUMNS
fi

if [ -n "$width_limit" ]; then
  room=$(( width_limit - EDGE ))
  for i in "${!heads[@]}"; do
    (( i == ws_i )) && continue
    _colw "$i"; room=$(( room - _w - ${#SEP} ))
  done
  _width "${heads[ws_i]}"; (( room < _w )) && room=$_w
  _fit_path "$room"; vals[ws_i]=$_fit
fi

hdr="" val=""
for i in "${!heads[@]}"; do
  _colw "$i"; w=$_w
  (( i > 0 )) && { hdr+=$SEP; val+=$SEP; }
  hdr+="${DIM}$(pad "${heads[i]}" "$w")${RST}"
  val+="${clrs[i]}$(pad "${vals[i]}" "$w")${RST}"
done

printf '%s\n%s' "$hdr" "$val"
