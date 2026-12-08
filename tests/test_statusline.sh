#!/bin/bash
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
source "$SCRIPT_DIR/test_helper.sh"
SCRIPT="$SCRIPT_DIR/../harnesses/claude-code/settings/statusline.sh"

# Keep the suite hermetic. Without these the status line would read the real
# usage snapshot and spawn the real refresher, i.e. hit the network from a test.
FIXTURES=$(mktemp -d)
trap 'rm -rf "$FIXTURES"' EXIT
export CLAUDE_USAGE_CACHE="$FIXTURES/absent.json"
export CLAUDE_USAGE_FALLBACK="$FIXTURES/absent.json"
export CLAUDE_USAGE_REFRESH="$FIXTURES/no-such-refresher"

# Same reason, for the profile column: it reads the real OAuth credentials to
# name the plan, so point it at a fixture and clear every variable that names
# a backend — the suite often runs inside a session whose gateway profile
# exports a base URL and pins the cloud switches.
export CLAUDE_USAGE_CREDS="$FIXTURES/absent-creds.json"
unset CLAUDE_CODE_USE_VERTEX CLAUDE_CODE_USE_BEDROCK CLAUDE_CODE_USE_FOUNDRY \
      CLAUDE_CODE_OAUTH_TOKEN ANTHROPIC_PROFILE \
      ANTHROPIC_API_KEY ANTHROPIC_AUTH_TOKEN ANTHROPIC_BASE_URL

# COLUMNS shrinks the workspace path to fit. Tests that want a width say so.
unset COLUMNS

# Pass when the command given succeeds. On failure it shows the last agent
# panel reply when there is one, else the last main-line output.
assert_true() {
    if "$@" > /dev/null; then
        (( _pass++ ))
    else
        (( _fail++ ))
        echo "  FAIL: $_test_name"
        echo "    reply: ${_json:-$_stdout}"
    fi
}

# OAuth credentials in the shape Claude Code writes them. The token is here
# because the real file has one and the column must ignore it, not because
# anything reads it.
creds() {
    printf '{"claudeAiOauth":{"accessToken":"sk-ant-oat-EXAMPLE-NOT-A-REAL-TOKEN","subscriptionType":%s,"rateLimitTier":%s}}' \
        "$1" "$2" > "$FIXTURES/creds.json"
    export CLAUDE_USAGE_CREDS="$FIXTURES/creds.json"
}

# Write a usage snapshot aged $1 seconds, in the shape statusline-usage.sh
# produces. $3 wraps it as Claude Code's ~/.claude.json when set.
snapshot() {
    local age=$1 path=$2 wrap=${3:-}
    local body
    body=$(printf '{"fetchedAtMs":%s,"utilization":{"limits":[{"kind":"weekly_all","percent":40,"scope":null},{"kind":"weekly_scoped","percent":17,"scope":{"model":{"display_name":"Fable"}}}]}}' \
        "$(( ($(date +%s) - age) * 1000 ))")
    if [ -n "$wrap" ]; then
        printf '{"cachedUsageUtilization":%s}' "$body" > "$path"
    else
        printf '%s' "$body" > "$path"
    fi
}

test_begin "outputs current directory from input"
run_hook "$SCRIPT" '{"workspace":{"current_dir":"/home/testuser/project"},"context_window":{},"cost":{}}'
assert_output_contains "/home/testuser/project"

test_begin "abbreviates home directory to ~"
run_hook "$SCRIPT" '{"workspace":{"current_dir":"'"$HOME"'/myproj"},"context_window":{},"cost":{}}'
assert_output_contains "~/myproj"

test_begin "abbreviates home itself to a bare ~"
HOME=/home/testuser run_hook "$SCRIPT" '{"workspace":{"current_dir":"/home/testuser"},"context_window":{},"cost":{}}'
assert_output_contains '\[34m~  '   # the blue workspace value, then its padding

test_begin "leaves a sibling of home unabbreviated"
HOME=/home/testuser run_hook "$SCRIPT" '{"workspace":{"current_dir":"/home/testuser2/proj"},"context_window":{},"cost":{}}'
assert_output_contains "/home/testuser2/proj"
assert_output_lacks "~"

test_begin "compares HOME as a string, not a pattern"
HOME='/home/[t]estuser' run_hook "$SCRIPT" '{"workspace":{"current_dir":"/home/testuser/proj"},"context_window":{},"cost":{}}'
assert_output_contains "/home/testuser/proj"
assert_output_lacks "~"

test_begin "ignores a trailing slash on HOME"
HOME=/home/testuser/ run_hook "$SCRIPT" '{"workspace":{"current_dir":"/home/testuser/proj"},"context_window":{},"cost":{}}'
assert_output_contains "~/proj"

test_begin "abbreviates nothing when HOME is /"
HOME=/ run_hook "$SCRIPT" '{"workspace":{"current_dir":"/srv/proj"},"context_window":{},"cost":{}}'
assert_output_contains "/srv/proj"
assert_output_lacks "~"

test_begin "shows the context percentage under a 'context' header"
run_hook "$SCRIPT" '{"workspace":{"current_dir":"'"$PWD"'"},"context_window":{"used_percentage":42},"cost":{}}'
assert_output_contains "context"
assert_output_contains "42%"

test_begin "never heads a column 'session', the 5-hour limit's name upstream"
assert_output_lacks "session"

test_begin "percentages carry no 'used' suffix"
assert_output_lacks "used"

