# Shared tooling

`install.py` previews and applies scoped symlink installations. See
[installation](../docs/installation.md) for the command interface and
supported components. It never deploys reference examples or rewrites
native configuration files.

`_session_resume.py` provides the common presentation and interactive
selection used by the harness session utilities. Launch the entry point
documented under `harnesses/`; this module is not itself a
command. Keep it with the checkout when running or symlinking those utilities.

`_whats_new.py` supplies release windows, baseline history, atomic JSON writes,
and terminal detection for both release digest utilities. It also parses a
Markdown changelog whose releases are `## <version>` headings. The Claude
adapter reads a harness's own
changelog cache but never writes to it, keeping its copies under
`$XDG_CACHE_HOME/agent-toolbox/`. A cache is trusted only when it already
documents the running release, so a harness that updated moments ago does not
appear to have changed nothing. Claude release dates come from the npm packument and
are optional: only an explicit date window fails without them.

The Codex adapter in `harnesses/codex/_release_digest.py` owns GitHub archive
pagination, stable CLI selection, and the file-based configuration inventory.
Its baseline is scoped by Codex home, project, and profile. Its cache contains
public release notes only. See the [Codex release digest](../harnesses/codex/README.md#release-digest).

`_text.py` holds the terminal-safe rendering both of the above rely on.
Transcript and changelog text are untrusted input and must not reach a
terminal with their escape sequences intact.

`_usage_pacing.py` provides the shared threshold arithmetic, release
calculations, wording, and `alarm`/`wake` watcher loops used by
`harnesses/claude-code/scripts/claude-code-usage-pacing.py` and
`harnesses/agy/scripts/agy-usage-pacing.py`. Keep it with the checkout when
running or symlinking those utilities.

The browser lists history before asking to resume. It passes the selected
harness configuration directory to the native process, requires an explicit
replacement for a missing working directory, and emits plain text when
piped. `--json` supports read-only use by other tools.
