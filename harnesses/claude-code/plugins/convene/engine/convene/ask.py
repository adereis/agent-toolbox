"""One question to one seat, and follow-ups on the same session.

An ask is the subagent call of convene. `convene ask codex/sol "..."`
prepares a one-seat run of kind `ask`, plays its round and prints the
answer with its receipt; `convene ask --to RUN "..."` files the next
message as that round's chair note, raises the budget by one and plays
it, so the seat resumes its own native session the way a subagent takes
a follow-up. Everything else a run guarantees holds unchanged: the
frozen plan, the isolation tier, the served model pinned across turns,
the receipts and their warnings.

With `--clone` the ask delegates a task instead of a question: the seat
gets its own clone of the repository, commits there, and every round
lands its commits as the branch `convene/<run>` (`landing.py`), the way a
subagent working in a worktree hands back a branch.
"""

from __future__ import annotations

import shutil
from pathlib import Path

from convene import (board, harnesses, hostpaths, landing, plan as plan_, round as round_,
                     runs)
from convene.storage import digest, event, lock, read, safe_name, trail

TITLE_LENGTH = 60


def _stage_files(files):
    """Normalize `--file` paths to material entries, disambiguating duplicate names."""
    seen, entries = {}, []
    for raw in files or ():
        physical = Path(raw).expanduser().resolve()
        name = safe_name(physical.name)
        count = seen.get(name, 0) + 1
        seen[name] = count
        staged = name if count == 1 else f"{count}-{name}"
        entries.append({"path": staged, "source": str(physical)})
    return entries


def _check_out(out):
    """Validate `--out PATH` before spending tokens; returns (resolved_path, filename)."""
    if out is None:
        return None, None
    target = Path(out).expanduser().resolve()
    if target.exists():
        raise ValueError(f"output path already exists: {target}")
    filename = safe_name(target.name)
    if filename == "changes.patch":
        raise ValueError("changes.patch is reserved for a clone seat's diff; pick another --out name")
    return target, filename


def _play(root, n, target, timeout):
    """Play round `n` and copy its deliverable to `--out PATH`.

    The path is recorded first: a quota stop holds the round before anything
    is made, and the command that closes it (`promote`) was never told where
    the file goes.
    """
    if target is not None:
        event(root, round=n, event="out", path=str(target))
    round_.run_round(root, n, timeout=timeout)
    if n in board.published_rounds(root):
        deliver(root, n)


def deliver(root, n):
    """Copy round `n`'s deliverable to the `--out PATH` its ask gave.

    Returns None when it gave none, else the path, whether the file was
    saved there, and why not.
    """
    asked = [row["path"] for row in trail(root)
             if row.get("event") == "out" and row.get("round") == n]
    if not asked:
        return None
    root, plan = runs.load(root, verify=False)
    target = Path(asked[-1])
    made = board.made_path(root, plan["seats"][0]["id"], n, board.deliverable(plan, n, root))
    out = {"path": str(target), "saved": False, "error": None}
    if not made.exists():
        return {**out, "error": "the seat did not write it"}
    if target.exists():
        # Checked before the ask spent anything, but a held round can close days later.
        return {**out, "error": f"that path now exists; the file is at {made}"}
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(made, target)
    return {**out, "saved": True}


def parse_seat(spec):
    """`codex/sol` -> ("codex", "sol"); a bare harness takes its own default model."""
    harness, slash, model = str(spec).strip().partition("/")
    known = list(harnesses.registry())
    if harness not in known:
        raise ValueError(f"name a seat as HARNESS or HARNESS/MODEL, with HARNESS one of "
                         f"{', '.join(known)}: {spec!r}")
    if slash and not model:
        raise ValueError(f"no model after the slash in {spec!r}")
    # Named explicitly even when it is the harness's default, so a model in
    # the operator's convene.toml, written for another harness, cannot reach
    # this seat: `opus` handed to Codex is refused by its catalog.
    return harness, model or harnesses.get(harness).default_model


