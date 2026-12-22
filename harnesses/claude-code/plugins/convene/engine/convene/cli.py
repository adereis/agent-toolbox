"""The `convene` command line."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from convene import (ask as ask_, doctor as doctor_, export as export_, follow as follow_,
                     harnesses, landing,
                     personas, plan as plan_, runs, seal as seal_)
from convene import round as round_, board as board_
from convene.storage import event, lock, read

HELP = """\
convene: asks, delegated tasks and multi-seat runs on native coding-agent CLIs.

  prepare PLAN [--range A..B] [--path P]      freeze a plan into a run
          [--name NAME]                       --path limits the range to paths
          [--context C] [--tools SET] [--no-web] seat defaults the plan leaves open
  ask HARNESS[/MODEL] QUESTION                ask one seat, as a subagent: codex/sol, agy
      [--persona ID] [--tools SET] [--no-repo]  prints the answer and its receipt
      [--clone]                               delegate a task: it commits, lands as a branch
  ask --to RUN FOLLOW-UP                      the next message, on the same session
  run RUN [--jobs N] [--timeout S]            run rounds until done, converged or held
  round RUN N                                 run one round
  continue RUN SEAT [--round N]               retake a quota-stopped turn
  promote RUN N [--absent]                    close a round by hand
  extend RUN ROUNDS                           raise the round budget
  prune RUN [--force] | --finished            remove a run's environment; records stay
  follow RUN SEAT [--round N] [--thinking]    tail a seat's turn as it runs
  seal RUN [--round N]                        letter a fanout's attempts for reading
  unseal RUN [--round N]                      print the key, once judgment.md is written
  land RUN [--seat ID] [--branch NAME]        point a branch at a clone seat's commits
  status [RUN]                                what each seat did, and what to do next
  board [RUN] [--round N] [--raw]             the published posts, attributed
  export RUN DIR                              copy board and receipts out
  usage [RUN]                                 tokens and cost per seat
  runs                                        this project's runs, their disk use and state
  personas [list|show ID]                     the persona catalog
  doctor [--no-probes]                        harnesses, credentials, tiers, flags

RUN is a run name under this project's state directory, or a path.
Where it is written [RUN] it may be left out and the latest run is used.
This list names each verb's common options; `convene VERB --help` gives
that verb's own help in full, and `convene status --help` reads a status
line by line.

A run's records (plan, board, receipts, transcripts) live under
$XDG_STATE_HOME/agent-toolbox/convene (default ~/.local/state). Its
environment, the seats' workspaces, repositories and private homes, lives
under $XDG_CACHE_HOME/agent-toolbox/convene (default ~/.cache), which
carries a CACHEDIR.TAG so backups can skip it. Neither is ever inside the
project. --project DIR names the project when it is not the current
directory's git checkout.
"""


STATUS_HELP = """\
What a run has done so far, read from its records; it changes nothing.

Every line is evidence, not a claim, and the last line is the command to
type next. A worked example:

  Review the jail change  [panel, 2026-09-21-panel-review]
    /home/you/.local/state/agent-toolbox/convene/<key>/<run>
    environment: /home/you/.cache/agent-toolbox/convene/<key>/<run>
    rounds: 2 of 4 published (1-2)      two rounds are on the board
    novelty: r001 100%, r002 41%        how much round 2 added to round 1
    warnings: 1 (marked ! below)        count of the ! lines further down
    HELD: round 3 waiting on skeptic (provider quota; resets 14:20Z)
  - skeptic (Quinn T. Shun): answered 1 of 2 rounds, r002 quota
      codex/gpt-5.6-terra (from terra) effort=high tools=read ...
      r001: answered, served gpt-5.6-terra, 47.2s, 25 tool calls, tier enforced
      r002: quota
  next: convene continue <run> skeptic once the window resets, ...

The first path holds the run's records and the environment line names
where its seats run. That line reads `gone` once `convene prune` removed
the environment or the cache was cleared; from then on no seat takes a
turn and no round is promoted, and the board and export still work.

A seat's counts run over the rounds its phase lets it speak in; a seat
that only listens in a round owes no turn there. A turn prints only the
fields its receipt holds, so a failed turn is short and says why.

A warning is a fact about how the turn ran that changes how its answer is
read, never a judgment of what the seat wrote: no isolation, an advisory
tier, a context compacted mid-turn, a tool the seat was not given, a path
past its scope, materials changed under the seat. Repeat them verbatim
when reporting; none of them discards a post. What the plan gave a seat
beyond the defaults (a closed web, images, extra arguments, passed environment, a
proxied session bus) is printed as a `gave:` line, not as a warning.

In a fanout every duration and tool count is withheld until `convene
unseal`, because those numbers are near-unique per seat and would be the
identity key by arithmetic.

