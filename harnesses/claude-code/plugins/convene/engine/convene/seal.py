"""Sealing a round: reading blind work without learning who wrote it.

A fanout's value is that the operator judges N attempts on their merits.
It is the one kind read sealed: a panel, a room and an ask are read
attributed, because who said what is part of their answer.
Seat ids, sizes, tool counts and durations are all near-unique per seat,
so any of them printed before the drafts are read hands the operator the
identity key by arithmetic. `seal` shuffles the round's posts and made
files under letters and writes the key to a file it never prints; `board`,
`usage` and `export` withhold the attributed view until `unseal`, which
insists on a recorded judgment first. Reading the key before the drafts
spends the step and keeps none of it, and a reshuffle cannot undo that.
"""

from __future__ import annotations

import os
import random
import re
import shutil
import string
import time
from pathlib import Path

from convene import board, harnesses, runs
from convene.storage import digest, event, read, write

JUDGMENT = "judgment.md"


def sealed_dir(root, n):
    return Path(root) / "sealed" / f"r{n:03d}"


def sealed_rounds(root):
    return sorted(int(p.name[1:]) for p in (Path(root) / "sealed").glob("r[0-9][0-9][0-9]")
                  if (p / "seal.json").exists())


def is_sealed(root, n):
    return (sealed_dir(root, n) / "seal.json").exists()


def is_unsealed(root, n):
    return (sealed_dir(root, n) / "unsealed.json").exists()


def blind(plan):
    """Whether this run is read sealed: a fanout, and only a fanout.

    A room seat with `visibility = "blind"` works without reading the board,
    which keeps its position independent of the room's; who wrote it is no
    secret, so the room is read attributed like a panel or an ask. Only a
    fanout's attempts are judged before anyone may learn whose they are.
    """
    return plan["kind"] == "fanout"


def blind_rounds(plan, rounds):
    """The rounds in which a blind seat acted: the only rounds `seal` letters.

    A synthesizer's round has one seat that read the board; lettering it
    would hide nothing and leave the attempts unsealed.
    """
    if not blind(plan):
        return []
    blind_seats = {s["id"] for s in plan["seats"] if s["visibility"] == "blind"}
    return [n for n in rounds if blind_seats & set(board.acting(plan, n))]


def has_attempts(root, plan, n):
    """Whether any blind seat posted in round `n`.

    A round where every attempt failed has nothing to letter or judge, so it
    is never pending: counting it would send the operator to a `seal` that
    refuses it, and the run could never finish.
    """
    return any(board.post_path(root, s["id"], n).exists() for s in plan["seats"]
               if s["visibility"] == "blind" and s["id"] in board.acting(plan, n))


def pending(root, plan):
    """Published blind rounds with attempts the operator has not yet judged and unsealed."""
    return [n for n in blind_rounds(plan, board.published_rounds(root))
            if has_attempts(root, plan, n) and not is_unsealed(root, n)]


def empty_rounds(root, plan):
    """Published attempt rounds in which no attempt posted."""
    return [n for n in blind_rounds(plan, board.published_rounds(root))
            if not has_attempts(root, plan, n)]


def nothing_to_judge(root, plan, n):
    """Whether the judge acts in round `n` on an attempt round with no posts."""
    if judge_of(plan) not in board.acting(plan, n):
        return False
    return not has_attempts(root, plan, judged_round(plan, n, root))


def served_models(root, plan, n):
    """{seat: the model its round-`n` receipt names}, for attributed views."""
    out = {}
    for seat in plan["seats"]:
        receipt = Path(root) / "records" / seat["id"] / f"r{n:03d}" / "receipt.json"
        model = read(receipt).get("model") if receipt.exists() else None
        if model:
            out[seat["id"]] = model
    return out


def revealed(root):
    """Trail rows recording an early look at a sealed fanout, by `--reveal`."""
    from convene.storage import trail
    return [row for row in trail(root) if row.get("event") == "revealed"]


def withheld(root, plan):
    """Rounds whose attributed view is still withheld from the operator.

    Every published round stays withheld while any blind round is pending,
    not only the blind rounds themselves: a synthesis or a reply names the
    seats it read, which would hand over the key.
    """
    if not blind(plan) or not pending(root, plan):
        return []
    return [n for n in board.published_rounds(root) if not is_unsealed(root, n)]