test_begin "shows no limit before the first request"
assert_output_lacks "limit"

# The limit columns keep a range per session under XDG cache; give them a
# private one. ctx SESSION PCT TOKENS [WINDOW] [MODEL] builds a payload whose
# tokens all sit in input_tokens, the way Claude Code reports a request.
export XDG_CACHE_HOME="$FIXTURES/cache"
LIMITS="$XDG_CACHE_HOME/agent-toolbox/statusline/limits"
ctx() {
    run_hook "$SCRIPT" '{"session_id":"'"$1"'","model":{"id":"'"${5:-claude-opus-5-5}"'","display_name":"Opus 5.5"},"workspace":{"current_dir":"'"$PWD"'"},"context_window":{"used_percentage":'"$2"',"context_window_size":'"${4:-1000000}"',"current_usage":{"input_tokens":'"$3"',"cache_creation_input_tokens":0,"cache_read_input_tokens":0,"output_tokens":900}},"cost":{}}'
}

test_begin "infers the limit from one reading, marked approximate"
ctx s-one 40 160000
assert_output_contains "context.*limit"
assert_output_contains "40%.*~400k"

test_begin "pins the limit once readings in a session bound it within 1%"
# 158000 tokens rounds to 40% of 400k from below, 161900 from above: together
# they leave 399754..400000.
ctx s-pin 40 158000
assert_output_contains "~400k"
ctx s-pin 40 161900
assert_output_contains "40%.*400k"
assert_output_lacks "~400k"

test_begin "keeps each session's range to itself"
ctx s-other 40 161900
assert_output_contains "~400k"

test_begin "names the model's window when auto-compact is off"
# The percentage then counts toward the whole window, which caps the limit.
ctx s-off 50 500000
assert_output_contains "50%.*1M"
assert_output_lacks "~1M"

test_begin "starts over when the limit changes mid-session"
ctx s-pin 33 200000
assert_output_contains "33%.*~600k"

test_begin "starts over for another model in the same session"
ctx s-model 40 158000
ctx s-model 40 161900
ctx s-model 40 161900 1000000 claude-fable-5-2
assert_output_contains "~400k"

test_begin "a reading summed from all three input fields counts the cache"
run_hook "$SCRIPT" '{"session_id":"s-sum","workspace":{"current_dir":"'"$PWD"'"},"context_window":{"used_percentage":40,"context_window_size":1000000,"total_input_tokens":5400000,"current_usage":{"input_tokens":1500,"cache_creation_input_tokens":8500,"cache_read_input_tokens":150000}},"cost":{}}'
assert_output_contains "~400k"

test_begin "shows no limit for a percentage that is not a whole number"
ctx s-frac 42.4 160000
assert_output_contains "42%"
assert_output_lacks "limit"

test_begin "builds no path from a session id that is not a plain token"
ctx '../escape' 40 160000
assert_output_contains "~400k"
assert_true [ ! -e "$XDG_CACHE_HOME/agent-toolbox/statusline/escape" ]
assert_true bash -c '! ls "$1" | grep -q escape' _ "$LIMITS"

test_begin "sweeps week-old ranges when a new session starts"
touch -d '10 days ago' "$LIMITS/s-one"
ctx s-new 40 160000
assert_true [ ! -e "$LIMITS/s-one" ]
assert_true [ -e "$LIMITS/s-pin" ]

test_begin "shows quota from 5-hour rate limit (subscription)"
run_hook "$SCRIPT" '{"workspace":{"current_dir":"'"$PWD"'"},"context_window":{},"rate_limits":{"five_hour":{"used_percentage":73}},"cost":{}}'
assert_output_contains "73%"

test_begin "shows cost in its own column, rounded to cents"
run_hook "$SCRIPT" '{"workspace":{"current_dir":"'"$PWD"'"},"context_window":{},"cost":{"total_cost_usd":1.2345}}'
assert_output_contains '$1.23'
assert_output_lacks '1.2345'

test_begin "rounds cost up at the half cent"
run_hook "$SCRIPT" '{"workspace":{"current_dir":"'"$PWD"'"},"context_window":{},"cost":{"total_cost_usd":2.9719}}'
assert_output_contains '$2.97'

# Claude Code appends " (1M context)" to display_name whenever the model id ends
# in [1m]. It is a fixed suffix, not part of the name, so the column drops it.
test_begin "drops the (1M context) qualifier from the model name"
run_hook "$SCRIPT" '{"workspace":{"current_dir":"'"$PWD"'"},"model":{"display_name":"Opus 5 (1M context)"},"context_window":{},"cost":{}}'
assert_output_contains "Opus 5"
assert_output_lacks "1M context"

test_begin "leaves a model name without the qualifier alone"
run_hook "$SCRIPT" '{"workspace":{"current_dir":"'"$PWD"'"},"model":{"display_name":"Haiku 4.5"},"context_window":{},"cost":{}}'
assert_output_contains "Haiku 4.5"

# context_window_size is the window Claude Code is actually enforcing. 1M is the
# ordinary case and stays bare; anything smaller wears its size, so a 200k session
# is visible at a glance.
test_begin "flags a sub-1M window with its size"
run_hook "$SCRIPT" '{"workspace":{"current_dir":"'"$PWD"'"},"model":{"display_name":"Opus 4.8"},"context_window":{"context_window_size":200000},"cost":{}}'
assert_output_contains "Opus 4.8 \[200k\]"