--json prints the same state plus the session ids, the seat attempts and
the last eight trail rows. For a fanout it leaves out every trail row that
names a seat, because a seat beside its post's hash is the key; --reveal
keeps them and records the attempt rounds as not read blind.
"""


ASK_HELP = """\
Ask one seat a question and print its answer, the way a subagent answers.

  convene ask codex/sol --context blind "Is this retry loop bounded?"
  convene ask agy/carbon --context blind --file screenshot.png "What is wrong with this layout?"
  convene ask agy/neon --context blind --images --out diagram.png "Draw the jail layout."
  convene ask --to 2026-11-15-ask-is-this-retry-loop-bounded "And on timeout?"

--context is required on every new ask: blind (the question and its files
only), project (adds the repository's instruction files) or full (adds
your own harness setup). A follow-up keeps it.

The seat is HARNESS or HARNESS/MODEL; a model is named by its family
(sol, terra, opus, neon, carbon) and resolves to the newest version that
harness lists, frozen for every later turn. QUESTION `-` reads standard
input. --file stages input files under materials/ (for images or notes
outside the repository); name each as materials/NAME, because a question
or follow-up naming a host path the jailed seat cannot see is refused
before any model is called; --out asks the seat to write a file to outbox/
and copies it to PATH once promoted.

The seat can search and fetch from the web (--no-web closes it) and
generates no images unless --images opens it. Below --context full it
loads no MCP servers or operator settings, and under blind no instruction
files either. From a git
checkout it reads the repository read-only (--no-repo withholds it);
elsewhere it gets none. The answer comes first, then any saved output
path, one receipt line (served model, isolation tier, tool calls), every
warning, and the command that follows up.

In a jail, a blind seat does not see what git ignores (scratch notes,
build output, local secrets); --ignored shows it, and --no-ignored hides
it under another context. --hide PATH also empties a path of your choice.
Hidden files look empty to the seat and the gave: line counts them.

--clone delegates a task rather than a question, as a subagent working in
a worktree does. The seat gets its own clone of the repository, detached
at your last commit (never your uncommitted changes), with write tools and
your git identity, and is told to commit its work. Each answered round
lands those commits as the branch convene/RUN in your repository: created
when absent, moved on by a follow-up, and never merged, checked out or
pushed. A branch you moved or checked out is left alone, and the ask
exits 1 naming `convene land RUN --branch NAME`. Whatever the seat left
uncommitted is not on the branch; changes.patch holds all of it.

  convene ask codex/sol --clone --context project "Add tests for parse()."
  convene ask --to 2026-12-09-ask-add-tests-for-parse "Cover the empty input too."

--trusted runs the seat on the host as you, unsandboxed, the way your own
subagent runs: your harness home and logins, and any file you can open,
by its path. --dir DIR names a directory it works in (writable with
--tools write). The receipt says tier none and its gave: line says
trusted. A trusted agy seat always runs with context full, because
nothing points agy away from your ~/.gemini.

  convene ask agy/neon --trusted --context full "Critique the renders in ~/tmp/renders."

--to sends the next message to an earlier ask: the seat resumes its own
native session, so it remembers the conversation. Exit status is 0 when
the seat answered (and wrote --out, and landed its commits, when those
apply), 3 when a provider quota holds the turn (`next:` says how to
continue it), 1 when it failed.
"""


LAND_HELP = """Point a branch of your repository at a clone seat's commits.

A seat with its own clone (an ask with --clone, a room or fanout seat with
scope = "clone") commits there, and every published round records those
commits beside its receipt. An ask or a room lands them by itself after
each round. A fanout never does, because a branch named
after a seat would hand over the identity key, so land the attempt you
chose here once the round is unsealed:

  convene land 2026-12-09-fanout-retry --seat sol --branch retry-from-sol

