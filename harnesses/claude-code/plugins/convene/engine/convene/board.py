"""The board: the shared, append-only record of promoted posts and made files.

Promotion is the only writer of shared state and runs with every seat
stopped. It copies, hashes and attributes; it never reads a post to decide
whether it belongs. A digest concatenates posts whole and never summarizes:
a controller that compressed four posts into a paragraph would become the
room's narrator, and every later round would answer its reading rather than
what the seats wrote.
"""

from __future__ import annotations

import mimetypes
import re
import shutil
from pathlib import Path

from convene import harnesses, runs, workspace
from convene.storage import digest, event, read, write

RULE = "-" * 68
CHANGES = "changes.patch"
# The operator's copy of a round's digest: each header names harness/model.
OPERATOR = "attributed.md"
# A clone seat's commits, kept with its records rather than on the board:
# a seat reading the board needs the patch, and only landing needs these.
COMMITS = "commits.bundle"


def label(seat):
    return seat["persona"]["profile"]["label"]


def phase_for(plan, n):
    first = 1
    for phase in plan["phases"]:
        if first <= n < first + phase["rounds"]:
            return phase
        first += phase["rounds"]
    return plan["phases"][-1]


def acting(plan, n):
    """The seats that speak in round `n`. The rest are listening, not absent."""
    named = phase_for(plan, n).get("seats")
    every = [s["id"] for s in plan["seats"]]
    return every if not named else [s for s in every if s in named]


def releases(plan, seat, n):
    """The files phases release to `seat` by round `n`, one row per phase:
    (the round, the phase's index, its materials). Only the seats a phase
    names receive its files."""
    out, first = [], 1
    for index, phase in enumerate(plan["phases"]):
        if first > n:
            break
        if phase.get("materials") and seat in acting(plan, first):
            out.append((first, index, phase["materials"]))
        first += phase["rounds"]
    return out


def released(plan, seat, n, *, since=1):
    """The materials phases released to `seat` in rounds `since` to `n`."""
    return [m for at, _, materials in releases(plan, seat, n) if at >= since for m in materials]


def deliverable(plan, n, root=None):
    if root is not None:
        sidecar = Path(root) / "chair" / f"r{n:03d}.deliverable"
        if sidecar.exists():
            name = sidecar.read_text(encoding="utf-8").strip()
            if name:
                return name
    return phase_for(plan, n).get("deliverable")


def declared_files(plan, root=None, n=None):
    """Every file any phase asks for: a late correction still has a home."""
    names = {p["deliverable"] for p in plan["phases"] if p.get("deliverable")}
    if root is not None and n is not None:
        extra = deliverable(plan, n, root)
        if extra:
            names.add(extra)
    return sorted(names)


def _is_binary(raw):
    """Whether raw bytes are binary rather than UTF-8 text."""
    if b"\x00" in raw:
        return True
    try:
        raw.decode("utf-8")
        return False
    except UnicodeDecodeError:
        return True


def board_order(seats, n):
    """Rotated by round so no seat always anchors the read."""
    names = [s["id"] for s in seats]
    offset = (n - 1) % len(names)
    return names[offset:] + names[:offset]


def post_path(root, seat, n):
    return Path(root) / "board" / "posts" / seat / f"r{n:03d}.md"


def commits_path(root, seat, n):
    return Path(root) / "records" / seat / f"r{n:03d}" / COMMITS


def made_path(root, seat, n, name):
    return Path(root) / "board" / "made" / seat / f"r{n:03d}" / name


def chair_note(root, n):
    """What the operator told the room before round `n`, if anything.

    The operator is the only one who sees both the room and the world it
    writes for. The note travels with every acting seat's turn and is copied
    onto the round's digest; it is not a post and the chair takes no seat.
    """
    path = Path(root) / "chair" / f"r{n:03d}.md"
    if not path.exists():
        return None
    return path.read_text(encoding="utf-8").strip() or None


def spoke(root, plan, n):
    return [name for name in acting(plan, n) if post_path(root, name, n).exists()]


def others_spoke(root, plan, seat, n):
    return bool([name for name in spoke(root, plan, n) if name != seat])


