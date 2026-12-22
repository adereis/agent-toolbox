"""From a plan file to a frozen run directory.

`prepare` validates, fills defaults, resolves every reference (persona,
instrument, isolation tier, model) and stages every seat's materials. It
then writes `plan.json` and its digest. Nothing about the assignment changes
after that: every turn re-hashes the inputs and the standing assignment.
"""

from __future__ import annotations

import datetime
import os
import time
from collections import Counter
from pathlib import Path

from convene import (SCHEMA, config, harnesses, hostpaths, instruments, isolation, personas,
                     platform, runs, staging, workspace)
from convene.harnesses import TOOL_SETS
from convene.isolation.bwrap import mask_arguments
from convene.presets import panel
from convene.storage import (digest, event, hashes, identifier, read, safe_name, write,
                             write_text)

KINDS = ("panel", "room", "fanout", "ask")
# An ask is one seat answering one asker, the way a subagent answers its
# parent: no board to read, no colleagues, and each follow-up is one more
# round on the same native session (`convene ask --to`).
ASK_PERSONA = "consultant"
# `sealed` is the judge's alone: it sees the attempts under letters, never
# the board. `[judgment] by` assigns it; a plan cannot.
VISIBILITY = ("board", "blind", "sealed")
# What files a seat sees: none, the repository read-only, or its own clone.
SCOPES = ("none", "repo", "clone")
COMPACTION = ("forbid", "allow")
SEAT_FIELDS = ("harness", "model", "effort", "tools", "visibility", "scope",
               "compaction", "web", "images", "context", "trusted", "dirs", "hide", "ignored",
               "min_quota")
# Fields of earlier versions, refused by name with what replaced them.
RETIRED = {
    "workspace": "`workspace` is now `scope`: \"none\", \"repo\" (was \"repo-ro\") or "
                 "\"clone\" (was \"worktree\")",
    "isolation": "the isolation tier is not a setting: every seat runs under the strongest "
                 "tier this machine has unless it is trusted (trusted = true runs it on the "
                 "host as you), and its receipt names it; `convene doctor --live HARNESS` "
                 "compares a jailed turn with an unjailed one",
}
# Grants are gone: web and images are switches, and what the others opened
# comes with the seat's context. A plan still naming one is refused.
GRANTS_GONE = ("`grants` is gone: set context = \"project\" for the repository's "
               "instruction files, context = \"full\" for the operator's settings, memory, MCP "
               "servers and hooks; web is on unless web = false, and images = true opens image "
               "generation")
# Raw harness arguments and environment names passed through: the escape
# hatch for what has no name, recorded in the receipt.
ACCESS_FIELDS = ("claude_args", "codex_args", "agy_args", "env")
DEFAULTS = {"harness": "claude", "model": None, "effort": "high", "tools": "read",
            "isolation": "strongest", "visibility": "board", "scope": "none",
            "compaction": "forbid", "rounds": 1, "jobs": None, "per_harness": 2,
            "post_length": 400, **harnesses.ABILITIES, "context": None,
            "trusted": False, "dirs": [], "hide": [], "ignored": None, "min_quota": None,
            "claude_args": [], "codex_args": [], "agy_args": [], "env": []}
# What this version of the engine runs. Later phases lift these; until then
# a plan asking for more is refused by name rather than run partially.
LATER = "is not supported by this version of convene (a later phase adds it)"
PHASE_FIELDS = {"name", "rounds", "seats", "deliverable", "instruction", "length",
                "materials"}


def load(plan_path):
    plan_path = Path(plan_path).expanduser().resolve()
    if plan_path.suffix not in (".toml", ".json"):
        raise ValueError(f"a plan is a .toml or .json file: {plan_path}")
    supplied = read(plan_path)
    if not isinstance(supplied, dict):
        raise ValueError("a plan is a table of fields")
    return plan_path, supplied


def _brief(supplied, plan_dir):
    brief = supplied.get("brief")
    if isinstance(brief, str):
        brief = {"text": brief}
    if not isinstance(brief, dict) or not ({"path", "text"} & set(brief)):
        raise ValueError("brief must give a path or text")
    if "text" in brief:
        text = str(brief["text"])
    else:
        path = Path(brief["path"])
        path = path if path.is_absolute() else plan_dir / path
        if not path.is_file():
            raise ValueError(f"brief not found: {path}")
        text = path.read_text(encoding="utf-8")
    if not text.strip():
        raise ValueError("the brief is empty")
    return text


def _phases(supplied, rounds, seat_ids, kind):
    declared = supplied.get("phases") or []
    if not declared:
        return [{"name": {"panel": "findings", "fanout": "attempt", "room": "discussion",
                          "ask": "answer"}[kind],
                 "rounds": rounds}]
    total = 0
    for phase in declared:
        if not isinstance(phase, dict) or not isinstance(phase.get("rounds"), int) or phase["rounds"] < 1:
            raise ValueError("each phase needs a name and a positive round count")
        unknown = set(phase) - PHASE_FIELDS
        if unknown:
            raise ValueError(f"phase {phase.get('name')!r}: unknown fields {sorted(unknown)}")
        identifier(str(phase.get("name", "")))
        named = phase.get("seats")
        if named is not None and (not isinstance(named, list) or not named):
            raise ValueError(f"phase {phase.get('name')!r} must seat somebody")
        if set(named or seat_ids) - set(seat_ids):
            raise ValueError(f"phase {phase.get('name')!r} names unknown seats")
        if "deliverable" in phase:
            safe_name(phase["deliverable"])
            if phase["deliverable"] == "changes.patch":
                raise ValueError("changes.patch is captured from a clone seat; do not declare it")
            if phase["deliverable"] == "post.md":
                # A sealed letter holds the post as post.md beside the files;
                # a file of that name would overwrite it.
                raise ValueError("post.md is the post itself in a sealed letter; name the "
                                 "deliverable something else")
        if "instruction" in phase and not isinstance(phase["instruction"], str):
            raise ValueError(f"phase {phase.get('name')!r}: instruction must be text")
        if not isinstance(phase.get("materials", []), list):
            raise ValueError(f"phase {phase.get('name')!r}: materials must be a list of entries, "
                             "as the plan's own are")
        if "length" in phase and (not isinstance(phase["length"], int) or phase["length"] < 1):
            raise ValueError(f"phase {phase.get('name')!r}: length must be a positive word count")
        total += phase["rounds"]
    if total != rounds:
        raise ValueError("phase rounds must add up to the plan's rounds")
    return declared