The branch defaults to convene/RUN, or convene/RUN/SEAT when the run has
several clone seats, and to the seat's latest round with commits
(--round picks another). It is created when absent and moved only while
it still holds this run's last landing; a branch you moved or have
checked out in a worktree is refused, so choose another --branch.
Nothing is merged, checked out or pushed.
"""


def main(argv=None):
    parser = argparse.ArgumentParser(prog="convene", description=HELP,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--project", default=None, help="project root (default: git top level of cwd)")
    parser.add_argument("--json", action="store_true", help="machine-readable output where supported")
    # Accepted after the verb too, which is where a hand types it.
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--json", action="store_true", dest="json_after",
                        help="machine-readable output where supported")
    common.add_argument("--project", default=None, dest="project_after", metavar="PROJECT",
                        help="project root (default: git top level of cwd)")
    sub = parser.add_subparsers(dest="command", required=True, parser_class=lambda **kw:
                                argparse.ArgumentParser(parents=[common], **kw))

    p = sub.add_parser("prepare", help="freeze a plan into a run directory")
    p.add_argument("plan")
    p.add_argument("--range", dest="range_spec", default=None, help="A..B or HEAD, for a panel")
    p.add_argument("--path", action="append", default=[], metavar="PATHSPEC", dest="paths",
                   help="limit the range to commits and changes that touch this git pathspec, "
                        "from the project's root: src/, '*.md', ':!vendor' (repeatable)")
    p.add_argument("--name", default=None, help="run name (default: date-kind-title)")
    p.add_argument("--context", default=None, choices=tuple(harnesses.CONTEXTS),
                   help="context for every seat that does not name its own: blind, project "
                        "or full")
    p.add_argument("--grant", action="append", default=[], help=argparse.SUPPRESS)
    p.add_argument("--tools", default=None, choices=harnesses.TOOL_SETS,
                   help="tool set for every seat that does not name its own")
    p.add_argument("--no-web", action="store_true",
                   help="close web search and fetch for every seat that does not name its own")
    p.add_argument("--images", action="store_true",
                   help="open image generation for every seat that does not name its own")
    p.add_argument("--trusted", action="store_true",
                   help="run every seat that does not name its own on the host as you, "
                        "unsandboxed: your home, logins and files (not for a fanout)")

    p = sub.add_parser("ask", help="ask one seat a question, or follow up on an earlier ask",
                       description=ASK_HELP,
                       formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("words", nargs="*", metavar="SEAT QUESTION | FOLLOW-UP",
                   help="HARNESS[/MODEL] and the question; with --to, the follow-up alone")
    p.add_argument("--to", metavar="RUN", default=None,
                   help="follow up on this earlier ask; its seat resumes the same session")
    p.add_argument("--persona", default=None,
                   help="persona id (default: consultant); `convene personas` lists them")
    p.add_argument("--tools", default=None, choices=harnesses.TOOL_SETS,
                   help="the seat's tool set (default: read, or write with --out or --clone)")
    p.add_argument("--no-web", action="store_true",
                   help="close web search and fetch, which are on by default")
    p.add_argument("--images", action="store_true",
                   help="open image generation (agy, codex)")
    p.add_argument("--no-repo", action="store_true",
                   help="withhold the repository; the seat sees only the question")
    p.add_argument("--clone", action="store_true",
                   help="delegate a task: the seat commits in its own clone and its commits "
                        "land as the branch convene/RUN")
    p.add_argument("--file", action="append", default=[], metavar="PATH",
                   help="stage a file, or a directory's files, under materials/ for the "
                        "seat to read (repeatable)")
    p.add_argument("--trusted", action="store_true",
                   help="run the seat on the host as you, unsandboxed: your home, logins and "
                        "files, as your own subagent would; its receipt says tier none, trusted")
    p.add_argument("--dir", action="append", default=[], metavar="DIR", dest="dirs",
                   help="with --trusted: a directory the seat works in (writes there with "
                        "--tools write); repeatable")
    p.add_argument("--hide", action="append", default=[], metavar="PATH",
                   help="empty a file or directory of the repository in the seat's view of it "
                        "(repeatable)")
    p.add_argument("--ignored", action=argparse.BooleanOptionalAction, default=None,
                   help="show the seat the files git ignores, or not (default: hidden under "
                        "--context blind, shown otherwise)")
    p.add_argument("--out", metavar="PATH", default=None,
                   help="ask the seat to write outbox/NAME and copy it to PATH")
    p.add_argument("--context", default=None, choices=tuple(harnesses.CONTEXTS),
                   help="required for a new ask: what the seat knows besides the question "
                        "(blind, project, full); see the description above")
    p.add_argument("--grant", action="append", default=[], help=argparse.SUPPRESS)
    p.add_argument("--min-quota", type=int, default=None, metavar="PERCENT",
                   help="hold the turn, before any model is called, when a quota window has "
                        "this much or less left (codex, agy)")
    p.add_argument("--effort", default=None, help="the harness's own effort level (default: high)")
    p.add_argument("--name", default=None, help="run name (default: date-ask-question)")
    p.add_argument("--timeout", type=float, default=None, help="seconds for the turn")

    p = sub.add_parser("run", help="run every round that is not yet published")
    p.add_argument("run")
    p.add_argument("--rounds", type=int, default=None)
    p.add_argument("--jobs", type=int, default=None, help="seats in parallel (default: the plan's)")
    p.add_argument("--timeout", type=float, default=None, help="seconds per seat turn")

    p = sub.add_parser("round", help="run one round")
    p.add_argument("run")
    p.add_argument("number", type=int)
    p.add_argument("--jobs", type=int, default=None)
    p.add_argument("--timeout", type=float, default=None)

    p = sub.add_parser("continue", help="retake a seat's turn after a provider quota stop")
    p.add_argument("run")
    p.add_argument("seat")
    p.add_argument("--round", dest="round_number", type=int, default=None,
                   help="default: the held round")
    p.add_argument("--timeout", type=float, default=None)

    p = sub.add_parser("land", help="point a branch at a clone seat's commits",
                       description=LAND_HELP,
                       formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("run")
    p.add_argument("--seat", default=None, help="the clone seat (needed when there are several)")
    p.add_argument("--round", type=int, default=None, dest="round_number",
                   help="land this round's commits (default: the latest with any)")
    p.add_argument("--branch", default=None,
                   help="branch name (default: convene/RUN, or convene/RUN/SEAT)")

    p = sub.add_parser("promote", help="publish a round's board")
    p.add_argument("run")
    p.add_argument("number", type=int)
    p.add_argument("--absent", action="store_true",
                   help="record quota-stopped seats as absent instead of waiting")

    p = sub.add_parser("extend", help="raise the round budget")
    p.add_argument("run")
    p.add_argument("rounds", type=int)

    p = sub.add_parser("prune", help="remove a run's environment (workspaces, repositories, "
                                     "private homes); keep the records",
                       description="Remove a run's environment and keep its records. An "
                                   "unfinished run (a held round, rounds left to play, a judge "
                                   "yet to rule) is refused, because going on needs the seats' "
                                   "sessions. A seat still running is never pruned.")
    p.add_argument("run", nargs="?", help="the run to prune; leave out with --finished")
    p.add_argument("--finished", action="store_true",
                   help="prune every finished run of this project; unfinished ones are kept "
                        "and listed")
    p.add_argument("--force", action="store_true",
                   help="prune an unfinished run, or one on a machine that cannot tell whether "
                        "a seat is running")

    p = sub.add_parser("follow", help="print a seat's stream as it grows, until its turn ends")
    p.add_argument("run")
    p.add_argument("seat")
    p.add_argument("--round", dest="round_number", type=int, default=None,
                   help="follow a turn that has started (default: latest turn)")
    p.add_argument("--thinking", action="store_true", help="show reasoning too")
    p.add_argument("--width", type=int, default=88)
    p.add_argument("--reveal", action="store_true",
                   help="follow a fanout attempt, or its synthesizer, before the attempts "
                        "are unsealed; the rounds are then recorded as not read blind")

    p = sub.add_parser("seal", help="shuffle a fanout's attempts under letters; the key is never printed",
                       description="Letter a fanout's attempt round under sealed/rNNN/ for "
                                   "reading before the key. Only a fanout is read sealed; a "
                                   "panel, room or ask is refused. Prints a ! line for every "
                                   "letter whose own files name a model, harness, maker or "
                                   "persona, which may identify its author.")
    p.add_argument("run")
    p.add_argument("--round", dest="round_number", type=int, default=None)
    p.add_argument("--seed", type=int, default=None, help="reproducible shuffle, for tests")
    p.add_argument("--force", action="store_true", help="reseal a round that is already sealed")

    p = sub.add_parser("unseal", help="print the identity key after judgment.md is on file")
    p.add_argument("run")
    p.add_argument("--round", dest="round_number", type=int, default=None)

    p = sub.add_parser("status", help="what each seat did, with warnings and the next step",
                       description=STATUS_HELP,
                       formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("run", nargs="?", default=None, help="default: the latest run")
    p.add_argument("--reveal", action="store_true",
                   help="with --json, keep a fanout's trail rows that name seats, which are "
                        "always left out; its attempt rounds not yet unsealed are then "
                        "recorded as not read blind")

    p = sub.add_parser("usage", help="tokens and cost per seat",
                       description="Per-seat token counts and estimated cost, summed over every "
                                   "turn that reported usage. Cost is 'unknown' where the harness "
                                   "priced nothing. Refused until a fanout is unsealed.")
    p.add_argument("run", nargs="?", default=None, help="default: the latest run")

    p = sub.add_parser("board", help="print the published board")
    p.add_argument("run", nargs="?", default=None)
    p.add_argument("--round", dest="round_number", type=int, default=None)
    p.add_argument("--raw", action="store_true", help="as the seats see it, without models")

    p = sub.add_parser("export", help="copy the board and receipts into DIR")
    p.add_argument("run")
    p.add_argument("directory")

    sub.add_parser("runs", help="list this project's runs")

    p = sub.add_parser("personas", help="list the persona catalog, or show one persona's prompt",
                       description="With no action, list every persona this project can seat, as "
                                   "id@revision followed by its label and description. `show ID` "
                                   "prints that persona's prompt as a seat receives it.")
    p.add_argument("action", nargs="?", default="list", choices=("list", "show"))
    p.add_argument("persona", nargs="?", default=None)

    p = sub.add_parser("doctor", help="check harnesses, credentials, isolation tiers and flags")
    p.add_argument("--no-probes", action="store_true", help="skip the flag-liveness probes")
    p.add_argument("--live", metavar="HARNESS", choices=tuple(harnesses.registry()),
                   help="play one tiny turn jailed and one unjailed on HARNESS (claude, "
                        "codex, agy) and report each: for a seat that fails in convene but "
                        "works by hand. Spends two short turns of that harness's quota")

    # argparse cannot take positionals on both sides of an option, and an
    # ask is written either way round (`ask codex/sol --no-repo "Q"`); its
    # trailing words are collected here. Every other verb stays strict.
    args, extra = parser.parse_known_args(argv)
    if args.command == "ask" and not any(e.startswith("-") and e != "-" for e in extra):
        args.words += extra
    elif extra:
        parser.error("unrecognized arguments: " + " ".join(extra))
    args.json = args.json or getattr(args, "json_after", False)
    args.project = getattr(args, "project_after", None) or args.project
    try:
        return dispatch(args)
    except (ValueError, RuntimeError, OSError) as exc:
        print(f"convene {args.command}: {exc}", file=sys.stderr)
        return 1


def _size(n):
    """Bytes as a person reads them, in powers of 1000."""
    for unit in ("B", "kB", "MB", "GB"):
        if n < 1000:
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1000
    return f"{n:.1f} TB"


def _idle(row):
    """A finished run whose environment still takes space."""
    return not row.get("error") and row["bytes"] and not row["gone"] and not row["unfinished"]


def _runs_state(row):
    if row.get("error"):
        return f"unreadable: {row['error']}"
    if row["gone"] == "it was pruned":
        return "pruned"
    if row["gone"]:
        return f"environment gone: {row['gone']}"
    state = f"unfinished: {row['unfinished']}" if row["unfinished"] else "finished"
    return f"{_size(row['bytes']):>8}  {state}"


def _prune_finished(report, as_json):
    """One line per run touched; non-zero only when a run refused, not when one was kept."""
    failed = 1 if any(row.get("failed") for row in report) else 0
    if as_json:
        print(json.dumps(report, indent=2))
        return failed
    for row in report:
        if row.get("removed"):
            print(f"{row['name']}: freed {_size(row['bytes'])}")
        else:
            print(f"{row['name']}: kept, {row['kept']}")
    freed = sum(row["bytes"] for row in report if row.get("removed"))
    print(f"freed {_size(freed)} in all" if freed else "nothing to remove")
    return failed


def _unmade(published):
    """How many posted without their file. A count, never names: beside a
    blind round's letters a name would say whose letter has no file."""
    unmade = (published or {}).get("unmade") or []
    return f", {len(unmade)} without {published['deliverable']}" if unmade else ""