test_begin "leaves a 1M window unmarked"
run_hook "$SCRIPT" '{"workspace":{"current_dir":"'"$PWD"'"},"model":{"display_name":"Opus 4.8 (1M context)"},"context_window":{"context_window_size":1000000},"cost":{}}'
assert_output_contains "Opus 4.8"
assert_output_lacks "200k"
assert_output_lacks "1M context"

# A [1m] model capped to 200k once its 1M credits are spent: the name loses its
# "(1M context)" suffix and still gains [200k], so the demotion reads as what it is.
test_begin "flags a credit-capped 1M model as 200k"
run_hook "$SCRIPT" '{"workspace":{"current_dir":"'"$PWD"'"},"model":{"display_name":"Opus 4.8 (1M context)"},"context_window":{"context_window_size":200000},"cost":{}}'
assert_output_contains "Opus 4.8 \[200k\]"
assert_output_lacks "1M context"

test_begin "shows cost alongside quota on subscription"
run_hook "$SCRIPT" '{"workspace":{"current_dir":"'"$PWD"'"},"context_window":{},"rate_limits":{"five_hour":{"used_percentage":73}},"cost":{"total_cost_usd":1.2345}}'
assert_output_contains '$1.23'

test_begin "abbreviates vim mode to three letters"
run_hook "$SCRIPT" '{"vim":{"mode":"NORMAL"},"workspace":{"current_dir":"'"$PWD"'"},"context_window":{},"cost":{}}'
assert_output_contains '\[NOR\]'

test_begin "shows git branch in a git repo"
run_hook "$SCRIPT" '{"workspace":{"current_dir":"'"$SCRIPT_DIR/.."'"},"context_window":{},"cost":{}}'
assert_output_contains "main"

# ── 5-hour reset clock ───────────────────────────────────────────────
# resets_at arrives in the same payload as the percentage — epoch seconds, off
# the anthropic-ratelimit-unified-5h-reset response header — so the column can
# label itself with the time it resets instead of spending a header on "quota".

RESET_AT=$(( $(date +%s) + 3600 ))
RESET_HHMM=$(date -d "@$RESET_AT" +%H:%M 2>/dev/null || date -r "$RESET_AT" +%H:%M)
CLOCK_IN='{"workspace":{"current_dir":"'"$PWD"'"},"context_window":{"used_percentage":23},"rate_limits":{"five_hour":{"used_percentage":73,"resets_at":'"$RESET_AT"'}},"cost":{}}'

test_begin "heads the quota column with its local reset time"
run_hook "$SCRIPT" "$CLOCK_IN"
assert_output_contains "↻$RESET_HHMM"
assert_output_lacks "quota"

test_begin "falls back to the word 'quota' when resets_at is absent"
run_hook "$SCRIPT" '{"workspace":{"current_dir":"'"$PWD"'"},"context_window":{},"rate_limits":{"five_hour":{"used_percentage":73}},"cost":{}}'
assert_output_contains "quota"

# ${#s} counts bytes, not characters, when LC_CTYPE is C — which would pad the
# ↻ header two columns too wide. The script probes for this rather than trusting
# the caller's locale, so both runs must lay out identically.
test_begin "column widths do not depend on the caller's locale"
strip_mem() { printf '%s' "$1" | sed 's/[0-9.]* MB/MEM/'; }
run_hook "$SCRIPT" "$CLOCK_IN"
utf8_layout=$(strip_mem "$_stdout")
export LC_ALL=C
run_hook "$SCRIPT" "$CLOCK_IN"
unset LC_ALL
if [ "$utf8_layout" = "$(strip_mem "$_stdout")" ]; then
    (( _pass++ ))
else
    (( _fail++ ))
    echo "  FAIL: $_test_name"
    echo "    UTF-8: $utf8_layout"
    echo "    C:     $(strip_mem "$_stdout")"
fi

# ── Weekly quotas ────────────────────────────────────────────────────
# `week` comes from the status line payload; per-model buckets come from the
# usage snapshot, so they are tested against fixtures rather than live data.

WEEK_IN='{"workspace":{"current_dir":"'"$PWD"'"},"context_window":{},"rate_limits":{"five_hour":{"used_percentage":73},"seven_day":{"used_percentage":40}},"cost":{}}'

test_begin "shows week column from the 7-day rate limit"
run_hook "$SCRIPT" "$WEEK_IN"
assert_output_contains "week"
assert_output_contains "40%"

test_begin "omits per-model column when no usage snapshot exists"
run_hook "$SCRIPT" "$WEEK_IN"
assert_output_lacks "fable"

test_begin "shows per-model weekly column from a fresh snapshot"
snapshot 60 "$FIXTURES/fresh.json"
CLAUDE_USAGE_CACHE="$FIXTURES/fresh.json"
run_hook "$SCRIPT" "$WEEK_IN"
assert_output_contains "fable"
assert_output_contains "17%"

test_begin "does not mark a fresh snapshot as stale"
assert_output_lacks '17% ·'

test_begin "marks a stale snapshot with its age"
snapshot 7200 "$FIXTURES/stale.json"
CLAUDE_USAGE_CACHE="$FIXTURES/stale.json"
run_hook "$SCRIPT" "$WEEK_IN"
assert_output_contains '17% ·2h'

