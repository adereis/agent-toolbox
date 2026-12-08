#!/bin/bash
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
source "$SCRIPT_DIR/test_helper.sh"
SCRIPT="$SCRIPT_DIR/../harnesses/agy/settings/statusline.sh"

# Keep the suite hermetic: clear API key vars and terminal width.
unset GEMINI_API_KEY GOOGLE_API_KEY COLUMNS

FIXTURES=$(mktemp -d)
trap 'rm -rf "$FIXTURES"' EXIT

test_begin "--help prints usage and exits 0"
run_script "$SCRIPT" --help
assert_exit_code 0
assert_output_contains "usage: statusline.sh"

test_begin "unexpected argument exits 2"
run_script "$SCRIPT" --unknown
assert_exit_code 2
assert_stderr_contains "unexpected arguments"

test_begin "outputs current directory from workspace.current_dir"
run_hook "$SCRIPT" '{"workspace":{"current_dir":"/home/testuser/project"}}'
assert_output_contains "/home/testuser/project"

test_begin "falls back to top-level cwd when workspace is absent"
run_hook "$SCRIPT" '{"cwd":"/home/testuser/fallback"}'
assert_output_contains "/home/testuser/fallback"

test_begin "abbreviates home directory to ~"
HOME=/home/testuser run_hook "$SCRIPT" '{"workspace":{"current_dir":"/home/testuser/myproj"}}'
assert_output_contains "~/myproj"

test_begin "abbreviates home itself to bare ~"
HOME=/home/testuser run_hook "$SCRIPT" '{"workspace":{"current_dir":"/home/testuser"}}'
assert_output_contains '\[34m~  '

test_begin "leaves sibling of home unabbreviated"
HOME=/home/testuser run_hook "$SCRIPT" '{"workspace":{"current_dir":"/home/testuser2/proj"}}'
assert_output_contains "/home/testuser2/proj"
assert_output_lacks "~"

test_begin "compares HOME as a literal string, not a glob"
HOME='/home/[t]estuser' run_hook "$SCRIPT" '{"workspace":{"current_dir":"/home/testuser/proj"}}'
assert_output_contains "/home/testuser/proj"
assert_output_lacks "~"

test_begin "ignores trailing slash on HOME"
HOME=/home/testuser/ run_hook "$SCRIPT" '{"workspace":{"current_dir":"/home/testuser/proj"}}'
assert_output_contains "~/proj"

test_begin "abbreviates nothing when HOME is /"
HOME=/ run_hook "$SCRIPT" '{"workspace":{"current_dir":"/srv/proj"}}'
assert_output_contains "/srv/proj"
assert_output_lacks "~"

test_begin "strips redundant effort suffix from model display_name"
run_hook "$SCRIPT" '{"cwd":"/tmp/demo","model":{"id":"Gemini 4 Neon (Medium)","display_name":"Gemini 4 Neon (Medium)","effort":"medium"}}'
assert_output_contains "Gemini 4 Neon"
assert_output_lacks "(Medium)"
assert_output_contains "effort"
assert_output_contains "medium"

test_begin "keeps non-matching parenthetical in model display_name"
run_hook "$SCRIPT" '{"cwd":"/tmp/demo","model":{"display_name":"Gemini 4 Preview (Beta)","effort":"high"}}'
assert_output_contains "Gemini 4 Preview (Beta)"
assert_output_contains "high"

test_begin "appends window size badge when context_window_size is below 1M"
run_hook "$SCRIPT" '{"cwd":"/tmp/demo","model":{"display_name":"Gemini 4 Mini"},"context_window":{"context_window_size":200000,"used_percentage":12.4}}'
assert_output_contains 'Gemini 4 Mini \[200k\]'
assert_output_contains "12%"

test_begin "omits window size badge on 1M context or unknown (0)"
run_hook "$SCRIPT" '{"cwd":"/tmp/demo","model":{"display_name":"Gemini 4 Neon"},"context_window":{"context_window_size":1048576,"used_percentage":10}}'
assert_output_lacks 'Gemini 4 Neon \['
run_hook "$SCRIPT" '{"cwd":"/tmp/demo","model":{"display_name":"Gemini 4 Neon"},"context_window":{"context_window_size":0}}'
assert_output_lacks 'Gemini 4 Neon \['