def _landed(published):
    """One line per landing a round made, indented under the round's line."""
    return [f"  {line}" for r in (published or {}).get("landed") or []
            for line in landing.describe(r)]


def _run(args, project):
    value = args.run
    if value is None:
        latest = runs.latest(project)
        if latest is None:
            raise ValueError("no runs for this project yet; `convene prepare PLAN` creates one")
        return latest
    return runs.resolve(value, project)


def _ask(args, project):
    if args.to:
        if len(args.words) != 1:
            raise ValueError("--to takes the follow-up alone: convene ask --to RUN \"FOLLOW-UP\"")
        for flag in ("persona", "tools", "effort", "name", "min_quota"):
            if getattr(args, flag) is not None:
                raise ValueError(f"--{flag.replace('_', '-')} is fixed when an ask starts; a follow-up keeps it")
        if (args.no_repo or args.clone or args.file or args.no_web or args.images
                or args.context or args.trusted or args.dirs or args.hide
                or args.ignored is not None):
            raise ValueError("an ask's hidden paths, context, web, images, repository, clone, "
                             "files, trust and directories are fixed when it starts; a "
                             "follow-up keeps them")
        message = ask_.read_question(args.words[0], sys.stdin)
        root, n = ask_.follow_up(runs.resolve(args.to, project), message,
                                 out=args.out, timeout=args.timeout)
    else:
        if len(args.words) != 2:
            raise ValueError("name the seat and the question: convene ask codex/sol "
                             "--context blind \"QUESTION\"")
        seat, question = args.words
        if args.clone and args.no_repo:
            raise ValueError("--clone gives the seat its own clone of the repository and "
                             "--no-repo withholds it; choose one")
        if args.context is None:
            raise ValueError("--context is required: choose what the seat knows besides the "
                             "question.\n" + "\n".join(f"  {name}: {text}" for name, text
                                                        in harnesses.CONTEXTS.items()))
        root = ask_.start(ask_.read_question(question, sys.stdin), seat, project=project,
                          persona=args.persona, tools=args.tools, context=args.context,
                          web=False if args.no_web else None,
                          images=True if args.images else None,
                          scope="none" if args.no_repo else "clone" if args.clone else None,
                          effort=args.effort, min_quota=args.min_quota,
                          trusted=True if args.trusted else None,
                          dirs=args.dirs, hide=args.hide, ignored=args.ignored, files=args.file,
                          out=args.out, name=args.name, timeout=args.timeout)
        n = 1
    data = ask_.result(root, n, out=args.out)
    print(json.dumps(data, indent=2) if args.json else ask_.render(data))
    return ask_.exit_code(data)


