# Migration to Agent Toolbox

The repository is now [adereis/agent-toolbox](https://github.com/adereis/agent-toolbox).
Existing clones can update their remote without changing checkout paths:

```bash
git remote set-url origin git@github.com:adereis/agent-toolbox.git
```

Renaming the local checkout directory is optional. If you move it, update
installed symlinks and aliases to the new location. GitHub redirects the old
repository URL; keep the old repository name unused to retain that redirect.

The `claude-code-baseline` tag preserves the previous collection. Harness
components moved from the root into `harnesses/claude-code/`; update any
checkout-relative paths, aliases, or symlinks you maintain.

## Hand-made PATH symlinks

Earlier instructions told you to symlink a session utility into `~/bin`
yourself. The `commands` component now owns that job and installs into
`~/.local/bin` without the file extension. Install the replacements first,
then remove the hand-made links so one tool cannot answer to two names:

```bash
python3 tools/install.py --harness claude-code --scope user \
  --component commands --apply
python3 tools/install.py --harness codex --scope user \
  --component commands --apply
rm -f ~/bin/claude-code-session-resume.py ~/bin/codex-code-session-resume.py
rm -f ~/bin/codex-api-profile.sh ~/bin/codex-tmux.py
```

Both harnesses are installed because the links being removed span both. Run
the installer before the removal so no utility is unreachable in between; a
hand-made link can be the only copy of a command on a machine whose harness
was never synced.

Check the removal against your own `~/bin` before running it; the installer
never deletes files it did not create. If both directories are on your
`PATH`, confirm with `type -a <command>` that no stale entry remains. The
`whats-new` utilities never belonged on `PATH`; run them from their
installed `scripts` directory instead. `claude-memory-sync` has left
`PATH` as well; see [Memory sync leaves PATH](#memory-sync-leaves-path).

## Sync command renamed

The project's `/sync` command is now the `/agent-toolbox-sync` skill, at
`.claude/skills/agent-toolbox-sync/SKILL.md` instead of
`.claude/commands/sync.md`. A bare `sync` collides with any other tool's
command of that name, and Claude Code does not document which one wins.
Run `/agent-toolbox-sync` from the checkout; the old name now reports an
unknown command. Nothing was installed under the old name, so nothing
needs removing.

## Memory sync leaves PATH

The `commands` component used to link `claude-memory-sync` into
`~/.local/bin`. It no longer does. A deletion or merge the utility applies
reaches every machine, so an agent now runs it by path under
[the supervised procedure](../prompts/sync-memories.md) and accounts for
each memory it removes or merges.

The installer never deletes a link it no longer manages, and a dry run says
nothing about it because the catalog no longer names that path. Confirm the
link points into your checkout with `ls -l`, then remove it:

```bash
rm -f ~/.local/bin/claude-memory-sync
```

Keep the `scripts` component installed; the agent reaches the utility at
`~/.claude/scripts/claude-memory-sync.py`.

## Codex release digest discovery

Older installations linked `~/.agents/skills/whats-new/SKILL.md` as a file.
Codex skips that entry point, so the installer now links the entire skill
directory. The installer preserves the old directory as a conflict.

Inspect it first. If it is the old directory of file links, move it into a
private backup and reinstall:

```bash
mkdir -p ~/tmp
backup=$(mktemp -d "$HOME/tmp/codex-digest-backup.XXXXXXXX")
printf '%s\n' "$backup"
mv ~/.agents/skills/whats-new "$backup/whats-new"
python3 tools/install.py --harness codex --scope user \
  --component skills --component scripts --apply
```

Keep the printed backup path for any local customizations. Apply the same
procedure to `<project>/.agents/skills/whats-new` for a project installation.
Start a fresh Codex session and check `/skills` or invoke `$whats-new`.
The skill uses a fresh Luna subagent at high effort for release reading.
Its parent checks the report and owns the scoped baseline.

## Codex teaching skill and retired adoption skill

Older installations linked `~/.agents/skills/teach/SKILL.md` as a file, the
shape the release digest once had, so Codex never discovered `$teach`. The
installer now links the whole `teach` directory around a regular `SKILL.md`
and preserves the old directory as a conflict.

Installations from before baseline adoption became a prompt also hold
`~/.agents/skills/adopt-baseline/`, whose links point at files the
repository no longer has. Codex never discovered it either; the
[adoption prompt](../prompts/adopt-baseline.md) replaces it.

Inspect these directories, and an old `whats-new` directory if one remains.
If each holds only links into this checkout, move them into a private backup
and reinstall:

```bash
mkdir -p ~/tmp
backup=$(mktemp -d "$HOME/tmp/codex-skills-backup.XXXXXXXX")
printf '%s\n' "$backup"
for skill in teach adopt-baseline whats-new; do
  if [ -d ~/.agents/skills/$skill ] && [ ! -L ~/.agents/skills/$skill ]; then
    mv ~/.agents/skills/$skill "$backup/$skill"
  fi
done
python3 tools/install.py --harness codex --scope user \
  --component skills --component scripts --apply
```

Start a fresh Codex session and invoke `$teach`. Asking the model which
skills it has is no check, because Codex leaves explicit-only skills such as
`teach` out of that list.

## Retired Claude Code adoption skill

The Claude Code side of the same retirement leaves
`~/.claude/skills/adopt-baseline/` behind. Its `SKILL.md` and
`references/workflow.md` are links into this checkout that now point at
files the repository no longer has, so Claude Code stops loading the
skill but the directory stays. The
[adoption prompt](../prompts/adopt-baseline.md) replaces it.

The installer will not report this directory, because the catalog no
longer names its path. Confirm that it holds only links into your
checkout, then remove the links and the emptied directories:

```bash
dir="${CLAUDE_CONFIG_DIR:-$HOME/.claude}/skills/adopt-baseline"
ls -lR "$dir"
rm -f "$dir/SKILL.md" "$dir/references/workflow.md"
rmdir "$dir/references" "$dir"
```

`rmdir` refuses a directory that still holds anything, so a local
customization stops the removal rather than vanishing with it. Repeat the
check for `<project>/.claude/skills/adopt-baseline` where you installed at
project scope.

## Retired hooks

Remove these command registrations from your Claude Code settings before
removing the corresponding installed files:

- `tmp-write-guard.sh`
- `tmp-home-allow.sh`
- `test-edit-guard.sh`
- `continue-plan.sh`

Check both user and project scopes, including `settings.local.json`. Preserve
other commands in shared matcher groups. Back up settings and installed
files before editing; start a fresh Claude session after changing hooks.
Remove the same obsolete files and registrations from any provisioning or
dotfile source so a future setup run cannot restore them. Update deployed-file
tracking records when your provisioning system maintains them.

Directory denial and edit-context examples now live under
[`examples/claude-code/hooks/`](../examples/claude-code/hooks/README.md). They
are reference implementations and must not be automatically deployed.
The obsolete plan continuation hook has no replacement.

## Retired agents and skills

Remove installed `agents/commit-reviewer.md`, `agents/web-ui-verifier.md`,
`skills/commit-review/`, and `skills/web-ui-verify/` from the Claude
configuration scopes where you previously installed them. Keep a backup of
any local customizations; do not import these obsolete wrappers back into
the collection.

The old agents pinned a model and tool list, coupled browser checks to a
particular machine setup, and treated patterns such as tests preceding an
implementation or consecutive edits to one file as history defects. Those
rules do not reliably indicate a problem. The useful review and browser
verification guidance is retained as short, opt-in
[prompts](../prompts/README.md), without automatic delegation or installation
of browser dependencies.

## Retired session-resume skill

`session-resume` is still supported, but only as a standalone script. The
skill wrapper that `/sync`, now `/agent-toolbox-sync`, once deployed to
`skills/session-resume/` was removed in June 2026 because it carried its own
copy of the script and drifted from it. Remove the installed directory from
the Claude configuration scopes where you previously installed it, honoring
`CLAUDE_CONFIG_DIR` when set:

```bash
rm -rf ~/.claude/skills/session-resume
```

The installer will not report this and cannot clean it up. The catalog no
longer claims that path, so `link_status` never examines it: whether it holds
copied files or dangling symlinks, the dry run says nothing while the stale
skill stays registered. A clean `/agent-toolbox-sync` is not evidence the
directory is gone.

Recognize the obsolete copy by a private `session-resume.py` beside its
`SKILL.md`, and by the `--skill` flag that copy accepts; the supported script
renamed that flag to `--list`. The removed files are preserved in git history
at `83fbb1c` if you want to compare behavior before deleting.

Keep `claude-code-session-resume.py` and the `scripts` component that
installs it. On `PATH`, the supported entry point is the
`claude-code-session-resume` command that the `commands` component links
into `~/.local/bin`. A `~/bin/claude-code-session-resume.py` link is not
one to keep: it is the hand-made link that
[Hand-made PATH symlinks](#hand-made-path-symlinks) replaces, and leaving it
gives the tool a second name.

The script execs `claude --resume` in place, so it must be the terminal's
foreground process and cannot run from inside a session; that is why no
skill wraps it. Codex never received this skill, because its session browser
arrived after the wrapper was removed.

## Statusline illustration

The terminal screenshot has been removed. The statusline remains supported;
its README uses a generic ASCII example with fictitious values.