def _check_deliverables(phases, seats):
    """Refuse a phase that asks a seat for a file it has no way to write.

    Only the write tool set can create a file: Claude's narrower sets lack
    Write and Codex runs them in a read-only sandbox. Such a seat would
    answer, post, and leave the file missing, which the digest and status
    could only report after the round was spent.
    """
    for phase in phases:
        made = phase.get("deliverable")
        if not made:
            continue
        for seat in seats:
            if phase.get("seats") and seat["id"] not in phase["seats"]:
                continue
            if seat["tools"] != "write":
                raise ValueError(
                    f"phase {phase['name']!r} asks seat {seat['id']!r} for {made}, but "
                    f"tools = \"{seat['tools']}\" cannot write files; give that seat "
                    "tools = \"write\", or drop the deliverable and let the post carry it")


def _early_view(seat, source, content, hidden, project_root):
    """How a seat could read a held-back file before its phase, or None.

    Only what its scope and its jail hand it: outside the jail every path is
    open, which each receipt says instead.
    """
    source, root = Path(source).resolve(), Path(project_root)
    elsewhere = "give the seat scope = \"none\""
    if seat["scope"] == "repo":
        if root in source.parents and not any(source == h or h in source.parents for h in hidden):
            return f"could open it in the repository before that; {elsewhere}, or hide the file from it"
        if root / ".git" not in hidden and workspace.in_history(root, source, content):
            return ("could print it from git history before that, hidden or not; "
                    f"{elsewhere}, or hide .git from it as well")
    if seat["scope"] == "clone" and workspace.in_history(root, source, content, inside=False):
        return f"could open it in the repository before that, since its clone carries it; {elsewhere}"
    if seat["isolation"] == "enforced" and not (seat["scope"] == "repo" and root in source.parents):
        if isolation.get("enforced").shows(
                source, harness=harnesses.get(seat["harness"]), project_root=root,
                repo_ro=seat["scope"] == "repo", context=seat["context"]):
            return ("could open it there before that, because every jail holds that directory; "
                    "stage it from another place, such as a folder of your own")
    return None


def _held_materials(phases, seats, common, plan_dir, project_root, environ=None):
    """Each phase's own materials, read and checked: one entry list per phase.

    They reach the phase's seats when its first round opens, so a file that
    a seat could already open somewhere else is refused: held back in name
    only, it would make the receipt claim a staged reading that was not one.
    """
    staged = [[e for m in phase.get("materials") or []
               for e in staging.entries(m, plan_dir, project_root)] for phase in phases]
    waiting = platform.cache_home(environ).resolve()
    for seat in seats:
        mine, first = common + seat["_private"], 1
        view = workspace.withheld(seat, project_root)
        hidden = view["named"] + view["ignored"]
        for phase, entries in zip(phases, staged):
            if entries and seat["id"] in (phase.get("seats") or [seat["id"]]):
                if seat["tools"] == "none":
                    raise ValueError(f"phase {phase['name']!r} gives seat {seat['id']!r} files, "
                                     "and tools = \"none\" cannot read them; give the seat "
                                     "tools = \"read\"")
                for entry in entries if first > 1 else ():
                    source = entry["source"].get("path")
                    early = source and _early_view(seat, source, entry["content"], hidden,
                                                   project_root)
                    if early:
                        raise ValueError(f"phase {phase['name']!r} holds {source} back until "
                                         f"round {first}, and seat {seat['id']!r} {early}")
                if seat["isolation"] == "enforced" and isolation.get("enforced").shows(
                        waiting, harness=harnesses.get(seat["harness"]), context=seat["context"],
                        project_root=project_root, repo_ro=seat["scope"] == "repo"):
                    raise ValueError(f"{waiting}, where the files of phase {phase['name']!r} would "
                                     "wait, lies in a directory every jail holds; set "
                                     "XDG_CACHE_HOME to a folder under your home")
                mine = mine + entries
            first += phase["rounds"]
        staging.check_unique(mine)
        harnesses.get(seat["harness"]).check_materials(seat, [m["path"] for m in mine])
    return staged


def _names(value, what):
    if isinstance(value, str):
        value = [v.strip() for v in value.split(",") if v.strip()]
    if not isinstance(value, list) or any(not isinstance(v, str) or not v for v in value):
        raise ValueError(f"{what} must be a list of names")
    return list(dict.fromkeys(value))


def _access(item, defaults, seat):
    """Extra arguments and environment names, seat over defaults."""
    if "grants" in item:
        raise ValueError(f"seat {seat['id']!r}: {GRANTS_GONE}")
    for field, why in RETIRED.items():
        if field in item:
            raise ValueError(f"seat {seat['id']!r}: {why}")
    key = f"{seat['harness']}_args"
    args = item.get("args", item.get(key, defaults.get(key, [])))
    if not isinstance(args, list) or any(not isinstance(a, str) for a in args):
        raise ValueError(f"seat {seat['id']!r}: {key} must be a list of strings")
    env = _names(item.get("env", defaults["env"]), f"seat {seat['id']!r}: env")
    return {"args": list(args), "env": env}


def _dirs(seat, project_root):
    """A trusted seat's extra working directories, as absolute host paths.

    A relative entry is taken from the project root. Each must exist,
    because a seat sent to a missing directory spends its turn on it.
    """
    value = seat["dirs"]
    if not isinstance(value, list) or any(not isinstance(d, str) or not d for d in value):
        raise ValueError(f"seat {seat['id']!r}: dirs must be a list of directory paths")
    out = []
    for raw in value:
        path = Path(raw).expanduser()
        path = (path if path.is_absolute() else Path(project_root) / path).resolve()
        if not path.is_dir():
            raise ValueError(f"seat {seat['id']!r}: dirs names {raw}, which is not a "
                             f"directory ({path})")
        if str(path) not in out:
            out.append(str(path))
    return out