def last_heard(root, plan, seat, n):
    """The latest round up to `n` in which `seat` heard somebody else."""
    return next((r for r in range(n, 0, -1) if others_spoke(root, plan, seat, r)), None)


def compose_digest(root, plan, n, served=None):
    """Round `n`'s posts and made files, attributed by label and seat id.

    With ``served`` ({seat: model}), each header also names harness/model:
    the operator's copy, written header by header so a post's own words
    are never mistaken for one. Seats read the copy without it.

    A seat that posted without the file its phase asked for is named under
    the posts. Its prompt said where to write it, so a missing file is the
    trace any failure leaves, a seat whose tools never worked among them,
    and a post alone reads like a finished turn.
    """
    labels = {s["id"]: label(s) for s in plan["seats"]}
    offline = {s["id"] for s in plan["seats"] if not harnesses.may_search(s)}
    text = f"# The board -- round {n}\n\n"
    note = chair_note(root, n)
    if note:
        text += f"{RULE}\n## From the chair\n{RULE}\n\n{note}\n\n"
    included, made = {}, {}
    for name in board_order(plan["seats"], n):
        post = post_path(root, name, n)
        if not post.exists():
            continue
        mark = "  [no web]" if name in offline else ""
        who = name
        if served is not None:
            seat = next(s for s in plan["seats"] if s["id"] == name)
            who = f"{name}, {seat['harness']}/{served.get(name) or seat['model']}"
        text += f"{RULE}\n## {labels[name]}  ({who}){mark}\n{RULE}\n\n"
        text += post.read_text(encoding="utf-8").strip() + "\n\n"
        included[name] = digest(post)
        folder = Path(root) / "board" / "made" / name / f"r{n:03d}"
        for file in sorted(folder.iterdir()) if folder.is_dir() else []:
            raw = file.read_bytes()
            sha = digest(file)
            text += f"### {file.name}\n\n"
            if _is_binary(raw):
                mime = mimetypes.guess_type(file.name)[0] or "application/octet-stream"
                rel = f"board/made/{name}/r{n:03d}/{file.name}"
                text += f"Binary file ({mime}, {len(raw)} bytes, sha256 `{sha[:12]}`, at `{rel}`).\n\n"
            else:
                body = raw.decode("utf-8").strip()
                text += (f"```\n{body}\n```\n\n" if file.suffix in (".patch", ".diff") else body + "\n\n")
            made.setdefault(name, {})[file.name] = sha
    absent = [s for s in acting(plan, n) if s not in included]
    asked = deliverable(plan, n, root)
    unmade = [s for s in included if asked and asked not in made.get(s, {})]
    missing = []
    if absent:
        missing.append(f"No post this round from: {', '.join(labels[a] for a in absent)}.")
    if unmade:
        missing.append(f"No {asked} this round from: {', '.join(labels[u] for u in unmade)}.")
    if missing:
        text += f"{RULE}\n\n" + "\n".join(missing) + "\n"
    return text, included, absent, made, unmade


# A post's header line, as `compose_digest` writes it: label, seat id, mark.
HEADER = re.compile(r"^(## .*  )\(([^()\n]+)\)((?:  \[no web\])?)$", re.MULTILINE)


def attributed(text, plan, served=None):
    """A digest written before `attributed.md` existed, as the operator reads it.

    The model is the version that answered (`served`, from the round's
    receipts), falling back to the plan's. Only header lines change: a post
    that writes "(one)" in its own words keeps its words.
    """
    seats = {s["id"]: s for s in plan["seats"]}

    def label(match):
        seat = seats.get(match.group(2))
        if not seat:
            return match.group(0)
        model = (served or {}).get(seat["id"]) or seat["model"]
        return f"{match.group(1)}({seat['id']}, {seat['harness']}/{model}){match.group(3)}"
    return HEADER.sub(label, text)