test_begin "reports staleness in minutes under an hour"
snapshot 1200 "$FIXTURES/stale20.json"
CLAUDE_USAGE_CACHE="$FIXTURES/stale20.json"
run_hook "$SCRIPT" "$WEEK_IN"
assert_output_contains '17% ·20m'

test_begin "falls back to Claude Code's own cached usage data"
CLAUDE_USAGE_CACHE="$FIXTURES/absent.json"
snapshot 60 "$FIXTURES/claude.json" wrap
CLAUDE_USAGE_FALLBACK="$FIXTURES/claude.json"
run_hook "$SCRIPT" "$WEEK_IN"
assert_output_contains "fable"
assert_output_contains "17%"

test_begin "prefers the newer of the two snapshot sources"
snapshot 7200 "$FIXTURES/old.json"
CLAUDE_USAGE_CACHE="$FIXTURES/old.json"       # ours is 2h old, Claude Code's is 1m
run_hook "$SCRIPT" "$WEEK_IN"
assert_output_lacks '·2h'

# Both snapshots belong to the login in the config directory. A second config
# directory signed into another account reads its own, never the default's.
test_begin "reads the snapshot from CLAUDE_CONFIG_DIR"
mkdir -p "$FIXTURES/config-a" "$FIXTURES/config-b" "$FIXTURES/home-empty"
snapshot 60 "$FIXTURES/config-a/statusline-usage.json"
CLAUDE_USAGE_CACHE= CLAUDE_USAGE_FALLBACK="$FIXTURES/absent.json" HOME="$FIXTURES/home-empty" \
    CLAUDE_CONFIG_DIR="$FIXTURES/config-a" run_hook "$SCRIPT" "$WEEK_IN"
assert_output_contains "fable"

test_begin "reads Claude Code's copy from CLAUDE_CONFIG_DIR"
snapshot 60 "$FIXTURES/config-b/.claude.json" wrap
CLAUDE_USAGE_CACHE="$FIXTURES/absent.json" CLAUDE_USAGE_FALLBACK= HOME="$FIXTURES/home-empty" \
    CLAUDE_CONFIG_DIR="$FIXTURES/config-b" run_hook "$SCRIPT" "$WEEK_IN"
assert_output_contains "fable"

test_begin "ignores the default config directory's snapshots"
mkdir -p "$FIXTURES/home/.claude" "$FIXTURES/config-empty"
snapshot 60 "$FIXTURES/home/.claude/statusline-usage.json"
snapshot 60 "$FIXTURES/home/.claude.json" wrap
CLAUDE_USAGE_CACHE= CLAUDE_USAGE_FALLBACK= HOME="$FIXTURES/home" \
    CLAUDE_CONFIG_DIR="$FIXTURES/config-empty" run_hook "$SCRIPT" "$WEEK_IN"
assert_output_lacks "fable"

# The snapshot is fetched with the login's OAuth token, so its buckets describe
# the subscription account. A session on another backend shows neither the
# columns nor a refresh attempt: the login stays on disk after the switch, and
# its bucket would keep ticking beside a profile that says api.

test_begin "drops per-model columns in a gateway session"
snapshot 60 "$FIXTURES/gw-fresh.json"
CLAUDE_USAGE_CACHE="$FIXTURES/gw-fresh.json"
ANTHROPIC_BASE_URL=https://gw.example.net/v1 run_hook "$SCRIPT" "$WEEK_IN"
assert_output_lacks "fable"
unset ANTHROPIC_BASE_URL

test_begin "drops per-model columns in an API key session"
ANTHROPIC_API_KEY=sk-ant-example run_hook "$SCRIPT" "$WEEK_IN"
assert_output_lacks "fable"
unset ANTHROPIC_API_KEY

# The refresh follows the same gate. The refresher below touches a marker; the
# status line runs it detached, so the positive case polls briefly for the
# marker and the negative case gives a would-be refresh time to land before
# asserting it never did.
test_begin "refreshes the snapshot while the session rides the login"
refresh_mark="$FIXTURES/refreshed"
printf '#!/bin/bash\ntouch "%s"\n' "$refresh_mark" > "$FIXTURES/refresher.sh"
chmod +x "$FIXTURES/refresher.sh"
CLAUDE_USAGE_REFRESH="$FIXTURES/refresher.sh"
CLAUDE_USAGE_CACHE="$FIXTURES/absent.json"
CLAUDE_USAGE_FALLBACK="$FIXTURES/absent.json"   # nothing to read: refresh due
run_hook "$SCRIPT" "$WEEK_IN"
for _ in 1 2 3 4 5 6 7 8 9 10; do
    [ -e "$refresh_mark" ] && break
    sleep 0.1
done
if [ -e "$refresh_mark" ]; then
    (( _pass++ ))
else
    (( _fail++ ))
    echo "  FAIL: $_test_name"
    echo "    expected the detached refresher to run"
fi
rm -f "$refresh_mark"

test_begin "spends no refresh on a gateway session"
ANTHROPIC_BASE_URL=https://gw.example.net/v1 run_hook "$SCRIPT" "$WEEK_IN"
sleep 0.5
if [ -e "$refresh_mark" ]; then
    (( _fail++ ))
    echo "  FAIL: $_test_name"
    echo "    the refresher ran although the session is not on the login"
else
    (( _pass++ ))
fi
unset ANTHROPIC_BASE_URL
export CLAUDE_USAGE_REFRESH="$FIXTURES/no-such-refresher"
export CLAUDE_USAGE_FALLBACK="$FIXTURES/absent.json"