def _hidden(seat, project_root):
    """What a seat's view of the repository leaves out, checked: (hide, ignored).

    `hide` comes back relative to the project. Each path must exist, because
    a misspelled one would hide nothing and say nothing. A seat that sees
    ignored files says so; left open, a blind seat does not, because what
    git ignores is where a caller's scratch notes and earlier verdicts lie.
    """
    who = f"seat {seat['id']!r}"
    if seat["ignored"] is not None and not isinstance(seat["ignored"], bool):
        raise ValueError(f"{who}: ignored must be true (the seat sees the files git ignores) or "
                         "false")
    value = seat["hide"]
    if not isinstance(value, list) or any(not isinstance(p, str) or not p for p in value):
        raise ValueError(f"{who}: hide must be a list of paths in the repository")
    shown = seat["context"] != "blind" if seat["ignored"] is None else seat["ignored"]
    if seat["scope"] == "none":
        return [], shown  # there is no repository to hide a part of
    if seat["isolation"] != "enforced" and seat["scope"] == "repo" and (
            value or seat["ignored"] is False):
        raise ValueError(f"{who}: only the jail (Linux, bubblewrap, not a trusted seat) can hide "
                         "part of the repository, and this seat runs under tier "
                         f"\"{seat['isolation']}\"; drop hide and ignored = false, or give it "
                         "scope = \"none\" and stage what it needs as materials")
    root, out = Path(project_root).resolve(), []
    for raw in value:
        path = Path(os.path.normpath(root / Path(raw).expanduser())).resolve()
        if root not in path.parents:
            raise ValueError(f"{who}: hide names {raw}, which is not inside the repository "
                             f"({path}); a jailed seat sees nothing outside it")
        if not path.exists():
            raise ValueError(f"{who}: hide names {raw}, and {path} does not exist; check the "
                             "spelling, or drop it")
        relative = str(path.relative_to(root))
        if seat["scope"] == "clone" and (relative == ".git" or workspace.tracked(root, relative)):
            raise ValueError(f"{who}: hide names {raw}, which git tracks, and a clone carries "
                             "every tracked file; use scope = \"repo\"")
        out.append(relative)
    return list(dict.fromkeys(out)), shown


def _seat(item, defaults, project_root, plan_dir, environ=None):
    if not isinstance(item, dict) or "id" not in item:
        raise ValueError("every seat needs an id")
    seat = {"id": identifier(item["id"])}
    for key in SEAT_FIELDS:
        seat[key] = item.get(key, defaults[key])
    seat.update(_access(item, defaults, seat))
    harness = harnesses.get(seat["harness"])
    if seat["model"] is None:
        # A single default across harnesses would hand `opus` to Gemini; each
        # harness names the model a seat gets when the plan names none.
        seat["model"] = harness.default_model
    harness.check_args(seat)
    if not harness.installed():
        raise ValueError(f"seat {seat['id']!r}: {seat['harness']} is not on PATH")
    if seat["tools"] == "research":
        raise ValueError(f"seat {seat['id']!r}: tools = \"research\" is gone: it meant read "
                         "plus web, and web is now on by default; write tools = \"read\"")
    if seat["tools"] not in TOOL_SETS:
        raise ValueError(f"seat {seat['id']!r}: tools must be one of {', '.join(TOOL_SETS)}")
    for ability in (*harnesses.ABILITIES, "trusted"):
        if not isinstance(seat[ability], bool):
            raise ValueError(f"seat {seat['id']!r}: {ability} must be true or false")
    floor = seat["min_quota"]
    if floor is not None and (isinstance(floor, bool) or not isinstance(floor, int)
                              or not 0 < floor < 100):
        raise ValueError(f"seat {seat['id']!r}: min_quota is the percent of a quota window that "
                         "must be left for a turn to start, from 1 to 99")
    seat["dirs"] = _dirs(seat, project_root)
    if seat["context"] not in harnesses.CONTEXTS:
        given = "has none" if seat["context"] is None else f"has {seat['context']!r}"
        raise ValueError(f"seat {seat['id']!r} {given}; every seat needs a context, set in "
                         "the plan or on the seat, chosen for this run:\n"
                         + "\n".join(f"  {name}: {text}"
                                     for name, text in harnesses.CONTEXTS.items()))
    if seat["context"] == "project" and seat["scope"] == "none":
        raise ValueError(f"seat {seat['id']!r}: context = \"project\" loads the repository's "
                         "instruction files, and scope = \"none\" gives the seat no "
                         "repository; give it scope = \"repo\" or \"clone\", or choose "
                         "context = \"blind\" or \"full\"")
    if seat["tools"] not in harness.tool_sets:
        if "tools" in item:
            # Asked for by name on this seat: refuse rather than quietly give
            # the seat something wider than the plan spelled out.
            raise ValueError(f"seat {seat['id']!r}: {seat['harness']} cannot confine a seat to "
                             f"tools = \"{seat['tools']}\"; it supports "
                             f"{', '.join(harness.tool_sets)} and its tool use is audited from "
                             "the transcript instead")
        # Inherited from the plan's default, which a mixed panel writes once
        # for every seat. Widen to what this harness can actually do so one
        # audited seat does not block the run, and record the widening: it is
        # more permission than the plan asked for, and a receipt that did not
        # say so would be claiming a confinement nobody enforced.
        seat["tools_relaxed"] = {"requested": seat["tools"], "used": harness.tool_sets[0],
                                 "why": f"{seat['harness']} enforces no narrower tool set; "
                                        "its tool use is audited from the transcript"}
        seat["tools"] = harness.tool_sets[0]
    if seat["visibility"] not in VISIBILITY:
        raise ValueError(f"seat {seat['id']!r}: visibility must be one of {', '.join(VISIBILITY)}")
    if seat["scope"] not in SCOPES:
        raise ValueError(f"seat {seat['id']!r}: scope must be one of {', '.join(SCOPES)}")
    if seat["scope"] == "clone" and seat["tools"] != "write":
        raise ValueError(f"seat {seat['id']!r}: a clone seat needs tools = \"write\"")
    if (seat["images"] and not harness.capabilities.image_generation
            and not harnesses.opened(seat, "mcp")):
        raise ValueError(f"seat {seat['id']!r}: {seat['harness']} has no built-in image "
                         "generator; use agy or codex with images = true, or context = "
                         "\"full\" for an image server among the operator's MCP servers")
    if seat["compaction"] not in COMPACTION:
        raise ValueError(f"seat {seat['id']!r}: compaction must be one of {', '.join(COMPACTION)}")
    asked = seat["model"]
    resolved = harness.resolve(asked, seat["effort"], environ)
    if resolved["model"] != asked:
        # A family resolves once, here, and the resolved id is what every
        # round runs; a release mid-run must not switch a seat's model.
        seat["model_requested"] = asked
    seat.update(model=resolved["model"], effort=resolved["effort"],
                context_window=resolved.get("context_window"),
                model_evidence=resolved.get("model_evidence"))
    if not harness.capabilities.window_pinned:
        # No flag prevents compaction here; it is detected afterwards and
        # reported, and the frozen plan says so rather than claiming a pin.
        seat["compaction"] = "detected"
    elif seat["compaction"] == "forbid" and not seat["context_window"]:
        raise ValueError(f"seat {seat['id']!r}: no context ceiling is known for "
                         f"{seat['model']} ({resolved.get('catalog')}); set compaction = "
                         "\"allow\" to run without pinning the window")
    try:
        # "strongest" unless the seat is trusted, which runs it on the host
        # as the operator; only `convene doctor --live` asks for another.
        seat["isolation"] = isolation.resolve("none" if seat["trusted"]
                                              else defaults["isolation"], harness)
    except ValueError as exc:
        raise ValueError(f"seat {seat['id']!r}: {exc}") from exc
    if (seat["trusted"] and seat["context"] != "full" and not harness.home_variable):
        # A trusted seat runs in the operator's own harness home, and this
        # harness cannot be pointed at another, so it reads the operator's
        # instructions and settings whatever the context says. Asked for by
        # name, the narrower context is refused; inherited from the plan,
        # it widens and the receipt says so, as an audited tool set does.
        if "context" in item:
            raise ValueError(f"seat {seat['id']!r}: a trusted {seat['harness']} seat runs in "
                             f"your own ~/{harness.home_name}, which nothing can point "
                             "elsewhere, so it loads your instructions and settings and "
                             f"context = \"{seat['context']}\" cannot hold; give it "
                             "context = \"full\", or leave it untrusted")
        seat["context_widened"] = {
            "requested": seat["context"], "used": "full",
            "why": f"a trusted {seat['harness']} seat runs in your own ~/{harness.home_name}, "
                   "which nothing can point elsewhere"}
        seat["context"] = "full"
    if seat["dirs"] and not seat["trusted"]:
        raise ValueError(f"seat {seat['id']!r}: dirs names directories on this machine for "
                         "the seat to work in, and only a trusted seat (trusted = true) runs "
                         "where they are; stage files it only reads as materials instead")
    seat["hide"], seat["ignored"] = _hidden(seat, project_root)
    if seat["context"] == "full" and seat["isolation"] == "private-home":
        from convene.isolation.private_home import FULL_NEEDS_OVERLAY
        raise ValueError(f"seat {seat['id']!r}: {FULL_NEEDS_OVERLAY}")
    if (seat["context"] != "full" and seat["isolation"] == "none"
            and not harness.home_variable):
        # Nothing relocates this harness's home outside the jail, so a seat
        # run without it reads the operator's whole setup, whatever its
        # context says. Refused rather than run claiming a context it lacks.
        raise ValueError(f"seat {seat['id']!r}: {seat['harness']} reads the operator's "
                         f"~/{harness.home_name} wherever it runs, and only the enforced tier "
                         f"(Linux, bubblewrap) gives it a private one, so context = "
                         f"\"{seat['context']}\" cannot hold on this machine. Install "
                         "bubblewrap (Fedora: dnf install bubblewrap; Debian: apt install "
                         "bubblewrap), or use context = \"full\"")
    seat["persona"] = personas.resolve(item.get("persona", defaults.get("persona")), project_root) \
        if item.get("persona", defaults.get("persona")) is not None else None
    if seat["persona"] is None:
        raise ValueError(f"seat {seat['id']!r}: name a persona")
    private = [e for m in item.get("materials", [])
               for e in staging.entries(m, plan_dir, project_root)]
    seat["_private"] = private
    return seat