def playing(root, plan):
    """Attempt rounds that have started and are not yet published.

    Nothing is pending until a round is published, but its receipts land as
    each seat finishes: a duration, a tool count or a token total beside a
    seat id would be the key before there is any letter to hide it behind.
    """
    if not blind(plan):
        return []
    published = set(board.published_rounds(root))
    blind_seats = [s["id"] for s in plan["seats"] if s["visibility"] == "blind"]
    return [n for n in blind_rounds(plan, range(1, board.budget(root, plan) + 1))
            if n not in published and not is_unsealed(root, n)
            and any((Path(root) / "records" / seat / f"r{n:03d}").is_dir()
                    for seat in blind_seats)]


def masked(root, plan):
    """Rounds whose per-seat numbers stay hidden: withheld ones and those in play."""
    return sorted(set(withheld(root, plan)) | set(playing(root, plan)))


def judge_of(plan):
    """The judge seat's id, or None when the operator judges."""
    by = (plan.get("judgment") or {}).get("by", "operator")
    return None if by == "operator" else by


def judged_round(plan, n, root=None):
    """The blind round a judge acting in round `n` reads.

    The latest attempt round before it that has attempts, so a failed later
    round does not hide an earlier one that `status` sends the judge to;
    with none posted, the latest attempt round, which has nothing to judge.
    """
    earlier = blind_rounds(plan, range(1, n))
    if not earlier:
        raise ValueError(f"the judge acts in round {n}, but no blind round comes before it")
    if root is not None:
        posted = [m for m in earlier if has_attempts(root, plan, m)]
        if posted:
            return posted[-1]
    return earlier[-1]


def stage_for_judge(root, plan, n):
    """Seal the attempts if needed and copy only the letters to the judge.

    The key and seal.json stay in the run directory, which an enforced jail
    never binds; what the judge sees is exactly the letters' own files.
    """
    root, judge = Path(root), judge_of(plan)
    m = judged_round(plan, n, root)
    if (sealed_dir(root, m) / JUDGMENT).exists():
        raise ValueError(f"round {m} already has a {JUDGMENT} on file, and the judge seat "
                         f"{judge!r} rules on that round next; move "
                         f"{sealed_dir(root, m) / JUDGMENT} aside so the judge can rule")
    if not is_sealed(root, m):
        seal(root, m)
    letters = read(sealed_dir(root, m) / "seal.json")["letters"]
    target = runs.seat_work(root, plan, judge) / "sealed"
    if target.exists():
        shutil.rmtree(target)
    for letter in letters:
        shutil.copytree(sealed_dir(root, m) / letter, target / letter)
    # Which shuffle the judge read. A reseal while its turn is held would give
    # its "A wins" to a different A; filing checks the judgment against this.
    staged = read(sealed_dir(root, m) / "seal.json").get("seal_id")
    write(sealed_dir(root, m) / "judge-staged.json", {"seat": judge, "round": n, "seal_id": staged})
    event(root, round=n, seat=judge, event="judge-staged", judged=m, letters=letters)


def file_judgment(root, plan, n):
    """File the judge's post as the judged round's judgment.md.

    judge.json beside it records the post's hash, so `unseal` can tell the
    judge's words from an operator's edit of them.
    """
    root, judge = Path(root), judge_of(plan)
    if not judge or judge not in board.acting(plan, n):
        return None
    m = judged_round(plan, n, root)
    post = board.post_path(root, judge, n)
    if not post.exists():
        event(root, round=n, seat=judge, event="judge-absent", judged=m)
        return None
    judgment = sealed_dir(root, m) / JUDGMENT
    if judgment.exists():
        event(root, round=n, seat=judge, event="judgment-not-filed", judged=m,
              reason=f"{JUDGMENT} was already on file")
        return None
    current = read(sealed_dir(root, m) / "seal.json").get("seal_id")
    staged = read(sealed_dir(root, m) / "judge-staged.json").get("seal_id") \
        if (sealed_dir(root, m) / "judge-staged.json").exists() else current
    if staged != current:
        event(root, round=n, seat=judge, event="judgment-not-filed", judged=m,
              reason="the letters were resealed after the judge read them")
        return None
    shutil.copyfile(post, judgment)
    write(sealed_dir(root, m) / "judge.json", {"seat": judge, "round": n,
                                               "seal_id": read(sealed_dir(root, m) / "seal.json").get("seal_id"),
                                               "judgment_sha256": digest(judgment)})
    event(root, round=n, seat=judge, event="judgment-filed", judged=m,
          sha256=digest(judgment))
    return judgment