def title_of(question):
    line = next((l.strip() for l in question.splitlines() if l.strip()), "")
    return line if len(line) <= TITLE_LENGTH else line[:TITLE_LENGTH - 1].rstrip() + "…"


def start(question, seat_spec, *, context, project=None, persona=None, tools=None,
          web=None, images=None, scope=None, effort=None, files=(), out=None, name=None,
          timeout=None, environ=None, tier="strongest", trusted=None, dirs=(), hide=(),
          ignored=None, min_quota=None):
    """Prepare an ask and play its first round; returns the run directory.

    ``tier`` is for `convene doctor --live` alone; every ask runs under
    the strongest tier.
    """
    if not str(question).strip():
        raise ValueError("the question is empty")
    target, filename = _check_out(out)
    harness, model = parse_seat(seat_spec)
    seat = {"id": harness, "persona": persona or plan_.ASK_PERSONA}
    if tools is not None:
        seat["tools"] = tools
    supplied = {"schema": 1, "kind": "ask", "title": title_of(question), "rounds": 1,
                "harness": harness, "model": model, "context": context,
                "brief": {"text": question}, "seats": [seat]}
    if filename is not None:
        supplied["deliverable"] = filename
    if (filename is not None or scope == "clone") and tools is None:
        supplied["tools"] = "write"
    if files:
        supplied["materials"] = _stage_files(files)
    if dirs:
        supplied["dirs"] = [str(Path(d).expanduser().resolve()) for d in dirs]
    for key, value in (("effort", effort), ("scope", scope), ("web", web),
                       ("images", images), ("trusted", trusted), ("ignored", ignored),
                       ("min_quota", min_quota)):
        if value is not None:
            supplied[key] = value
    project_root = runs.project_root(project)
    if hide:
        # Typed in a shell, so a path is taken from where the caller stands,
        # as --file is; from outside the project, from the project's root.
        here = [Path(p).expanduser().absolute() for p in hide]
        supplied["hide"] = [str(p) if project_root in p.resolve().parents else raw
                            for p, raw in zip(here, hide)]
    root, _ = plan_.freeze(supplied, plan_dir=project_root, plan_source="convene ask",
                           project_root=project_root, name=name, environ=environ, tier=tier)
    _play(root, 1, target, timeout)
    return root


def follow_up(root, message, *, out=None, timeout=None):
    """File the next message and play its round on the resumed session."""
    if not str(message).strip():
        raise ValueError("the follow-up is empty")
    target, filename = _check_out(out)
    root, plan = runs.load(root)
    if plan["kind"] != "ask":
        raise ValueError(f"{plan['name']} is a {plan['kind']}, not an ask; a room takes a "
                         "chair note in chair/rNNN.md before its next round")
    seat = plan["seats"][0]
    if filename is not None and seat["tools"] != "write":
        raise ValueError(f"{plan['name']} was prepared with tools = \"{seat['tools']}\", "
                         "which cannot write files; start a new ask with --out or --tools write")
    runs.require_environment(root, plan)
    hostpaths.refuse(message, plan["seats"], plan["project_root"],
                     lambda s: plan["materials"] + s["materials"], "follow-up")
    with lock(root / "run.lock"):
        published = board.published_rounds(root)
        allowed = board.budget(root, plan)
        if len(published) != allowed:
            # A held round or a follow-up still playing: a second message now
            # would land in a round whose answer nobody has read yet.
            raise RuntimeError(f"{plan['name']} has not answered its last message yet: "
                               f"{round_.status(root)['next']}")
        n = allowed + 1
        note = root / "chair" / f"r{n:03d}.md"
        note.write_text(message.rstrip() + "\n", encoding="utf-8")
        if filename is not None:
            (root / "chair" / f"r{n:03d}.deliverable").write_text(filename + "\n", encoding="utf-8")
        board.extend(root, n)
    _play(root, n, target, timeout)
    return root, n