test_begin "effort brightness ramp: low dim, high normal, max bold"
run_hook "$SCRIPT" '{"cwd":"/tmp/demo","model":{"display_name":"M","effort":"low"}}'
assert_output_contains $'\033\[2;35mlow'
run_hook "$SCRIPT" '{"cwd":"/tmp/demo","model":{"display_name":"M","effort":"high"}}'
assert_output_contains $'\033\[35mhigh'
run_hook "$SCRIPT" '{"cwd":"/tmp/demo","model":{"display_name":"M","effort":"max"}}'
assert_output_contains $'\033\[1;35mmax'

test_begin "vim mode maps NORMAL, INSERT, VISUAL, and VISUAL LINE"
run_hook "$SCRIPT" '{"cwd":"/tmp/demo","vim":{"mode":"NORMAL"}}'
assert_output_contains '\[NOR\]'
run_hook "$SCRIPT" '{"cwd":"/tmp/demo","vim":{"mode":"INSERT"}}'
assert_output_contains '\[INS\]'
run_hook "$SCRIPT" '{"cwd":"/tmp/demo","vim":{"mode":"VISUAL"}}'
assert_output_contains '\[VIS\]'
run_hook "$SCRIPT" '{"cwd":"/tmp/demo","vim":{"mode":"VISUAL LINE"}}'
assert_output_contains '\[V-L\]'

test_begin "omits mode column when vim is absent"
run_hook "$SCRIPT" '{"cwd":"/tmp/demo"}'
assert_output_lacks "mode"

test_begin "context tier colors: green <50, yellow 50-79, red >=80"
run_hook "$SCRIPT" '{"cwd":"/tmp/demo","context_window":{"used_percentage":25.4}}'
assert_output_contains $'\033\[32m25%'
run_hook "$SCRIPT" '{"cwd":"/tmp/demo","context_window":{"used_percentage":65.2}}'
assert_output_contains $'\033\[33m65%'
run_hook "$SCRIPT" '{"cwd":"/tmp/demo","context_window":{"used_percentage":85.6}}'
assert_output_contains $'\033\[31m86%'

test_begin "formats cost.total_usd to cents"
run_hook "$SCRIPT" '{"cwd":"/tmp/demo","cost":{"total_usd":3.894}}'
assert_output_contains "cost"
assert_output_contains '\$3\.89'

test_begin "omits cost column when absent"
run_hook "$SCRIPT" '{"cwd":"/tmp/demo"}'
assert_output_lacks "cost"

test_begin "converts quota remaining_fraction to percent used, short window before week"
run_hook "$SCRIPT" '{"cwd":"/tmp/demo","quota":{"gemini-weekly":{"remaining_fraction":0.58,"reset_in_seconds":345600},"gemini-5h":{"remaining_fraction":0.96,"reset_in_seconds":3600}}}'
assert_output_contains '↻[0-9][0-9]:[0-9][0-9].*week'
assert_output_contains '4%.*42%'

test_begin "names multiple weekly buckets by prefix instead of colliding on week"
run_hook "$SCRIPT" '{"cwd":"/tmp/demo","quota":{"gemini-weekly":{"remaining_fraction":0.8,"reset_in_seconds":400000},"pro-weekly":{"remaining_fraction":0.1,"reset_in_seconds":400000}}}'
assert_output_contains "gemini"
assert_output_contains "pro"
assert_output_lacks "week"
assert_output_contains $'\033\[32m20%'
assert_output_contains $'\033\[31m90%'

test_begin "dims disabled quota bucket"
run_hook "$SCRIPT" '{"cwd":"/tmp/demo","quota":{"gemini-weekly":{"remaining_fraction":0.5,"reset_in_seconds":400000,"disabled":true}}}'
assert_output_contains $'\033\[2m50%'

test_begin "omits unstarted quota buckets with 0% used and non-positive reset_in_seconds"
run_hook "$SCRIPT" '{"cwd":"/tmp/demo","quota":{"gemini-weekly":{"remaining_fraction":0.71,"reset_in_seconds":396000},"gemini-5h":{"remaining_fraction":0.94,"reset_in_seconds":480},"3p-weekly":{"remaining_fraction":1,"reset_in_seconds":0},"3p-5h":{"remaining_fraction":1,"reset_in_seconds":0}}}'
assert_output_contains '↻[0-9][0-9]:[0-9][0-9].*week'
assert_output_contains '6%.*29%'
assert_output_lacks '0%'
assert_output_lacks '3p'