def _credit_text(plan, seat):
    """How a clone seat credits itself when the project asks for a model trailer.

    Left to itself, a live Codex seat credited a model of another family
    and an Antigravity seat a display name; only the engine knows the id
    the receipt will verify. A family alias (Claude's `haiku`) resolves only
    when the CLI serves it, so that seat is told which id to use instead of
    given one. A blind seat must also keep its identity out of what the
    sealed reader sees; a commit message is not part of a letter.
    """
    harness = harnesses.get(seat["harness"])
    if harnesses.is_family(seat["model"]):
        credit = (f"`{harness.product} (<model-id>)`, with the exact versioned API id your "
                  f"session reports you are served as, never a family alias such as "
                  f"`{seat['model']}` or a display name")
    else:
        credit = (f"exactly `{harness.product} ({harness.credited_model(seat['model'])})`: "
                  "that is the model you are served as, so never a family name, a display "
                  "name or another version")
    text = ("If this project's conventions ask a commit to credit the model that wrote it, "
            f"as an `Assisted-by:` trailer does, credit yourself as {credit}.")
    if plan["kind"] == "fanout" and seat["visibility"] == "blind":
        text += (" Your attempt is read without knowing who made it, so never name your "
                 "model, your harness, its maker or your persona in your post or in any file "
                 "you hand in; "
                 "a credit the conventions require goes in your commit messages only, which "
                 "that reader does not see.")
    return text + "\n\n"