def result(root, n=None, *, out=None):
    """What the asker reads: the answer, and the receipt it rests on."""
    root, plan = runs.load(root, verify=False)
    seat = plan["seats"][0]
    published = board.published_rounds(root)
    data = round_.status(root)
    n = n or (data["held"][0]["round"] if data["held"] else (published[-1] if published else 1))
    receipt_path = root / "records" / seat["id"] / f"r{n:03d}" / "receipt.json"
    got = read(receipt_path) if receipt_path.exists() else {}
    if not got:
        # Refused before its turn (a preflight, a missing login, a jail that
        # could not be built): no receipt exists, and the reason is in the
        # run trail. An ask that printed only "not run" would hide it.
        stops = [row for row in trail(root) if row.get("event") == "stopped"
                 and row.get("seat") == seat["id"] and row.get("round") == n]
        if stops:
            got = {"status": "stopped", "error": stops[-1].get("error")}
    post = board.post_path(root, seat["id"], n)
    answer = post.read_text(encoding="utf-8") if post.exists() and got.get("status") == "answered" \
        else None
    asked_file = board.deliverable(plan, n, root)
    output = None
    if asked_file:
        made = board.made_path(root, seat["id"], n, asked_file)
        if out is not None:
            target = Path(out).expanduser().resolve()
            output = ({"path": str(target), "filename": asked_file, "saved": True,
                       "bytes": target.stat().st_size, "sha256": digest(target)}
                      if target.exists() and made.exists() and digest(target) == digest(made)
                      else {"path": str(target), "filename": asked_file, "saved": False,
                            "kept": str(made) if made.exists() else None})
        elif made.exists():
            output = {"path": str(made), "filename": asked_file, "saved": True,
                      "bytes": made.stat().st_size, "sha256": digest(made)}
        else:
            output = {"path": None, "filename": asked_file, "saved": False}
    delegated = None
    if seat["scope"] == "clone":
        delegated = _delegated(root, plan, seat["id"], n)
    return {"run": str(root), "name": plan["name"], "round": n, "seat": seat["id"],
            "harness": seat["harness"], "model": harnesses.model_text(seat),
            "persona": board.label(seat), "scope": seat["scope"],
            "context": seat["context"],
            "tools": seat["tools"], "status": got.get("status") or "not run",
            "answer": answer, "output": output, "served": got.get("model"),
            "seconds": got.get("seconds"), "tool_calls": got.get("tool_calls"),
            "materials": got.get("materials"),
            "tier": (got.get("isolation") or {}).get("tier"),
            "warnings": got.get("warnings") or [], "access": got.get("access") or {},
            "error": got.get("error"),
            "quota_resets_at": got.get("quota_resets_at"), "delegated": delegated,
            "next": data["next"]}


def _delegated(root, plan, seat_id, n):
    """What a clone ask's round left behind: its commits, its branch, the rest."""
    rows = [r for r in trail(root) if r.get("seat") == seat_id and r.get("round") == n]
    made = next((r for r in reversed(rows) if r.get("event") == "commits"), None)
    landed = next((r for r in reversed(rows) if r.get("event") in ("landed", "land-refused")),
                  None)
    landing_ = None
    if landed and landed["event"] == "land-refused":
        landing_ = {"seat": seat_id, "status": "refused", "error": landed["error"]}
    elif landed:
        landing_ = {"seat": seat_id, "status": "moved" if landed.get("previous") else "created",
                    "branch": landed["branch"], "tip": landed["tip"],
                    "previous": landed.get("previous"), "base": plan["base_commit"],
                    "count": landed.get("commits", 0), "credits": landed.get("credits"),
                    "wrong_credits": landed.get("wrong_credits")}
    elif made and made.get("tip"):
        # Promoted with nothing new to land: the branch already held it.
        landing_ = {"seat": seat_id, "status": "current", "tip": made["tip"],
                    "branch": landing.default_branch(plan, seat_id),
                    "base": plan["base_commit"]}
    patch = board.made_path(root, seat_id, n, board.CHANGES)
    return {"base": plan["base_commit"], "base_dirty": bool(plan.get("base_dirty")),
            "identity": plan.get("commit_identity"),
            "commits": made.get("commits", 0) if made else 0,
            "uncommitted": bool(made and made.get("uncommitted")),
            "patch": str(patch) if patch.exists() else None, "landing": landing_}