# ── Effort (reasoning) level ─────────────────────────────────────────
# .effort.level rides in the status line payload on models that expose an
# effort parameter; it is absent (not null) otherwise, so the column vanishes
# rather than showing a placeholder.

test_begin "shows the effort level in its own column"
run_hook "$SCRIPT" '{"workspace":{"current_dir":"'"$PWD"'"},"context_window":{},"cost":{},"effort":{"level":"max"}}'
assert_output_contains "effort"
assert_output_contains "max"

test_begin "omits the effort column when the model exposes no effort parameter"
run_hook "$SCRIPT" '{"workspace":{"current_dir":"'"$PWD"'"},"context_window":{},"cost":{}}'
assert_output_lacks "effort"

# ── Profile (plan / backend) ─────────────────────────────────────────
# subscriptionType names the family and rateLimitTier the Max multiplier; the
# column is the two read together, because neither alone identifies the plan.

PROFILE_IN='{"workspace":{"current_dir":"'"$PWD"'"},"context_window":{},"cost":{}}'

test_begin "names the Max multiplier, not just the plan family"
creds '"max"' '"default_claude_max_5x"'
run_hook "$SCRIPT" "$PROFILE_IN"
assert_output_contains "max 5x"

test_begin "distinguishes Max 20x from Max 5x"
creds '"max"' '"default_claude_max_20x"'
run_hook "$SCRIPT" "$PROFILE_IN"
assert_output_contains "max 20x"

test_begin "falls back to the bare family when the tier is missing"
creds '"max"' 'null'
run_hook "$SCRIPT" "$PROFILE_IN"
assert_output_contains "max"
assert_output_lacks "5x"

test_begin "shows pro without a multiplier"
creds '"pro"' '"default_claude_zero"'
run_hook "$SCRIPT" "$PROFILE_IN"
assert_output_contains "pro"
assert_output_lacks "zero"

test_begin "passes an unrecognised plan family through unchanged"
creds '"team"' 'null'
run_hook "$SCRIPT" "$PROFILE_IN"
assert_output_contains "team"

test_begin "never leaks the access token sitting beside the plan fields"
creds '"max"' '"default_claude_max_5x"'
run_hook "$SCRIPT" "$PROFILE_IN"
assert_output_lacks "sk-ant-oat"

test_begin "Vertex overrides the plan even with credentials present"
creds '"max"' '"default_claude_max_5x"'
CLAUDE_CODE_USE_VERTEX=1 run_hook "$SCRIPT" "$PROFILE_IN"
assert_output_contains "vertex"
assert_output_lacks "max 5x"
unset CLAUDE_CODE_USE_VERTEX

# Each remaining profile test keeps the max 5x credentials fixture in place on
# purpose: every signal below must beat the login file, because the file
# survives on disk after a session switches away from it. The assignments
# precede a function call, so bash keeps them afterwards; each is cleared.

test_begin "Bedrock overrides the plan like Vertex"
CLAUDE_CODE_USE_BEDROCK=1 run_hook "$SCRIPT" "$PROFILE_IN"
assert_output_contains "bedrock"
assert_output_lacks "max 5x"
unset CLAUDE_CODE_USE_BEDROCK

test_begin "Foundry overrides the plan like Vertex"
CLAUDE_CODE_USE_FOUNDRY=1 run_hook "$SCRIPT" "$PROFILE_IN"
assert_output_contains "foundry"
assert_output_lacks "max 5x"
unset CLAUDE_CODE_USE_FOUNDRY

test_begin "a switch pinned to 0 reads as off, not on"
CLAUDE_CODE_USE_VERTEX=0 run_hook "$SCRIPT" "$PROFILE_IN"
assert_output_contains "max 5x"
unset CLAUDE_CODE_USE_VERTEX

test_begin "an explicit API key overrides the credentials file"
ANTHROPIC_API_KEY=sk-ant-example run_hook "$SCRIPT" "$PROFILE_IN"
assert_output_contains "api"
assert_output_lacks "max 5x"
unset ANTHROPIC_API_KEY

test_begin "an auth token is a key-based backend too"
ANTHROPIC_AUTH_TOKEN=example-bearer run_hook "$SCRIPT" "$PROFILE_IN"
assert_output_contains "api"
unset ANTHROPIC_AUTH_TOKEN

test_begin "a setup token names oauth, not the stored login"
CLAUDE_CODE_OAUTH_TOKEN=sk-ant-oat-EXAMPLE run_hook "$SCRIPT" "$PROFILE_IN"
assert_output_contains "oauth"
assert_output_lacks "max 5x"
unset CLAUDE_CODE_OAUTH_TOKEN

test_begin "an Anthropic profile names itself, not the stored login"
ANTHROPIC_PROFILE=example-profile run_hook "$SCRIPT" "$PROFILE_IN"
assert_output_contains "example-profile"
assert_output_lacks "max 5x"
unset ANTHROPIC_PROFILE

test_begin "a gateway base URL overrides the credentials file"
ANTHROPIC_BASE_URL=https://gw.example.net/v1 run_hook "$SCRIPT" "$PROFILE_IN"
assert_output_contains "api"
assert_output_lacks "max 5x"

test_begin "reads a schemeless base URL with a port as a gateway"
ANTHROPIC_BASE_URL=GW.EXAMPLE.NET:8443 run_hook "$SCRIPT" "$PROFILE_IN"
assert_output_contains "api"