def collect_made(root, plan, seat, n):
    """Move the seat's declared files out of its outbox, and capture its clone's changes."""
    name = seat["id"]
    outbox = runs.seat_work(root, plan, name) / "outbox"
    asked = deliverable(plan, n, root)
    for file in declared_files(plan, root, n):
        written = outbox / file
        if not written.exists() or not written.read_bytes().strip():
            if file == asked:
                event(root, round=n, seat=name, event="unmade", file=file)
            continue
        kept = made_path(root, name, n, file)
        kept.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(written, kept)
        written.unlink()
        event(root, round=n, seat=name, event="made" if file == asked else "revised",
              file=file, bytes=kept.stat().st_size, sha256=digest(kept))
    if seat["scope"] == "clone":
        tree = runs.seat_work(root, plan, name) / workspace.REPO
        patch = workspace.capture(tree, plan["base_commit"])
        if patch.strip():
            kept = made_path(root, name, n, CHANGES)
            kept.parent.mkdir(parents=True, exist_ok=True)
            kept.write_text(patch, encoding="utf-8")
            event(root, round=n, seat=name, event="changes", bytes=kept.stat().st_size,
                  sha256=digest(kept))
        # Every round, cumulative from the base: the latest bundle alone is
        # what a branch lands, and an earlier one is the seat's work then.
        kept = commits_path(root, name, n)
        commits = workspace.bundle(tree, plan["base_commit"], kept)
        event(root, round=n, seat=name, event="commits",
              commits=commits["commits"] if commits else 0,
              tip=commits["tip"] if commits else None,
              bytes=kept.stat().st_size if commits else 0,
              sha256=digest(kept) if commits else None,
              uncommitted=workspace.uncommitted(tree))


def promote(root, n):
    """Move every answered seat's post and files onto the board; publish the digest."""
    root, plan = runs.load(root)
    for seat in plan["seats"]:
        name = seat["id"]
        if name not in acting(plan, n):
            continue
        answer = root / "records" / name / f"r{n:03d}" / "answer.md"
        if not answer.exists() or not answer.read_bytes().strip():
            event(root, round=n, seat=name, event="absent")
            continue
        post = post_path(root, name, n)
        if post.exists():
            raise RuntimeError(f"round {n} already promoted for {name}")
        shutil.copyfile(answer, post)
        event(root, round=n, seat=name, event="promoted", bytes=post.stat().st_size,
              sha256=digest(post))
        collect_made(root, plan, seat, n)
    text, included, absent, made, unmade = compose_digest(root, plan, n)
    out = root / "board" / "rounds" / f"r{n:03d}"
    out.mkdir(parents=True, exist_ok=True)
    (out / "digest.md").write_text(text, encoding="utf-8")
    # The operator's attributed copy, composed now rather than rewritten from
    # the seats' copy later, so only real headers carry the model.
    (out / OPERATOR).write_text(compose_digest(root, plan, n, served=_served(root, plan, n))[0],
                                encoding="utf-8")
    write(out / "digest.json", {"round": n, "order": board_order(plan["seats"], n),
                                "posts": included, "made": made, "absent": absent,
                                "deliverable": deliverable(plan, n, root), "unmade": unmade,
                                "chair_note": chair_note(root, n) is not None,
                                "digest_sha256": digest(out / "digest.md")})
    signal = convergence(root, plan, n)
    write(out / "convergence.json", signal)
    event(root, round=n, event="round-closed", posted=len(included), absent=len(absent))
    event(root, round=n, event="convergence", novelty=signal["novelty"],
          closing=signal["closing"], converged=signal["converged"], reason=signal["reason"])
    return {"posted": sorted(included), "absent": absent, "made": made,
            "deliverable": deliverable(plan, n, root), "unmade": unmade,
            "convergence": {k: signal[k] for k in ("novelty", "closing", "converged", "reason")}}


def published_rounds(root):
    return sorted(int(p.name[1:]) for p in (Path(root) / "board" / "rounds").glob("r[0-9][0-9][0-9]"))


def _served(root, plan, n):
    out = {}
    for seat in plan["seats"]:
        receipt = Path(root) / "records" / seat["id"] / f"r{n:03d}" / "receipt.json"
        model = read(receipt).get("model") if receipt.exists() else None
        if model:
            out[seat["id"]] = model
    return out