def _start_text(plan, seat, common, private):
    """The standing assignment: who they are, what they were given, what to
    produce. Deliberately silent about promotion and the controller; a seat
    told it is executing a procedure starts writing like one."""
    others = len(plan["seats"]) - 1
    synthesizer = (plan.get("synthesis") or {}).get("by")
    text = "{{persona}}\n\n"
    if seat["id"] == synthesizer:
        # Told it was one of the people working the brief, a live synthesizer
        # set out to fix repo/ itself and posted that attempt instead.
        text += (f"You are synthesizing what the {others} others convened on the brief below "
                 "made. Your turn comes after theirs: their posts, with any files and patches, "
                 "are on the board under board/ in your working directory. You do not carry out "
                 "the brief yourself; you read what they made and write the one account a reader "
                 "needs, citing each of them by the id the board shows in parentheses.\n\n")
        if any(s["scope"] == "clone" for s in plan["seats"]):
            # Without this, a live synthesizer searched for repo/, found none,
            # and reported the missing checkout as the attempts' failure.
            text += ("Their checkouts are not available to you, by design: the changes.patch "
                     "under each post is the record of what that seat changed, committed work "
                     "included.\n\n")
    elif plan["kind"] == "ask" and seat["scope"] == "clone":
        # A delegated task, not a question: told it was asked for an answer,
        # a seat with a checkout of its own may describe the change rather
        # than make it.
        text += ("Another coding agent, working with its user on the project below, is "
                 "delegating the task that follows to you. Carry it out in your checkout of "
                 "the repository. It will read your final message and your commits, and may "
                 "follow up in this same conversation.\n\n")
    elif plan["kind"] == "ask":
        # Told it was "one of 1 people in a room", a seat answers as if to a
        # meeting. An ask has one reader, who wants this seat's own view.
        text += ("Another coding agent, working with its user on the project below, is asking "
                 "for your independent answer to the question that follows. It will read your "
                 "answer and may ask follow-up questions in this same conversation.\n\n")
    elif plan["kind"] == "panel" and not others:
        text += "You are reviewing the change described below on your own.\n\n"
    elif plan["kind"] == "panel":
        text += (f"You are one of {others + 1} reviewers convened on the same change. Each "
                 "of you was given the same brief and works independently.\n\n")
    elif seat["visibility"] == "sealed":
        attempts = sum(1 for s in plan["seats"] if s["visibility"] == "blind")
        text += (f"You are judging {attempts} attempts at the brief below, each made "
                 "independently. When your turn comes they are under sealed/ in your working "
                 "directory, one folder per letter in no particular order: post.md is the "
                 "author's note, report.md its report, and changes.patch what it changed. "
                 "Nobody will tell you who made which, and your judgment must not rest on "
                 "guessing.\n\n")
    elif not others:
        text += "You work on the brief below on your own.\n\n"
    elif seat["visibility"] == "board":
        text += (f"You are one of {others + 1} people in a room working on the same brief. "
                 "Between your turns, the board with everyone's posts appears under board/ "
                 "in your working directory, one digest per round.\n\n")
    else:
        text += (f"You are one of {others + 1} people given the same brief. You work on your "
                 "own; you will not see what the others write.\n\n")
    heading = ("Brief" if plan["kind"] != "ask"
               else "Task" if seat["scope"] == "clone" else "Question")
    text += f"# {heading}\n\n" + plan["brief"]["text"].strip() + "\n\n"
    reads = staging.listing(common + private)
    if reads:
        text += "# Materials\n\nThe files under materials/ in your working directory:\n\n" + reads + "\n\n"
    if staging.images(m["path"] for m in common + private):
        text += harnesses.get(seat["harness"]).image_text() + "\n\n"
    if seat["scope"] == "repo":
        writable = seat["tools"] == "write" and any(
            Path(plan["project_root"]) == Path(d) or Path(d) in Path(plan["project_root"]).parents
            for d in seat.get("dirs") or [])
        text += (f"The repository is at {plan['project_root']}"
                 + ("" if writable else ", read-only") + ". Cite files by their path there."
                 # A file bound over cannot be made absent, so a seat finding
                 # an empty one would report it as a defect.
                 + (" Some files and directories may be withheld from you and look empty; that "
                    "is deliberate, not a defect."
                    if seat["isolation"] == "enforced" and (seat["hide"] or not seat["ignored"])
                    else "") + "\n\n")
    elif seat["scope"] == "clone":
        # Untracked files ship too, so a seat must hear that its build output
        # does: live seats left __pycache__/ behind, and reviewers and judges
        # then blamed them for committing bytecode they never added.
        # Commits are what lands as a branch, so a seat must hear to make
        # them: one that left its work uncommitted delivered an empty branch.
        text += ("A checkout of the repository is at repo/ in your working directory, "
                 "detached at the commit you start from, with a git identity already set; "
                 "do not change it. It is yours to edit, build, test and commit in. Commit "
                 "your work as this project's conventions say: your commits are what can be "
                 "landed in the project as a branch, and work you leave uncommitted is not "
                 "on it. Everything you change, committed or not, is also collected with "
                 "your post as a patch against where you started. Files git does not "
                 "ignore are collected too, build output and caches included, so delete "
                 "any you do not mean to submit.\n\n")
        text += _credit_text(plan, seat)
    if seat.get("trusted"):
        # A trusted seat runs as the user on their machine; a path the brief
        # names opens there, and the directories it was given are named so
        # it works in them rather than copying out of them.
        text += ("You run on this machine as the user who convened you, not in a sandbox: "
                 "a file or directory the brief names by its path is there to open.\n\n")
        if seat.get("dirs"):
            what = ("read, edit and create files in"
                    if seat["tools"] == "write" else "read")
            text += (f"These directories are yours to {what} for this work:\n\n"
                     + "".join(f"- {d}\n" for d in seat["dirs"]) + "\n")
    if plan.get("instrument") and seat["visibility"] != "sealed" and seat["id"] != synthesizer:
        # The judge and the synthesizer are told what to produce by their own
        # phase's instruction; the others' instrument would ask them to do
        # the brief, as a fanout's asks for an implementation report.
        text += "# What to produce\n\n" + plan["instrument"]["profile"]["prompt"].strip() + "\n\n"
    if plan["kind"] == "ask":
        text += ("Your final message each turn is your answer, read as you wrote it. Make it "
                 "as long as the question needs and no longer, as finished text: no preamble "
                 "about what you are going to do, and no summary of these instructions.\n")
    elif plan["kind"] == "fanout" and seat["visibility"] == "blind":
        # A fanout attempt is read under a letter; telling it the reader
        # sees its name would invite it to sign its work.
        text += ("Your final message each turn is your post. The operator reads it under a "
                 f"letter rather than your name, about {plan['post_length']} words, as "
                 "finished text: no preamble about what you are going to do, and no summary "
                 "of these instructions.\n")
    else:
        text += ("Your final message each turn is your post. It is what "
                 + ("the others and the operator read" if others else "the operator reads")
                 + f" under your name, about {plan['post_length']} words, as "
                 "finished text: no preamble about what you are going to do, and no summary "
                 "of these instructions.\n")
    if seat["visibility"] == "board" and others:
        roster = "".join(f"- {s['persona']['profile']['label']} ({s['id']})\n"
                         for s in plan["seats"] if s["id"] != seat["id"])
        text += "\nAlso convened:\n\n" + roster
    return personas.compose(text, seat["persona"])