test_begin "a base URL pinned back to Anthropic's API is no signal"
ANTHROPIC_BASE_URL=https://api.anthropic.com/ run_hook "$SCRIPT" "$PROFILE_IN"
assert_output_contains "max 5x"
unset ANTHROPIC_BASE_URL

test_begin "reports a key-based backend as api when there are no credentials"
export CLAUDE_USAGE_CREDS="$FIXTURES/absent-creds.json"
ANTHROPIC_API_KEY=sk-ant-example run_hook "$SCRIPT" "$PROFILE_IN"
assert_output_contains "api"

test_begin "drops the profile column when nothing identifies the backend"
run_hook "$SCRIPT" "$PROFILE_IN"
assert_output_lacks "profile"

# ── Workspace width ──────────────────────────────────────────────────
# Claude Code sets COLUMNS to the terminal width and draws the line two columns
# in from each edge, so the path gets what the other columns leave of
# COLUMNS - 4. Each case gives it an exact room, measured from a roomy render,
# so an off-by-one in that sum fails a case. The ceiling keeps git from
# finding a repository above the fixtures.

export GIT_CEILING_DIRECTORIES="$FIXTURES"
REPO="$FIXTURES/demo-app"
DEEP="$REPO/build/runs/run-01/records/02-lesson/attempt-000"
mkdir -p "$DEEP" "$FIXTURES/plain/run-01/02-lesson/attempt-000" "$FIXTURES/plain/café-crème-brûlée"
git init -q -b main "$REPO"
ws_payload() { printf '{"workspace":{"current_dir":"%s"},"context_window":{},"cost":{}}' "$1"; }