def judged_by(root, plan, m):
    """Who wrote round `m`'s judgment: the judge seat, or the operator."""
    record = sealed_dir(root, m) / "judge.json"
    judgment = sealed_dir(root, m) / JUDGMENT
    if record.exists() and judgment.exists():
        filed = read(record)
        current = read(sealed_dir(root, m) / "seal.json").get("seal_id")
        if filed["judgment_sha256"] == digest(judgment) and filed.get("seal_id", current) == current:
            seat = next(s for s in plan["seats"] if s["id"] == filed["seat"])
            receipt = Path(root) / "records" / seat["id"] / f"r{filed['round']:03d}" / "receipt.json"
            got = read(receipt) if receipt.exists() else {}
            tier = (got.get("isolation") or {}).get("tier")
            return {"seat": seat["id"],
                    "served": f"{seat['harness']}/{got.get('model') or seat['model']}",
                    "tier": tier}
    return {"seat": "operator"}


def judge_round(root, plan, m):
    """The round in which the judge rules on blind round `m`, or None."""
    judge = judge_of(plan)
    if not judge:
        return None
    return next((r for r in range(m + 1, board.budget(root, plan) + 1)
                 if judge in board.acting(plan, r)), None)


def guard(root, plan, what):
    waiting = pending(root, plan) if withheld(root, plan) else []
    if not waiting and playing(root, plan):
        n = playing(root, plan)[0]
        raise ValueError(f"{what} is withheld while attempt round {n} plays: its numbers beside "
                         "seat ids would be the key. It opens after the round is published, "
                         "sealed, judged and unsealed; `convene status` shows its progress")
    if waiting:
        n = waiting[-1]
        rules = judge_round(root, plan, n)
        if (sealed_dir(root, n) / JUDGMENT).exists():
            step = f"the {JUDGMENT} is on file, so `convene unseal`"
        elif rules and rules not in board.published_rounds(root):
            step = f"`convene run` lets the judge seat {judge_of(plan)!r} rule on it first"
        elif not is_sealed(root, n):
            step = "`convene seal` then read sealed/"
        else:
            step = f"read sealed/r{n:03d}/, write its {JUDGMENT}, then `convene unseal`"
        raise ValueError(f"{what} is withheld while round {n} is sealed or unsealed: {step}")


def identity_terms(root, plan):
    """What could name an attempt's author: model ids, harnesses, makers, personas.

    The served versions come from the receipts, because a Claude family is
    an alias until a turn names what answered it. Names only: a bare family
    (`neon`, `sol`, `haiku`) is an ordinary word too often to count, and a
    model id (`gpt-6-luna`) carries it whenever a seat names itself
    precisely. Seat ids are left out for the same reason: `one` and `two`.
    """
    terms = set()
    for seat in plan["seats"]:
        if seat["visibility"] != "blind":
            continue
        harness = harnesses.get(seat["harness"])
        terms.update((harness.name, harness.product, *harness.identity_names))
        if not harnesses.is_family(seat["model"]):
            terms.update((seat["model"], harness.credited_model(seat["model"])))
        persona = seat.get("persona") or {}
        terms.update((board.label(seat), (persona.get("profile") or {}).get("id")))
        for path in (Path(root) / "records" / seat["id"]).glob("r[0-9][0-9][0-9]/receipt.json"):
            served = read(path).get("model")
            if served:
                terms.update((served, harness.credited_model(served)))
    return sorted(t for t in terms if t)


def names_in(text, terms):
    """The terms `text` names, matched whole, ignoring case and line breaks.

    Runs of whitespace match each other, so a persona's name wrapped across
    two lines of a report is still found.
    """
    flat = re.sub(r"\s+", " ", text)
    return sorted(t for t in terms
                  if re.search(r"(?<![A-Za-z0-9])" + re.escape(re.sub(r"\s+", " ", t))
                               + r"(?![A-Za-z0-9])", flat, re.IGNORECASE))