def text(root, plan, *, round_number=None, attribute=True):
    numbers = published_rounds(root)
    if round_number is not None:
        if round_number not in numbers:
            raise ValueError(f"round {round_number} is not published")
        numbers = [round_number]
    parts = []
    for n in numbers:
        body = (Path(root) / "board" / "rounds" / f"r{n:03d}" / "digest.md").read_text(encoding="utf-8")
        operator = Path(root) / "board" / "rounds" / f"r{n:03d}" / OPERATOR
        if attribute and operator.exists():
            parts.append(operator.read_text(encoding="utf-8"))
        else:
            # A run promoted before the operator's copy existed.
            parts.append(attributed(body, plan, _served(root, plan, n)) if attribute else body)
    return "\n".join(parts)


# A room that has stopped producing positions keeps producing paragraphs,
# so it cannot be trusted to notice it is finished. Both signals read the
# board and nothing else; no model call is spent asking a room whether it is
# done. Heuristics fitted to measured rooms, not laws; a plan can move them.
STOP_NOVELTY = 55.0
STOP_CLOSING = 0.75
CLOSING = re.compile(
    r"\b(unanimous|our work here|the room has|settled|adjourn|no more objections|"
    r"nothing further|nothing to add|verdict)", re.IGNORECASE)
WORD = re.compile(r"[a-z][a-z'-]+")
COMMON = frozenset("""the a an and or but of to in is it that this for with as on not you we
they be are was were has have had will would can could their its his her them me my our
your if then than so what which who when how all any each other more most some such no nor
only own same too very just do does did at by from up down out off over under again once
here there why while about against between into through during before after above
below""".split())


def _content_words(text):
    return {w for w in WORD.findall(text.lower()) if w not in COMMON and len(w) > 3}


def convergence(root, plan, n):
    """How close the room is to having nothing left to say, after round `n`.

    Novelty is the share of a post's content words that seat has never used
    before; closing is the share of speaking seats reaching for consensus
    language. Either must hold for two consecutive rounds, because one round
    of agreement is noise.
    """
    seats = [s["id"] for s in plan["seats"]]
    seen = {s: set() for s in seats}
    series = []
    for number in range(1, n + 1):
        novel, closers = [], 0
        for name in spoke(root, plan, number):
            body = post_path(root, name, number).read_text(encoding="utf-8")
            words = _content_words(body)
            novel.append(100 * len(words - seen[name]) / max(1, len(words)))
            seen[name] |= words
            closers += bool(CLOSING.search(body))
        series.append({"round": number,
                       "novelty": round(sum(novel) / len(novel), 1) if novel else None,
                       "closing": round(closers / len(novel), 2) if novel else None})
    quiet_at = plan.get("stop_novelty", STOP_NOVELTY)
    closed_at = plan.get("stop_closing", STOP_CLOSING)
    last = series[-2:]
    usable = last if all(x["novelty"] is not None for x in last) else []
    quiet = len(usable) == 2 and all(x["novelty"] <= quiet_at for x in usable)
    closed = len(usable) == 2 and all(x["closing"] >= closed_at for x in usable)
    return {"round": n, "novelty": series[-1]["novelty"] if series else None,
            "closing": series[-1]["closing"] if series else None,
            "converged": quiet or closed,
            "reason": "novelty" if quiet else "closing" if closed else None, "series": series}


def budget(root, plan):
    """Rounds this run may play: what it declared, plus extensions.

    Kept outside the frozen plan so the budget can move without touching
    what the seats were promised.
    """
    path = Path(root) / "budget.json"
    return read(path)["rounds"] if path.exists() else plan["rounds"]


def extend(root, rounds):
    """Raise the round budget. One way, because lowering it orphans rounds."""
    root, plan = runs.load(root)
    current = budget(root, plan)
    if not isinstance(rounds, int) or rounds <= current:
        raise ValueError(f"this run already allows {current} rounds")
    write(root / "budget.json", {"rounds": rounds, "declared": plan["rounds"]})
    event(root, event="budget-extended", rounds=rounds, was=current)
    return rounds