# Characters in $1, in any locale: UTF-8 continuation bytes start no character.
chars() {
    local LC_ALL=C s=$1
    s=${s//[$'\200'-$'\277']/}
    echo "${#s}"
}

# The value row, without colors.
value_row() { printf '%s\n' "$_stdout" | sed -n 2p | sed 's/\x1b\[[0-9;]*m//g'; }

# The COLUMNS that leaves exactly $2 columns for the workspace of payload $1:
# what a roomy render spends beside the path, plus Claude Code's two edges.
columns_for_room() {
    COLUMNS=1000 run_hook "$SCRIPT" "$1"
    local row path w
    row=$(value_row)
    path=${row%%   *}
    w=$(chars "$path")
    (( w < 9 )) && w=9   # the column is never narrower than its header
    echo $(( $2 + 4 + $(chars "$row") - w ))
}

# Give payload $1 exactly $2 columns of room and expect the path to read $3,
# in a row no wider than the line Claude Code draws. A path that fills its
# room exactly puts that bound at the row's last column, so it also catches a
# separator left trailing after it.
assert_workspace() {
    local cols row shown
    cols=$(columns_for_room "$1" "$2")
    COLUMNS=$cols run_hook "$SCRIPT" "$1"
    row=$(value_row)
    shown=${row%%   *}
    if [ "$shown" = "$3" ] && [ "$(chars "$row")" -le $(( cols - 4 )) ]; then
        (( _pass++ ))
    else
        (( _fail++ ))
        echo "  FAIL: $_test_name"
        echo "    room $2 of COLUMNS=$cols: expected '$3' in a row of at most $(( cols - 4 ))"
        echo "    got '$shown' in a row of $(chars "$row"): $row"
    fi
}

DEEP_IN=$(ws_payload "$DEEP")
case $DEEP in "$HOME"/*) FULL="~${DEEP#"$HOME"}" ;; *) FULL=$DEEP ;; esac

test_begin "shows a path that fits whole"
assert_workspace "$DEEP_IN" "$(chars "$FULL")" "$FULL"

test_begin "names the repository in place of the directories above it"
assert_workspace "$DEEP_IN" $(( $(chars "$FULL") - 1 )) "demo-app/build/runs/run-01/records/02-lesson/attempt-000"

test_begin "drops directories from the middle, keeping the nearest"
assert_workspace "$DEEP_IN" 32 "demo-app/…/02-lesson/attempt-000"
assert_workspace "$DEEP_IN" 31 "demo-app/…/attempt-000"

test_begin "gives up the repository's name before the leaf"
assert_workspace "$DEEP_IN" 21 "…/attempt-000"

test_begin "shows the bare leaf, then cuts it at the end"
assert_workspace "$DEEP_IN" 12 "attempt-000"
assert_workspace "$DEEP_IN" 10 "attempt-0…"

test_begin "shrinks the repository root to its name"
assert_workspace "$(ws_payload "$REPO")" 9 "demo-app"

test_begin "never narrows the path below its header"
COLUMNS=1 run_hook "$SCRIPT" "$DEEP_IN"
assert_output_contains "attempt-…"

test_begin "anchors a path outside any repository at ~"
PLAIN_IN=$(ws_payload "$FIXTURES/plain/run-01/02-lesson/attempt-000")
HOME=$FIXTURES assert_workspace "$PLAIN_IN" 25 "~/…/02-lesson/attempt-000"
HOME=$FIXTURES assert_workspace "$PLAIN_IN" 24 "~/…/attempt-000"

test_begin "anchors a path outside home at /"
HOME=$FIXTURES/elsewhere assert_workspace "$PLAIN_IN" 24 "/…/02-lesson/attempt-000"

test_begin "shows the whole path when COLUMNS is absent"
run_hook "$SCRIPT" "$DEEP_IN"
assert_output_contains "$FULL"

# The cut must land between characters even where bash counts bytes, or the
# terminal receives a broken UTF-8 sequence.
test_begin "cuts a leaf between characters in any locale"
ACCENT_IN=$(ws_payload "$FIXTURES/plain/café-crème-brûlée")
HOME=$FIXTURES assert_workspace "$ACCENT_IN" 10 "café-crèm…"
export LC_ALL=C
HOME=$FIXTURES assert_workspace "$ACCENT_IN" 10 "café-crèm…"
unset LC_ALL

# ── Free text on its way to the terminal ─────────────────────────────
# A directory name is arbitrary bytes, and so are the strings the payload, the
# credentials and the usage API hand over. Each must print as itself, keep the
# two rows two, never reach the terminal as a control sequence, and leave the
# fields read after it where they belong.

# A payload for directory $1 under the fixture repository, with a model and a
# cost behind the path for a shifted read to garble.
odd_payload() {
    mkdir -p "$REPO/$1"
    jq -n --arg d "$REPO/$1" '{workspace: {current_dir: $d}, model: {display_name: "Opus 5.5"},
                               context_window: {}, cost: {total_cost_usd: 1.5}}'
}

assert_clean_rows() {
    if [ "$(printf '%s\n' "$_stdout" | wc -l)" -eq 2 ] && [ -z "$_stderr" ]; then
        (( _pass++ ))
    else
        (( _fail++ ))
        echo "  FAIL: $_test_name"
        echo "    expected two rows and no stderr, got: $_stdout"
        echo "    stderr: $_stderr"
    fi
}

test_begin "prints a backslash in a directory name as itself"
run_hook "$SCRIPT" "$(odd_payload 'back\nslash')"
assert_clean_rows
assert_output_contains 'back\\nslash'

test_begin "keeps every column after a \\c in a directory name"
run_hook "$SCRIPT" "$(odd_payload 'stop\chere')"
assert_output_contains 'stop\\chere'
assert_output_contains '\$1.50'

test_begin "shows a control character in a directory name as ?"
run_hook "$SCRIPT" "$(odd_payload $'esc\033[31mred')"
assert_clean_rows
assert_output_contains 'esc?\[31mred'
assert_output_lacks $'\033''\[31mred'

test_begin "keeps the fields after a newline in a directory name"
run_hook "$SCRIPT" "$(odd_payload $'new\nline')"
assert_clean_rows
assert_output_contains 'new?line'
assert_output_contains 'Opus 5.5'
assert_output_contains '\$1.50'

test_begin "reads a directory name ending in a space whole"
run_hook "$SCRIPT" "$(odd_payload 'trailing ')"
assert_output_contains 'trailing '
assert_output_contains 'branch'   # git -C found the directory

# [[:cntrl:]] stops at ASCII where bash counts bytes, so the C1 controls need
# their own match there. U+009B is a one-character CSI on some terminals.
test_begin "shows a C1 control as ? in any locale"
C1_IN=$(jq -n '{workspace: {current_dir: "/home/testuser"}, model: {display_name: "Opus\u009b5"},
                context_window: {}, cost: {}}')
run_hook "$SCRIPT" "$C1_IN"
assert_output_contains 'Opus?5'
export LC_ALL=C
run_hook "$SCRIPT" "$C1_IN"
unset LC_ALL
assert_output_contains 'Opus?5'

test_begin "drops a NUL inside a payload string without shifting later fields"
run_hook "$SCRIPT" "$(jq -n '{workspace: {current_dir: "/home/testuser"}, model: {display_name: "Op\u0000us 5"},
                              context_window: {}, cost: {total_cost_usd: 1.5}}')"
assert_clean_rows
assert_output_contains 'Opus 5'
assert_output_contains '\$1.50'

test_begin "filters text from outside the payload too"
creds '"te\u001b[31mam"' 'null'
run_hook "$SCRIPT" "$PROFILE_IN"
assert_output_contains 'te?\[31mam'
assert_output_lacks $'\033''\[31mam'
export CLAUDE_USAGE_CREDS="$FIXTURES/absent-creds.json"

# ── Agent panel rows (--subagent) ────────────────────────────────────
# subagentStatusLine sends every agent row in one payload (base hook fields,
# columns, tasks) and reads back one JSON line per row, {"id", "content"}.
# The fixtures follow the payload Claude Code 2.1.293 builds.

# Run the subagent mode. $_json keeps the reply Claude Code reads; $_stdout
# holds the same rows as "<id> <content>" with colors stripped, so the shared
# assertions read them as text.
run_subagent() {
    _json=$(printf '%s' "$1" | "$SCRIPT" --subagent 2>"$FIXTURES/stderr")
    _exit_code=$?
    _stderr=$(cat "$FIXTURES/stderr")
    _stdout=$(printf '%s' "$_json" | jq -r '"\(.id) \(.content)"' 2>/dev/null \
        | sed 's/\x1b\[[0-9;]*m//g')
}

# The column the given text starts at in the row for task $1.
col_of() {
    local line
    line=$(printf '%s\n' "$_stdout" | grep "^$1 ")
    line=${line%%"$2"*}
    echo "${#line}"
}

NOW_MS=$(( $(date +%s) * 1000 ))
T_SCOUT='{"id":"t1","name":"scout","agentType":"Explore","type":"local_agent","status":"running","label":"Map the loader","startTime":'$(( NOW_MS - 83000 ))',"model":"claude-haiku-5-5","effort":"low","contextWindowSize":1000000,"tokenCount":45231,"tokenSamples":[40000,45231]}'
T_PLAIN='{"id":"t2","agentType":"general-purpose","type":"local_agent","status":"running","description":"Write tests","startTime":'$(( NOW_MS - 3725000 ))',"model":"claude-opus-5-5[1m]","effort":"max","contextWindowSize":200000,"tokenCount":170000}'
T_DONE='{"id":"t3","agentType":"a-much-longer-finished-agent","type":"local_agent","status":"completed","description":"Done","startTime":'$(( NOW_MS - 9000 ))',"model":"claude-sonnet-4-5-20250929","effort":8000,"contextWindowSize":1000000,"tokenCount":1234567}'
SUB_IN='{"session_id":"s","cwd":"/home/testuser","columns":120,"tasks":['"$T_SCOUT,$T_PLAIN,$T_DONE"']}'

test_begin "answers every agent row with one JSON line keyed by its id"
run_subagent "$SUB_IN"
assert_exit_code 0
assert_true jq -e -n --argjson r "$(printf '%s' "$_json" | jq -s .)" \
    '$r | length == 3 and map(.id) == ["t1","t2","t3"] and all(.content | type == "string")'

test_begin "names an unnamed agent by its type, as the default row does"
assert_output_contains "^t2 general-purpose "

test_begin "shows the agent type beside a name that differs from it"
assert_output_contains "^t1 scout  *Explore "

test_begin "rebuilds the model display name from the model id"
assert_output_contains "Haiku 5.5"
assert_output_contains "Opus 5.5"
assert_output_contains "Sonnet 4.5"
assert_output_lacks "claude-"

test_begin "flags an agent window below 1M with its size"
assert_output_contains "Opus 5.5 \[200k\]"
assert_output_lacks "\[1m\]"

test_begin "shows the effort level, and a numeric effort as a thinking budget"
assert_output_contains "Haiku 5.5  *low "
assert_output_contains " max "
assert_output_contains "budget 8k"

test_begin "shows the agent's context fill and token count"
assert_output_contains " 5%  *45.2k "
assert_output_contains " 85%  *170k "
assert_output_contains " 1.2M "

test_begin "colors the agent's context fill by usage tier"
assert_true grep -q $'\e\[31m85%' <<< "$(printf '%s' "$_json" | jq -r .content)"

test_begin "shows elapsed time only while the agent runs"
assert_output_contains " 1m2[34]s "
assert_output_contains " 1h02m "
assert_true bash -c '! grep "^t3 " <<< "$1" | grep -q "[0-9]s "' _ "$_stdout"

test_begin "falls back to the description when there is no label"
assert_output_contains "Write tests$"

test_begin "aligns each cell across the live rows"
assert_true [ "$(col_of t1 'Haiku')" -eq "$(col_of t2 'Opus')" ]

test_begin "a finished agent does not widen the live columns"
with_done=$(col_of t1 'Haiku')
run_subagent '{"columns":120,"tasks":['"$T_SCOUT,$T_PLAIN"']}'
assert_true [ "$with_done" -eq "$(col_of t1 'Haiku')" ]

test_begin "passes an unrecognised model id through unchanged"
run_subagent '{"columns":120,"tasks":[{"id":"x","status":"running","model":"us.anthropic.custom-v1:0"}]}'
assert_output_contains "^x agent  *us.anthropic.custom-v1:0"

test_begin "strips control characters from free text"
run_subagent '{"columns":120,"tasks":[{"id":"x","agentType":"Explore","status":"running","label":"one\ntwo\tthree \u001b[31mred"}]}'
assert_output_contains "one two three  *\[31mred"
assert_true bash -c '! grep -q $'"'"'\e\\[31mred'"'"' <<< "$1"' _ "$(printf '%s' "$_json" | jq -r .content)"

test_begin "prints nothing when there are no agent rows"
run_subagent '{"columns":120,"tasks":[]}'
assert_exit_code 0
assert_true [ -z "$_json" ]

test_begin "fails loudly on a payload it cannot parse"
run_subagent 'not json'
assert_exit_code 1
assert_stderr_contains "cannot read the subagentStatusLine payload"

test_begin "rejects an unknown argument with usage"
run_script "$SCRIPT" --bogus < /dev/null
assert_exit_code 2
assert_stderr_contains "usage: statusline.sh \[--subagent\]"

test_begin "prints usage on --help"
run_script "$SCRIPT" --help < /dev/null
assert_exit_code 0
assert_output_contains "subagentStatusLine"

# Same probe as the main line: a non-ASCII name must pad to its characters,
# not its bytes, whatever locale Claude Code launched the command under.
test_begin "agent row widths do not depend on the caller's locale"
ACCENT_IN='{"columns":120,"tasks":[{"id":"a","name":"café","agentType":"Explore","status":"running","model":"claude-haiku-5-5"},{"id":"b","agentType":"general-purpose","status":"running","model":"claude-opus-5-5"}]}'
run_subagent "$ACCENT_IN"
utf8_rows=$_stdout
export LC_ALL=C
run_subagent "$ACCENT_IN"
unset LC_ALL
assert_true [ "$utf8_rows" = "$_stdout" ]
assert_true [ "$(col_of a 'Haiku')" -eq "$(col_of b 'Opus')" ]

test_summary "statusline"