def named_letters(target, letters, terms):
    """{letter: {file: [terms]}} for every letter whose own words name an author.

    The patch is left out: code may name a model or a vendor for reasons of
    its own, and the commit messages that carry a credit are not in it.
    """
    found = {}
    for letter in letters:
        for file in sorted((target / letter).iterdir()):
            if file.name == board.CHANGES:
                continue
            raw = file.read_bytes()
            if b"\0" in raw[:4096]:
                continue
            hits = names_in(raw.decode("utf-8", errors="replace"), terms)
            if hits:
                found.setdefault(letter, {})[file.name] = hits
    return found


def naming_leads(root, n):
    """Round `n`'s recorded naming leads, or none while a reseal replaces them.

    `status` reads without the run lock, and a reseal removes the round's
    folder before it writes the new one.
    """
    try:
        return read(sealed_dir(root, n) / "seal.json").get("named") or {}
    except FileNotFoundError:
        return {}


def naming_warnings(named):
    """One `!` line per letter that may name its author, for `seal` and `status`.

    A match is a lead, not proof: a report may name another seat's maker,
    or a project may be about one. The operator reads the letter and says
    whether the round was still read blind.
    """
    return [f"letter {letter} names {', '.join(sorted({t for hits in files.values() for t in hits}))} "
            f"in {', '.join(files)}, which may identify its author"
            for letter, files in sorted(named.items())]


def seal(root, n=None, *, seed=None, force=False):
    """Shuffle round `n`'s posts and made files under letters; write the key.

    With no `n`, the latest blind round not yet lettered, so the `convene
    seal` that `status` names next always lands on the round it meant.
    """
    root, plan = runs.load(root)
    published = board.published_rounds(root)
    sealable = blind_rounds(plan, published)
    if not blind(plan):
        raise ValueError(f"{plan['name']} is a {plan['kind']}, read attributed; only a fanout "
                         f"is read sealed, so `convene board {plan['name']}` shows it")
    if not sealable:
        raise ValueError("no published round with a blind seat to seal")
    if n is None:
        # The same rule `status` and the judge use: a round with attempts.
        posted = [r for r in sealable if has_attempts(root, plan, r)] or sealable
        unlettered = [r for r in posted if not is_sealed(root, r)]
        n = (unlettered or posted)[-1]
    if n not in published:
        raise ValueError(f"round {n} is not published")
    if n not in sealable:
        raise ValueError(f"round {n} has no blind seat; nothing in it is read sealed "
                         f"(blind rounds: {', '.join(map(str, sealable))})")
    target = sealed_dir(root, n)
    if is_unsealed(root, n):
        raise ValueError(f"round {n} is unsealed: its key has been printed, so no reshuffle can "
                         "make it blind again. Read it attributed with `convene board`")
    if is_sealed(root, n) and not force:
        raise ValueError(f"round {n} is already sealed; reading a second shuffle beside the "
                         "first would leak the key (--force reseals anyway)")
    rules = judge_round(root, plan, n)
    if is_sealed(root, n) and rules and (sealed_dir(root, n) / "judge-staged.json").exists() \
            and rules not in board.published_rounds(root):
        raise ValueError(f"the judge seat {judge_of(plan)!r} is reading round {n}'s letters in "
                         f"round {rules}, which is not published; a reseal would give its "
                         "judgment to other letters. Finish or give up its round first "
                         f"(convene continue, or convene promote {plan['name']} {rules} "
                         "--absent)")
    present = sorted(name for name in board.acting(plan, n) if board.post_path(root, name, n).exists())
    if not present:
        raise ValueError(f"round {n} has no posts to seal")
    if len(present) > 26:
        raise ValueError("more than 26 seats cannot be lettered")
    shuffled = list(present)
    random.Random(seed if seed is not None else os.urandom(16)).shuffle(shuffled)
    judgment = target / JUDGMENT
    # A judgment is about the letters it was written against. A reseal gives
    # the letters new owners, so an old "A wins" would crown someone else;
    # the old judgment is kept beside the run as history, never reused.
    previous = None
    if judgment.exists():
        history = Path(root) / "sealed" / f"r{n:03d}-previous"
        history.mkdir(exist_ok=True)
        previous = history / f"judgment-{len(list(history.glob('judgment-*.md'))) + 1}.md"
        shutil.copyfile(judgment, previous)
        event(root, round=n, event="judgment-set-aside", path=str(previous))
    if target.exists():
        shutil.rmtree(target)
    target.mkdir(parents=True)
    key = {}
    for letter, name in zip(string.ascii_uppercase, shuffled):
        folder = target / letter
        folder.mkdir(parents=True)
        shutil.copyfile(board.post_path(root, name, n), folder / "post.md")
        made = root / "board" / "made" / name / f"r{n:03d}"
        for file in sorted(made.iterdir()) if made.is_dir() else []:
            # A run prepared before post.md was reserved may still deliver one;
            # it must not overwrite the post itself.
            copy = "deliverable-post.md" if file.name == "post.md" else file.name
            shutil.copyfile(file, folder / copy)
        key[letter] = name
    write(target / "identity-key.json", key)
    # Seats are told to keep their identity out of what they hand in; a
    # harness can still prompt one to explain its commit credit in its post.
    # A letter that names its author is reported, never rewritten.
    named = named_letters(target, sorted(key), identity_terms(root, plan))
    write(target / "seal.json", {"round": n, "letters": sorted(key), "count": len(key),
                                 "seal_id": os.urandom(8).hex(),
                                 "sealed_at": time.time(), "named": named,
                                 "posts_sha256": {k: digest(target / k / "post.md") for k in key}})
    event(root, round=n, event="sealed", count=len(key), named=sorted(named))
    return {"round": n, "letters": sorted(key), "directory": str(target),
            "judgment": str(target / JUDGMENT),
            "judgment_set_aside": str(previous) if previous else None,
            "judge": judge_of(plan), "judge_round": rules,
            "warnings": naming_warnings(named)}