def prepare(plan_path, *, project_root=None, name=None, range_spec=None, environ=None,
            overrides=None, range_paths=()):
    """Stage one workspace per seat and freeze the plan that governs them.

    ``overrides`` are command-line seat defaults (context, tools, web) that win over
    the plan's own; they are recorded in the frozen plan like any default.
    """
    plan_path, supplied = load(plan_path)
    return freeze(supplied, plan_dir=plan_path.parent, plan_source=str(plan_path),
                  project_root=project_root, name=name, range_spec=range_spec,
                  environ=environ, overrides=overrides, range_paths=range_paths)


def _check_repo_ro(seats, project_root):
    """Refuse to bind a directory that holds the operator's home.

    A panel's project is a git checkout, but an ask may come from any
    directory, and the project root of a directory outside git is that
    directory itself. Bound read-only from `$HOME` or above it, the
    operator's keys, tokens and every other project would be readable
    inside the seat, which is what the jail's tmpfs home exists to prevent.
    """
    home = Path.home().resolve()
    root = Path(project_root).resolve()
    if root == home or root in home.parents:
        for seat in seats:
            if seat["scope"] == "repo":
                raise ValueError(f"seat {seat['id']!r}: scope = \"repo\" would bind {root}, "
                                 "which holds your home directory, into the seat; run from the "
                                 "project's own directory, or give the seat scope = \"none\"")