test_begin "keeps weekly bucket as week even with less than 24h left before reset"
run_hook "$SCRIPT" '{"cwd":"/tmp/demo","quota":{"gemini-weekly":{"remaining_fraction":0.2,"reset_in_seconds":43200},"gemini-5h":{"remaining_fraction":0.9,"reset_in_seconds":3600}}}'
assert_output_contains '↻[0-9][0-9]:[0-9][0-9].*week'
assert_output_contains '10%.*80%'

test_begin "prefixes multiple active short buckets with their group name"
run_hook "$SCRIPT" '{"cwd":"/tmp/demo","quota":{"gemini-5h":{"remaining_fraction":0.94,"reset_in_seconds":480},"3p-5h":{"remaining_fraction":0.88,"reset_in_seconds":7200}}}'
assert_output_contains 'gemini↻[0-9][0-9]:[0-9][0-9].*3p↻[0-9][0-9]:[0-9][0-9]'
assert_output_contains '6%.*12%'

test_begin "shows cycle_mode and sandbox only when active"
run_hook "$SCRIPT" '{"cwd":"/tmp/demo","cycle_mode":"plan","sandbox":{"enabled":true}}'
assert_output_contains "cycle"
assert_output_contains $'\033\[33mplan'
assert_output_contains "sandbox"
assert_output_contains "on"
run_hook "$SCRIPT" '{"cwd":"/tmp/demo","sandbox":{"enabled":false}}'
assert_output_lacks "cycle"
assert_output_lacks "sandbox"

test_begin "shows plan_tier lowercased, or dim api when GEMINI_API_KEY is set"
run_hook "$SCRIPT" '{"cwd":"/tmp/demo","plan_tier":"Pro"}'
assert_output_contains "profile"
assert_output_contains $'\033\[36mpro'
GEMINI_API_KEY="synthetic-key" run_hook "$SCRIPT" '{"cwd":"/tmp/demo"}'
assert_output_contains "profile"
assert_output_contains $'\033\[2mapi'

test_begin "git branch and dirty/staged/untracked indicators"
REPO_DIR="$FIXTURES/repo"
mkdir -p "$REPO_DIR"
git -C "$REPO_DIR" init -b main >/dev/null 2>&1
git -C "$REPO_DIR" config user.email "test@example.com"
git -C "$REPO_DIR" config user.name "Test"
echo "hello" > "$REPO_DIR/a.txt"
git -C "$REPO_DIR" add a.txt && git -C "$REPO_DIR" commit -m "init" >/dev/null 2>&1
run_hook "$SCRIPT" '{"cwd":"'"$REPO_DIR"'","vcs":{"type":"git"}}'
assert_output_contains "branch"
assert_output_contains 'main '
echo "mod" >> "$REPO_DIR/a.txt"
echo "new" > "$REPO_DIR/b.txt"
run_hook "$SCRIPT" '{"cwd":"'"$REPO_DIR"'","vcs":{"type":"git"}}'
assert_output_contains 'main\*\?'

test_begin "skips git inspection when vcs.type is not git"
run_hook "$SCRIPT" '{"cwd":"'"$REPO_DIR"'","vcs":{"type":"jj"}}'
assert_output_lacks "branch"

test_begin "shrinks deep repo path using terminal_width from JSON"
DEEP="$REPO_DIR/one/two/three/four/leaf"
mkdir -p "$DEEP"
run_hook "$SCRIPT" '{"workspace":{"current_dir":"'"$DEEP"'"},"model":{"display_name":"Gemini 4 Neon"},"terminal_width":52}'
assert_output_contains 'repo/…/leaf'

test_begin "sanitizes control characters in free text"
run_hook "$SCRIPT" '{"workspace":{"current_dir":"/tmp/bad\u001bdir"}}'
assert_output_contains '/tmp/bad?dir'

test_begin "reports process memory in MB"
run_hook "$SCRIPT" '{"cwd":"/tmp/demo"}'
assert_output_contains "memory"
assert_output_contains '[0-9]\.[0-9] MB'

test_summary "test_agy_statusline.sh"