def render(data):
    """The answer first, then the receipt, the warnings and the next step."""
    lines = []
    if data["answer"]:
        lines.append(data["answer"].rstrip())
        lines.append("")
    output = data.get("output")
    if output and output.get("saved"):
        lines.append(f"saved: {output['path']} ({output['bytes']} bytes, sha256 {output['sha256'][:12]})")
    receipt = [f"{data['harness']}/{data['model']}", data["persona"],
               f"context {data['context']}", f"scope {data['scope']}",
               f"tools {data['tools']}"]
    if data["served"]:
        receipt.append(f"served {data['served']}")
    if data["tier"]:
        receipt.append(f"tier {data['tier']}")
    if data["seconds"] is not None:
        receipt.append(f"{data['seconds']:.1f}s")
    if data["tool_calls"] is not None:
        receipt.append(f"{data['tool_calls']} tool calls")
    if data["materials"]:
        receipt.append(round_.opened_text(data["materials"]))
    lines.append(f"--- {data['status']}, round {data['round']} of {data['name']}: "
                 + ", ".join(receipt))
    if data["status"] == "quota":
        lines.append("HELD on a provider quota"
                     + (f"; resets {data['quota_resets_at']}" if data["quota_resets_at"] else ""))
    if data["error"] and data["status"] != "answered":
        lines.append(f"error: {data['error'][:400]}")
    if output and not output.get("saved") and data["status"] == "answered":
        lines.append(f"! {output['path']} NOT SAVED: that path now exists; the file is at "
                     f"{output['kept']}" if output.get("kept") else
                     f"! {output['filename']} NOT MADE: the seat answered without writing "
                     f"outbox/{output['filename']}")
    lines += _delegated_lines(data.get("delegated"), data["status"])
    if data["access"]:
        lines.append("gave: " + round_.access_text(data["access"]))
    lines += [f"! {warning}" for warning in data["warnings"]]
    lines.append(f"next: {data['next']}")
    return "\n".join(lines)


def _delegated_lines(delegated, status):
    """The branch first, then what is not on it, then where the seat started."""
    if not delegated or status != "answered":
        return []
    lines = []
    landed = delegated["landing"]
    if landed:
        lines += landing.describe(landed)
    else:
        lines.append(f"no commits: the seat committed nothing on {delegated['base'][:9]}, "
                     "so no branch was made")
    if delegated["uncommitted"]:
        lines.append("! the seat left uncommitted work, which is not on the branch; "
                     f"changes.patch holds all of it: {delegated['patch']}")
    if delegated["identity"] == "generic":
        lines.append("! commits are authored by the generic convene seat identity, because "
                     "this repository's git config names no user.name and user.email")
    if delegated["base_dirty"]:
        lines.append(f"base: {delegated['base'][:9]}, your last commit; the seat never saw "
                     "the uncommitted changes in your checkout")
    return lines


def exit_code(data):
    if data["status"] == "answered":
        output = data.get("output")
        if output and not output.get("saved"):
            return 1
        landed = (data.get("delegated") or {}).get("landing")
        if landed and landed["status"] == "refused":
            return 1
        return 0
    return 3 if data["status"] == "quota" else 1


def read_question(value, stdin):
    """`-` reads the text from standard input, for a question too long for argv."""
    return stdin.read() if value == "-" else value