def freeze(supplied, *, plan_dir, plan_source, project_root=None, name=None, range_spec=None,
           environ=None, overrides=None, tier="strongest", range_paths=()):
    """`prepare` for a plan already read into a table; `convene ask` builds one.

    ``tier`` is not a plan setting: every run takes the strongest tier.
    Only `convene doctor --live` names another, to compare a jailed turn
    with an unjailed one.
    """
    plan_dir = Path(plan_dir)
    project_root = runs.project_root(project_root)
    schema = supplied.get("schema", SCHEMA)
    if schema != SCHEMA:
        raise ValueError(f"unsupported plan schema {schema!r}")
    kind = supplied.get("kind", "panel")
    if kind not in KINDS:
        raise ValueError(f"kind must be one of {', '.join(KINDS)}")
    title = supplied.get("title")
    if not isinstance(title, str) or not title.strip():
        raise ValueError("a plan needs a title")
    rounds = supplied.get("rounds", DEFAULTS["rounds"])
    if not isinstance(rounds, int) or rounds < 1:
        raise ValueError("rounds must be a positive integer")
    synthesis = supplied.get("synthesis", {"by": "operator"})
    if not isinstance(synthesis, dict) or not isinstance(synthesis.get("by"), str):
        raise ValueError("synthesis.by must be \"operator\" or a seat id")
    synthesizer = None if synthesis["by"] == "operator" else identifier(synthesis["by"])
    judgment = supplied.get("judgment", {"by": "operator"})
    if not isinstance(judgment, dict) or not isinstance(judgment.get("by"), str):
        raise ValueError("judgment.by must be \"operator\" or a seat id")
    judge = None if judgment["by"] == "operator" else identifier(judgment["by"])
    if judge and kind != "fanout":
        raise ValueError("judgment.by applies to kind = \"fanout\" only: a judge reads a "
                         "fanout's attempts sealed")
    if judge and judge == synthesizer:
        raise ValueError(f"{judge!r} cannot both judge and synthesize: the synthesizer reads "
                         "the board, which names every seat")

    defaults = dict(DEFAULTS)
    configured, config_sources = config.load(project_root, environ)
    defaults.update({k: v for k, v in configured.items() if k in SEAT_FIELDS + ACCESS_FIELDS
                     or k in ("persona", "jobs", "per_harness")})
    defaults.update({k: supplied[k] for k in SEAT_FIELDS + ACCESS_FIELDS if k in supplied})
    defaults["persona"] = supplied.get("persona", defaults.get("persona"))
    if "grants" in supplied:
        raise ValueError(GRANTS_GONE)
    for field, why in RETIRED.items():
        if field in supplied:
            raise ValueError(why)
    defaults["isolation"] = tier
    defaults["env"] = _names(defaults["env"], "env")
    if overrides:
        defaults.update(overrides)
    jobs = supplied.get("jobs", defaults.get("jobs"))
    if jobs is not None and (not isinstance(jobs, int) or jobs < 1):
        raise ValueError("jobs must be a positive integer")
    per_harness = supplied.get("per_harness", defaults.get("per_harness",
                                                          DEFAULTS["per_harness"]))
    if not isinstance(per_harness, int) or per_harness < 1:
        raise ValueError("per_harness must be a positive integer")
    post_length = supplied.get("post_length", defaults.get("post_length", DEFAULTS["post_length"]))
    if not isinstance(post_length, int) or post_length < 1:
        raise ValueError("post_length must be a positive word count")
    if kind == "panel" and "scope" not in supplied:
        defaults["scope"] = "repo"
    if kind == "ask":
        # One seat, one round per question; a follow-up raises the budget by
        # one, so nothing here may schedule a second seat or a phase.
        for key in ("phases", "synthesis", "judgment"):
            if key in supplied:
                raise ValueError(f"an ask takes no {key}: it is one seat answering one question")
        if rounds != 1:
            raise ValueError("an ask starts with one round; `convene ask --to` adds each follow-up")
        if len(supplied.get("seats") or []) != 1:
            raise ValueError("an ask has exactly one seat")
        if "scope" not in supplied:
            # The project the question is about, when there is one to show.
            defaults["scope"] = "repo" if runs.is_checkout(project_root) else "none"
    if kind == "fanout":
        # Blind by construction: the seats never see each other, each gets
        # its own checkout, and the operator reads the results sealed.
        for key, value in (("visibility", "blind"), ("scope", "clone"), ("tools", "write")):
            if supplied.get(key, value) != value:
                raise ValueError(f"a fanout fixes {key} = \"{value}\"; use kind = \"room\" for "
                                 "anything else")
            defaults[key] = value

    brief = asked = _brief(supplied, plan_dir)
    common = [e for m in supplied.get("materials", [])
              for e in staging.entries(m, plan_dir, project_root)]
    delta = None
    spec = range_spec or (supplied.get("panel") or {}).get("range")
    paths = range_paths or (supplied.get("panel") or {}).get("paths") or []
    if kind == "panel":
        delta = panel.resolve_range(project_root, spec, paths)
        common = [e for m in panel.materials(project_root, delta)
                  for e in staging.entries(m, plan_dir, project_root)] + common
        brief = panel.brief_prelude(delta, project_root) + "\n" + brief
    elif spec or paths:
        raise ValueError("--range and --path apply to kind = \"panel\" only")

    instrument_ref = supplied.get("instrument", {"panel": "review", "fanout": "implement",
                                                  "room": None, "ask": None}[kind])
    instrument = instruments.resolve(instrument_ref, project_root) if instrument_ref else None

    if not supplied.get("seats"):
        raise ValueError("declare at least one seat")
    seats = []
    for item in supplied["seats"]:
        if synthesizer and item.get("id") == synthesizer:
            # The synthesizer reads the board and never works blind; a
            # fanout's other seats keep the kind's own settings.
            item = {**item, "visibility": "board", "scope": item.get("scope", "none"),
                    "tools": item.get("tools", "read")}
            seats.append(_seat(item, {**defaults, "visibility": "board", "scope": "none",
                                      "tools": "read"}, project_root, plan_dir, environ))
        elif judge and item.get("id") == judge:
            # The judge sees the lettered attempts and never the board, which
            # names every seat. The repository may come along read-only for
            # context: the attempts are private clones in the run directory,
            # so nothing in the operator's repository records them.
            if item.get("scope", "none") not in ("none", "repo"):
                raise ValueError(f"the judge {judge!r} takes scope = \"none\" or "
                                 "\"repo\": it rules on the attempts, it does not make one")
            item = {**item, "visibility": "sealed", "scope": item.get("scope", "none"),
                    "tools": item.get("tools", "read")}
            seats.append(_seat(item, {**defaults, "visibility": "sealed", "scope": "none",
                                      "tools": "read"}, project_root, plan_dir, environ))
            if seats[-1]["context"] == "full":
                raise ValueError(f"the judge {judge!r} rules on the attempts blind, and "
                                 "context = \"full\" would bring the operator's memory of the "
                                 "run with it; give the judge context = \"blind\" or "
                                 "\"project\"")
        else:
            if item.get("visibility", defaults["visibility"]) == "sealed":
                raise ValueError(f"seat {item.get('id')!r}: visibility = \"sealed\" is the "
                                 "judge's; name the seat in [judgment] by instead")
            seats.append(_seat(item, defaults, project_root, plan_dir, environ))
    if jobs is None:
        # Seats sharing one account hit the same quota wall together, so the
        # cap that matters is per harness, not overall. Two seats on Claude
        # and one on Codex run three at once: the Codex seat waits on nobody.
        counts = Counter(s["harness"] for s in seats)
        jobs = sum(min(n, per_harness) for n in counts.values()) or 1
    if len({s["id"] for s in seats}) != len(seats):
        raise ValueError("duplicate seat id")
    _check_repo_ro(seats, project_root)
    for seat in seats:
        staging.check_unique(common + seat["_private"])
        harnesses.get(seat["harness"]).check_materials(
            seat, [m["path"] for m in common + seat["_private"]])
    for seat in seats:
        # Refused here rather than at launch, where the round would publish
        # without the seat.
        hidden = workspace.withheld(seat, project_root)
        mask_arguments(hidden["named"] + hidden["ignored"], "empty")
    hostpaths.refuse(asked, seats, project_root, lambda seat: common + seat["_private"], "brief")
    if synthesizer and synthesizer not in {s["id"] for s in seats}:
        raise ValueError(f"synthesis.by names no seat: {synthesizer!r}")
    if judge and judge not in {s["id"] for s in seats}:
        raise ValueError(f"judgment.by names no seat: {judge!r}")
    if kind == "fanout":
        for seat in seats:
            if seat["trusted"]:
                # On the host every attempt's clone, and the key once sealed,
                # sits in the operator's cache, readable by any seat there;
                # only the jail keeps the attempts apart and the judge blind.
                raise ValueError(f"seat {seat['id']!r}: a fanout's attempts must not see each "
                                 "other and its judge must not see who made which, and a "
                                 "trusted seat runs on the host where all of it is readable; "
                                 "leave the fanout's seats untrusted, or use kind = \"room\"")
        # The plan-level check above cannot see a seat's own override, and one
        # attempt seat on the board would leave its round unsealed, or lettered
        # beside seats never told they were read blind. The judge and the
        # synthesizer have roles of their own and keep their settings.
        for seat in seats:
            if seat["id"] in (judge, synthesizer):
                continue
            for key, value in (("visibility", "blind"), ("scope", "clone"), ("tools", "write")):
                if seat[key] != value:
                    raise ValueError(f"seat {seat['id']!r}: a fanout's attempts keep {key} = "
                                     f"\"{value}\", and this seat sets \"{seat[key]}\"; use "
                                     "kind = \"room\" for anything else")
    for seat in seats:
        if seat["tools"] == "none" and (common or seat["_private"]):
            raise ValueError(f"seat {seat['id']!r}: tools = \"none\" cannot read materials; "
                             "give the seat Read (tools = \"read\") or inline the brief")
    ids = [s["id"] for s in seats]
    declared_by_plan = bool(supplied.get("phases"))
    # Seats that act alone in a round the engine appends: the judge after
    # the attempts, then the synthesizer after everything. Each one's post
    # is its work rather than a note beside a file, because a seat on the
    # read tool set has no way to write one, and nobody is left in the room
    # for a note to address.
    solo = [(who, role) for who, role in ((judge, "judge"), (synthesizer, "synthesizer")) if who]
    if solo:
        declared = supplied.get("phases") or []
        for who, role in solo:
            if any(who in (p.get("seats") or ids) for p in declared):
                raise ValueError(f"the {role} {who!r} may not act in a declared phase")
        working = [s for s in ids if s not in {who for who, _ in solo}]
        if not working:
            raise ValueError(f"a {solo[0][1]} needs at least one other seat")
        if not declared:
            declared = [{"name": "attempt" if kind == "fanout" else "discussion",
                         "rounds": rounds, "seats": working}]
        for who, role in solo:
            phase, instrument_id = {"judge": ("judgment", "judge"),
                                    "synthesizer": ("synthesis", "synthesize")}[role]
            prompt = instruments.resolve(instrument_id, project_root)["profile"]["prompt"]
            declared = declared + [{"name": phase, "rounds": 1, "seats": [who],
                                    "instruction": prompt.strip()}]
            rounds += 1
        supplied = {**supplied, "phases": declared}
    phases = [dict(p) for p in _phases(supplied, rounds, ids, kind)]
    held = _held_materials(phases, seats, common, plan_dir, project_root, environ)
    if kind == "ask" and supplied.get("deliverable"):
        safe_name(supplied["deliverable"])
        if supplied["deliverable"] == "changes.patch":
            raise ValueError("changes.patch is captured from a clone seat; do not declare it")
        phases[0]["deliverable"] = supplied["deliverable"]
    if kind == "fanout" and not declared_by_plan:
        # The attempt phase the engine generated asks for a report; phases a
        # plan declares keep exactly the deliverables they declare.
        alone = [[who] for who, _ in solo]
        for phase in phases:
            if phase.get("seats") not in alone:
                phase["deliverable"] = "report.md"
    _check_deliverables(phases, seats)
    author, author_source, base_dirty = workspace.IDENTITY, None, None
    if any(s["scope"] == "clone" for s in seats):
        if not runs.is_checkout(project_root):
            raise ValueError(f"a clone seat needs a git repository to clone, and {project_root} "
                             "is not the top of a git checkout; run from inside one, or pass "
                             "--project DIR")
        base = workspace.base_commit(project_root)
        # The seat starts from the last commit, as a subagent's worktree
        # does; work the operator has not committed never reaches it, and
        # whoever reads its answer should know that it did not.
        base_dirty = workspace.is_dirty(project_root)
        author, author_source = workspace.identity(project_root)
    else:
        base = None

    directory = runs.register(project_root, environ)

    def taken(candidate):
        # Taken while either half of a run exists: records whose environment
        # was pruned, or an environment whose records were deleted.
        return (candidate.exists()
                or runs.environment_for(project_root, candidate.name, environ).exists())

    if name:
        identifier(name)
        root = directory / name
        if taken(root):
            raise ValueError(f"run exists: {root} or its environment "
                             f"{runs.environment_for(project_root, name, environ)}; "
                             "pick another --name")
    else:
        stem = f"{datetime.date.today().isoformat()}-{kind}-{runs.slug(title)}"
        root, n = directory / stem, 2
        while taken(root):
            root, n = directory / f"{stem}-{n}", n + 1
    environment = runs.environment_for(project_root, root.name, environ)

    frozen = {
        "schema": SCHEMA, "kind": kind, "title": title.strip(), "name": root.name,
        "project_root": str(project_root), "plan_source": str(plan_source),
        "rounds": rounds, "jobs": jobs, "per_harness": per_harness,
        "phases": phases, "synthesis": synthesis, "judgment": judgment,
        "post_length": post_length, "base_commit": base, "base_dirty": base_dirty,
        "commit_identity": author_source,
        "brief": {"text": brief, "sha256": digest_text(brief)},
        "instrument": instrument, "delta": delta,
        "materials": [{k: v for k, v in m.items() if k != "content"} for m in common],
        "defaults": {k: defaults[k] for k in SEAT_FIELDS + ACCESS_FIELDS},
        "config_sources": config_sources, "overrides": overrides or {},
        "environment": str(environment), "seats": [], "prepared_at": time.time(),
    }
    root.mkdir(parents=True, mode=0o700)
    environment.mkdir(parents=True, mode=0o700)
    (root / "board" / "posts").mkdir(parents=True)
    (root / "board" / "rounds").mkdir(parents=True)
    (root / "board" / "made").mkdir(parents=True)
    (root / "chair").mkdir()
    for index, entries in enumerate(held):
        if entries:
            place = runs.held_files(root, frozen, index)
            phases[index]["materials"] = [
                {**m, "sha256": digest(place / m["path"])} for m in staging.stage(entries, place)]
    for seat in seats:
        private = seat.pop("_private")
        work = runs.seat_work(root, frozen, seat["id"])
        for sub in ("outbox", "board"):
            (work / sub).mkdir(parents=True)
        if seat["scope"] == "clone":
            workspace.create(project_root, work, base, author)
        staged = staging.stage(common + private, work / "materials")
        seat["materials"] = [m for m in staged if m["path"] not in {c["path"] for c in common}]
        seat["reads"] = [m["path"] for m in staged]
        seat["input_hashes"] = hashes(work / "materials")
        (root / "board" / "posts" / seat["id"]).mkdir(parents=True)
        runs.seat_home(root, frozen, seat["id"]).mkdir(parents=True, mode=0o700)
        write(root / "records" / seat["id"] / "state.json", {
            "status": "prepared", "session_id": None, "rounds": {},
            "persona": personas.identity(seat["persona"])})
        frozen["seats"].append(seat)
    # Second pass: the roster names every seat, which is knowable only once
    # all of them exist.
    for seat in frozen["seats"]:
        start = runs.seat_work(root, frozen, seat["id"]) / "START.md"
        private = [m for m in seat["materials"]]
        write_text(start, _start_text(frozen, seat, frozen["materials"], private))
        seat["start_sha256"] = digest(start)
    write(root / "plan.json", frozen)
    write(root / "plan-digest.json", {"sha256": digest(root / "plan.json")})
    (root / ".gitignore").write_text(
        "# A run's records hold seat transcripts; they are never project files.\n*\n")
    (environment / ".gitignore").write_text(
        "# A run's environment holds private harness homes with credentials staged "
        "for a turn.\n*\n")
    event(root, event="prepared", seats=[s["id"] for s in seats], rounds=rounds,
          isolation={s["id"]: s["isolation"] for s in seats})
    return root, frozen


def digest_text(text):
    import hashlib
    return hashlib.sha256(text.encode("utf-8")).hexdigest()