def dispatch(args):
    if getattr(args, "grant", None):
        raise ValueError("--grant " + plan_.GRANTS_GONE.removeprefix("`grants` ")
                         + "; --context, --no-web and --images are the flags")
    project = runs.project_root(args.project)
    if args.command == "ask":
        return _ask(args, project)
    if args.command == "prepare":
        overrides = {}
        if args.context:
            overrides["context"] = args.context
        if args.tools:
            overrides["tools"] = args.tools
        if args.no_web:
            overrides["web"] = False
        if args.images:
            overrides["images"] = True
        if args.trusted:
            overrides["trusted"] = True
        root, frozen = plan_.prepare(args.plan, project_root=project, name=args.name,
                                     range_spec=args.range_spec, overrides=overrides,
                                     range_paths=args.paths)
        if args.json:
            print(json.dumps({"run": str(root), "name": frozen["name"],
                              "seats": {s["id"]: s["isolation"] for s in frozen["seats"]}}))
        else:
            print(f"prepared {frozen['name']} at {root}")
            for seat in frozen["seats"]:
                doors = f" context={seat['context']}"
                doors += "" if harnesses.may_search(seat) else " web=off"
                doors += " images=on" if seat.get("images") else ""
                print(f"  {seat['id']}: {seat['harness']}/{harnesses.model_text(seat)} "
                      f"effort={seat['effort']} "
                      f"tools={seat['tools']} isolation={seat['isolation']}"
                      f"{' (trusted)' if seat.get('trusted') else ''} "
                      f"scope={seat['scope']}{doors}")
                for key in ("tools_relaxed", "context_widened"):
                    if seat.get(key):
                        print(f"    {key.split('_')[0]} {seat[key]['used']} for "
                              f"{seat[key]['requested']}: {seat[key]['why']}")
            first = 1
            for phase in frozen["phases"]:
                if phase.get("materials"):
                    print(f"  round {first}, {phase['name']}: releases "
                          + ", ".join(m["path"] for m in phase["materials"]))
                first += phase["rounds"]
            per = frozen.get("per_harness")
            print(f"  {frozen['jobs']} seat(s) at once, at most {per} per harness")
            delta = frozen.get("delta") or {}
            if delta.get("kind") == "range":
                commits = delta.get("commits") or []
                print(f"  range {delta.get('spec')}: {len(commits)} commit(s)"
                      + (f" touching {', '.join(delta['paths'])}; {delta['left_out']} left out"
                         if delta["paths"] else ""))
                for line in commits:
                    sha, _, subject = line.partition(" ")
                    print(f"    {sha[:9]} {subject}")
                # A..B is left-exclusive, so the commit a user names as A is
                # not reviewed. Saying which one it is turns a silent
                # off-by-one into something visible before the run starts.
                if delta.get("base"):
                    print(f"    base, not reviewed: {delta['base'][:9]}")
            if frozen["config_sources"]:
                print("  defaults from: " + ", ".join(frozen["config_sources"]))
            print(f"next: convene run {frozen['name']}")
        return 0
    if args.command == "run":
        root = runs.resolve(args.run, project)
        played, why = round_.run(root, rounds=args.rounds, jobs=args.jobs, timeout=args.timeout)
        for number, outcome in played:
            posted = outcome["_board"].get("posted", [])
            held = outcome["_board"].get("held", [])
            print(f"round {number}: " + ", ".join(f"{k}={v}" for k, v in outcome.items()
                                                  if k != "_board")
                  + (f"; held on {', '.join(held)}" if held else f"; posted {len(posted)}")
                  + _unmade(outcome["_board"]))
            for line in _landed(outcome["_board"]):
                print(line)
        print(f"{why}; next: convene status {root.name}")
        row = round_.footprint(root)
        if _idle(row):
            print(f"its environment holds {_size(row['bytes'])} at {row['environment']}; "
                  f"convene prune {root.name} frees it once you are done with the run")
        return 3 if why.startswith("held") else 0
    if args.command == "round":
        outcome = round_.run_round(runs.resolve(args.run, project), args.number, jobs=args.jobs,
                                   timeout=args.timeout)
        held = outcome["_board"].get("held", [])
        print(f"round {args.number}: " + ", ".join(f"{k}={v}" for k, v in outcome.items() if k != "_board")
              + (f"; held on {', '.join(held)}" if held else "; published")
              + _unmade(outcome["_board"]))
        for line in _landed(outcome["_board"]):
            print(line)
        return 3 if held else 0
    if args.command == "continue":
        root = runs.resolve(args.run, project)
        number = args.round_number
        if number is None:
            data = round_.status(root)
            if not data["held"]:
                raise ValueError("no round is held; pass --round N")
            number = data["held"][0]["round"]
        status = round_.continue_seat(root, number, args.seat, timeout=args.timeout)
        print(f"{args.seat} round {number}: {status}")
        if status == "answered":
            print(f"next: convene promote {root.name} {number} once every held seat has answered")
        return 0 if status == "answered" else 3
    if args.command == "promote":
        root = runs.resolve(args.run, project)
        outcome = (round_.promote_absent if args.absent else round_.promote_held)(root, args.number)
        print(f"round {args.number} published: posted {', '.join(outcome['posted']) or 'nobody'}"
              + (f"; absent {', '.join(outcome['absent'])}" if outcome["absent"] else "")
              + _unmade(outcome))
        for line in _landed(outcome):
            print(line)
        saved = ask_.deliver(root, args.number) if outcome["posted"] else None
        if saved:
            print(f"saved: {saved['path']}" if saved["saved"] else
                  f"! {saved['path']} NOT SAVED: {saved['error']}")
        return 1 if saved and not saved["saved"] else 0
    if args.command == "land":
        result = landing.land(runs.resolve(args.run, project), seat=args.seat,
                              round_number=args.round_number, branch=args.branch)
        if args.json:
            print(json.dumps(result, indent=2))
            return 0
        first, *warnings = landing.describe(result)
        print(f"{result['seat']} round {result['round']}: {first}")
        for line in result.get("commits") or []:
            print(f"  {line}")
        for line in warnings:
            print(line)
        return 0
    if args.command == "extend":
        allowed = board_.extend(runs.resolve(args.run, project), args.rounds)
        print(f"budget is now {allowed} rounds")
        return 0
    if args.command == "prune":
        if args.finished == bool(args.run):
            raise ValueError("name one RUN, or pass --finished for every finished run")
        if args.finished and args.force:
            raise ValueError("--force applies to one named run, after checking it by hand")
        if args.finished:
            return _prune_finished(round_.prune_finished(project), args.json)
        root, plan = runs.load(runs.resolve(args.run, project), verify=False)
        size = runs.disk_usage(runs.removable(root, plan))
        removed = round_.prune(root, force=args.force)
        print("removed:\n" + "\n".join(f"  {r}" for r in removed) + f"\nfreed {_size(size)}"
              if removed else "nothing to remove")
        return 0
    if args.command == "follow":
        root, plan = runs.load(runs.resolve(args.run, project), verify=False)
        seat = round_.seat_named(plan, args.seat)
        # The turn first: the gate and its record concern what this turn can
        # show, not the seat's whole schedule.
        record = (root / "records" / seat["id"] / f"r{args.round_number:03d}"
                  if args.round_number is not None else follow_.latest_record(root, seat["id"]))
        if not record.is_dir():
            raise ValueError(f"{seat['id']} has no turn record at {record}; "
                             "use `convene status` to check which turns have started")
        n = int(record.name[1:])
        # A fanout attempt's words beside its seat id are the key, and so are a
        # synthesizer's, which quote the attempts by seat; watching either
        # before the attempts are unsealed is refused unless asked for.
        early = []
        if seal_.blind(plan):
            if (seat["visibility"] == "blind" and seat["id"] in board_.acting(plan, n)
                    and not seal_.is_unsealed(root, n)):
                early = [n]
            elif seat["id"] == (plan.get("synthesis") or {}).get("by"):
                early = seal_.pending(root, plan)
        if early and not args.reveal:
            raise ValueError(f"following {seat['id']} in round {n} shows whose letter is whose "
                             f"before round {early[-1]} is unsealed. Watch `convene status "
                             f"{plan['name']}` instead, or pass --reveal to follow anyway and "
                             "record the round as not read blind")
        if early:
            event(root, event="revealed", by="follow", seat=seat["id"], rounds=early)
        try:
            follow_.follow(root, seat["id"], seat["harness"], record=record,
                           thinking=args.thinking, width=args.width)
        except KeyboardInterrupt:
            print()
        return 0
    if args.command == "seal":
        root = runs.resolve(args.run, project)
        # A round holds this lock while it plays, so a seal never reshuffles
        # letters a judge seat is reading.
        with lock(root / "run.lock"):
            result = seal_.seal(root, args.round_number, seed=args.seed, force=args.force)
        print(f"round {result['round']} sealed as {', '.join(result['letters'])} under "
              f"{result['directory']}")
        if result["judge"] and result["judge_round"] not in board_.published_rounds(root):
            print(f"the judge seat {result['judge']} rules on these letters: convene run "
                  f"{args.run} plays its round and files its post as {result['judgment']}")
        else:
            print(f"read each letter's post.md and files, write your judgment to "
                  f"{result['judgment']}, then: convene unseal {args.run}")
        if result["judgment_set_aside"]:
            print("the letters were reshuffled, so the judgment written against the old ones "
                  f"was moved to {result['judgment_set_aside']}; write a new one")
        for line in result["warnings"]:
            print(f"! {line}")
        return 0
    if args.command == "unseal":
        root = runs.resolve(args.run, project)
        with lock(root / "run.lock"):
            result = seal_.unseal(root, args.round_number)
        by = result["judged_by"]
        print(f"round {result['round']} unsealed; judged by "
              + (f"the judge seat {by['seat']} ({by['served']}, tier {by['tier']})"
                 if by["seat"] != "operator" else "the operator")
              + ":")
        for letter, who in result["key"].items():
            print(f"  {letter} = {who['seat']} ({who['served']})")
        for line in result["warnings"]:
            print(f"! {line}")
        return 0
    if args.command == "status":
        root = _run(args, project)
        if args.reveal:
            if not args.json:
                raise ValueError("--reveal keeps trail rows that only --json prints; pass both")
            _, plan = runs.load(root, verify=False)
            # Every attempt round not yet unsealed, played or not: the rows
            # this prints may belong to a round still being promoted.
            early = [r for r in seal_.blind_rounds(plan, range(1, board_.budget(root, plan) + 1))
                     if not seal_.is_unsealed(root, r)]
            if early:
                event(root, event="revealed", by="status --json", rounds=early)
        data = round_.status(root, reveal=args.reveal)
        print(json.dumps(data, indent=2) if args.json else round_.render_status(data))
        return 0
    if args.command == "usage":
        root, plan = runs.load(_run(args, project), verify=False)
        seal_.guard(root, plan, "usage")
        rows = round_.usage(root)
        if args.json:
            print(json.dumps(rows, indent=2))
        else:
            print(f"{'seat':<16}{'harness/model':<28}{'turns':>6}{'input':>10}{'output':>10}"
                  f"{'cache read':>12}{'cost':>10}")
            for row in rows:
                cost = f"{row['cost_usd']:.4f}" if row["cost_usd"] is not None else "unknown"
                print(f"{row['seat']:<16}{row['harness'] + '/' + row['model']:<28}"
                      f"{row['turns']:>6}{row['input']:>10}{row['output']:>10}"
                      f"{row['cache_read']:>12}{cost:>10}")
        return 0
    if args.command == "board":
        root, plan = runs.load(_run(args, project), verify=False)
        seal_.guard(root, plan, "the board")
        print(board_.text(root, plan, round_number=args.round_number, attribute=not args.raw), end="")
        return 0
    if args.command == "export":
        where = export_.export(runs.resolve(args.run, project), args.directory)
        _, plan = runs.load(runs.resolve(args.run, project), verify=False)
        synth = (plan.get("synthesis") or {}).get("by", "operator")
        print(f"exported to {where}; "
              + ("write synthesis.md there" if synth == "operator"
                 else f"the synthesis is {synth}'s post on the board"))
        print("\n".join(["", *export_.credit_lines(read(where / "summary.json")["credits"])]))
        return 0
    if args.command == "runs":
        rows = [round_.footprint(root) for root in runs.listing(project)]
        if args.json:
            print(json.dumps(rows, indent=2))
            return 0
        width = max((len(row["name"]) for row in rows), default=0)
        for row in rows:
            print(f"{row['name']:<{width}}  {_runs_state(row)}")
        idle = sum(row["bytes"] for row in rows if _idle(row))
        if idle:
            print(f"convene prune --finished frees {_size(idle)} from finished runs")
        return 0
    if args.command == "personas":
        catalog = personas.catalog(project)
        if args.action == "show":
            if not args.persona or args.persona not in catalog:
                raise ValueError(f"name a persona from: {', '.join(catalog)}")
            snapshot = catalog[args.persona]
            print(json.dumps(snapshot, indent=2) if args.json else snapshot["profile"]["prompt"])
            return 0
        for name, snapshot in catalog.items():
            profile = snapshot["profile"]
            print(f"{name}@{profile['revision']}  {profile['label']}: {profile['description']}")
        return 0
    if args.command == "doctor" and args.live:
        data = doctor_.live(args.live, project)
        if args.json:
            print(json.dumps(data, indent=2))
            return 0
        text, bad = doctor_.render_live(data)
        print(text)
        return 1 if bad else 0
    if args.command == "doctor":
        data = doctor_.report(probes=not args.no_probes, project_root=project)
        if args.json:
            print(json.dumps(data, indent=2))
            return 0
        text, bad = doctor_.render(data)
        print(text)
        return 1 if bad else 0
    raise ValueError(f"unknown command {args.command}")