def unseal(root, n=None):
    """Print the key, once the operator's judgment is on file."""
    root, plan = runs.load(root)
    sealed = sealed_rounds(root)
    if not sealed:
        raise ValueError("no sealed round; `convene seal` first")
    if n is None:
        # The latest round still waiting, rather than the latest lettered:
        # with two blind rounds, the second may be open while the first is not.
        waiting = [r for r in sealed if not is_unsealed(root, r)]
        n = (waiting or sealed)[-1]
    if n not in sealed:
        raise ValueError(f"round {n} is not sealed")
    target = sealed_dir(root, n)
    judgment = target / JUDGMENT
    if not judgment.exists() or not judgment.read_text(encoding="utf-8").strip():
        raise ValueError(f"write your judgment of the lettered drafts to {judgment} before "
                         "unsealing; the key is printed only after it is on file")
    key = read(target / "identity-key.json")
    if is_unsealed(root, n):
        by = read(target / "unsealed.json").get("judged_by") or {"seat": "operator"}
    else:
        by = judged_by(root, plan, n)
        # How the round may be read travels with it, into every export.
        write(target / "unsealed.json", {"round": n, "unsealed_at": time.time(),
                                         "seal_id": read(target / "seal.json").get("seal_id"),
                                         "judgment_sha256": digest(judgment),
                                         "judged_by": by, "warnings": round_warnings(root, n)})
        event(root, round=n, event="unsealed", judged_by=by["seat"])
    # The key names the version that answered the round, as a receipt does,
    # not the family the plan asked for.
    answered = served_models(root, plan, n)
    served = {s["id"]: f"{s['harness']}/{answered.get(s['id']) or s['model']}"
              for s in plan["seats"]}
    return {"round": n, "judged_by": by, "warnings": round_warnings(root, n),
            "key": {letter: {"seat": seat, "served": served.get(seat)}
                    for letter, seat in key.items()}}


def round_warnings(root, n):
    """Everything that changes how sealed round `n` may be read: naming leads
    and early looks."""
    return (naming_warnings(naming_leads(root, n))
            + [reveal_warning(row) for row in revealed(root) if n in (row.get("rounds") or [])])


def reveal_warning(row):
    """The `!` line for an early look a `--reveal` recorded."""
    rounds = ", ".join(map(str, row.get("rounds") or []))
    return (f"round {rounds} was looked at before unseal (`{row.get('by')}` on "
            f"{row.get('seat') or 'every seat'}), so it is not read blind")
