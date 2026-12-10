"""Landing a clone seat's commits as a branch of the operator's repository.

A clone seat commits in its private clone, and promotion records those
commits as a git bundle beside the seat's receipt. Landing unbundles them
into the operator's repository and points a branch at the seat's tip: what
a Claude Code subagent's worktree branch is, for every harness. Nothing is
merged, checked out or pushed; what to do with the branch stays the
operator's call.

A run in which no seat works blind (an ask, a room) lands after every
published round, so a follow-up that adds commits moves the branch on. A
blind run lands only by hand, through `convene land`, once its rounds are
unsealed: a branch named after a seat beside the lettered attempts would
hand over the key, and a judge reading the repository would find it there.

The branch belongs to convene only while it holds what convene last put
there. It is created when absent and moved when it still points at this
run's last landing (even when the seat rewrote its history, since nobody
else built on that tip); a branch the operator moved, or one checked out
in any worktree, is left alone and the landing is refused by name.

A seat writes its own commit messages, credits included, and a live seat
named a model it was not served. Each landing therefore reads the
`Assisted-by:` trailers of the commits it brings and names every commit
whose credits match none the seat's receipts prove. It reports; it never
rewrites a commit the seat made.
"""

from __future__ import annotations

from pathlib import Path

from convene import board, harnesses, runs, seal, workspace
from convene.storage import event, read, trail

PREFIX = "convene"


class Refused(RuntimeError):
    """A landing that would overwrite a branch convene does not own."""


def clone_seats(plan):
    return [s for s in plan["seats"] if s["scope"] == "clone"]


def default_branch(plan, seat_id):
    """`convene/<run>`, or `convene/<run>/<seat>` when several seats have clones."""
    if len(clone_seats(plan)) == 1:
        return f"{PREFIX}/{plan['name']}"
    return f"{PREFIX}/{plan['name']}/{seat_id}"


def _ref(project, branch):
    result = workspace.git(project, "check-ref-format", "--branch", branch, check=False).strip()
    if not result:
        raise ValueError(f"{branch!r} is not a valid branch name")
    return "refs/heads/" + result, result


def _checked_out(project, ref):
    """Whether any worktree of the operator's repository has `ref` checked out."""
    listing = workspace.git(project, "worktree", "list", "--porcelain")
    return any(line == f"branch {ref}" for line in listing.splitlines())


def _last_landed(root, branch):
    rows = [r for r in trail(root) if r.get("event") == "landed" and r.get("branch") == branch]
    return rows[-1]["tip"] if rows else None


def proven_credits(root, plan, seat_id):
    """The `Product (model-id)` credits the seat's answered receipts prove, as export names them."""
    seat = next(s for s in plan["seats"] if s["id"] == seat_id)
    harness = harnesses.get(seat["harness"])
    credits = set()
    for path in (Path(root) / "records" / seat_id).glob("r[0-9][0-9][0-9]/receipt.json"):
        got = read(path)
        if got.get("status") == "answered" and got.get("model"):
            credits.add(f"{harness.product} ({harness.credited_model(got['model'])})")
    return sorted(credits)


def wrong_credits(project, base, tip, proven):
    """Commits in base..tip whose `Assisted-by:` values name none of `proven`.

    A commit with no such trailer is not named: a project that asks for no
    credit has none to get wrong. With nothing proven (no receipt named its
    model) there is nothing to check against, and nothing is named.
    """
    if not proven:
        return []
    listing = workspace.git(project, "log", "--format=%h%x00%(trailers:key=Assisted-by,"
                            "valueonly,separator=%x01)%x1e", tip, f"^{base}")
    wrong = []
    for record in listing.split("\x1e"):
        sha, _, values = record.strip("\n").partition("\x00")
        says = [v.strip() for v in values.split("\x01") if v.strip()]
        if sha and says and not set(says) & set(proven):
            wrong.append({"commit": sha, "says": says})
    return wrong


def latest_round(root, seat_id):
    """The latest published round in which the seat had commits, or None."""
    for n in reversed(board.published_rounds(root)):
        if board.commits_path(root, seat_id, n).exists():
            return n
    return None


def land(root, *, seat=None, round_number=None, branch=None, automatic=False):
    """Point a branch at a clone seat's commits; returns what it did.

    ``automatic`` is the call after a round: it skips the seal guard, which
    `after_round` has already settled by never landing a blind run.
    """
    root, plan = runs.load(root)
    if not automatic:
        seal.guard(root, plan, "landing a seat's commits")
    seats = clone_seats(plan)
    if not seats:
        raise ValueError(f"{plan['name']} has no clone seat, so nothing in it made commits; "
                         "an ask takes --clone, a plan scope = \"clone\"")
    if seat is None:
        if len(seats) != 1:
            raise ValueError(f"{plan['name']} has {len(seats)} clone seats; name one with "
                             f"--seat ({', '.join(s['id'] for s in seats)})")
        seat = seats[0]["id"]
    elif seat not in {s["id"] for s in seats}:
        raise ValueError(f"{seat!r} is not a clone seat of {plan['name']}; its clone seats are "
                         + ", ".join(s["id"] for s in seats))
    n = round_number or latest_round(root, seat)
    path = board.commits_path(root, seat, n) if n else None
    if not path or not path.exists():
        where = f"round {round_number}" if round_number else "any published round"
        raise ValueError(f"{seat} made no commits in {where} of {plan['name']}; whatever it "
                         "left uncommitted is in its changes.patch on the board")
    project = Path(plan["project_root"])
    # Unbundling writes objects and no ref, so concurrent landings from
    # several runs never race over FETCH_HEAD.
    listed = workspace.git(project, "bundle", "unbundle", str(path)).split()
    if not listed:
        raise RuntimeError(f"{path} names no commit; the bundle is damaged")
    tip = listed[0]
    ref, name = _ref(project, branch or default_branch(plan, seat))
    current = workspace.git(project, "rev-parse", "-q", "--verify", ref, check=False).strip() or None
    done = {"seat": seat, "round": n, "branch": name, "tip": tip, "base": plan["base_commit"],
            "previous": current}
    if current == tip:
        return {**done, "status": "current"}
    if current is not None:
        if current != _last_landed(root, name):
            raise Refused(f"branch {name} already exists and does not hold this run's last "
                          f"landing, so it is not convene's to move; `convene land "
                          f"{plan['name']} --branch NAME` lands {seat}'s commits under "
                          "another name")
        if _checked_out(project, ref):
            # Moving the ref under a worktree would leave its files showing
            # the seat's new commits reversed as uncommitted changes.
            raise Refused(f"branch {name} is checked out in a worktree, and moving it would "
                          "leave that worktree's files out of step with it; switch away from "
                          f"it, or `convene land {plan['name']} --branch NAME` for a new one")
    # The old value makes the update conditional: an empty one requires the
    # branch to be absent still, so a branch made meanwhile is never clobbered.
    workspace.git(project, "update-ref", "-m",
                  f"convene: land {plan['name']} {seat} round {n}", ref, tip, current or "")
    commits = workspace.git(project, "log", "--format=%h %s", tip, f"^{plan['base_commit']}")
    proven = proven_credits(root, plan, seat)
    wrong = wrong_credits(project, plan["base_commit"], tip, proven)
    done = {**done, "status": "moved" if current else "created",
            "commits": commits.splitlines(), "credits": proven, "wrong_credits": wrong}
    event(root, round=n, seat=seat, event="landed", branch=name, tip=tip, previous=current,
          commits=len(done["commits"]), credits=proven, wrong_credits=wrong,
          automatic=automatic)
    return done


def after_round(root, plan, n):
    """Land every clone seat that committed this round, unless the run is blind.

    A refusal is recorded on the trail and returned, never raised: the
    round is already published, and the operator reads why the branch did
    not move where the round's outcome is printed.
    """
    if seal.blind(plan):
        return []
    results = []
    for seat in clone_seats(plan):
        if not board.commits_path(root, seat["id"], n).exists():
            continue
        try:
            results.append(land(root, seat=seat["id"], round_number=n, automatic=True))
        except (Refused, ValueError, RuntimeError) as exc:
            event(root, round=n, seat=seat["id"], event="land-refused", error=str(exc))
            results.append({"seat": seat["id"], "round": n, "status": "refused",
                            "error": str(exc)})
    return results


def describe(result):
    """The lines for a landing, as `run`, `round`, `ask` and `land` print them.

    The branch first, then a `!` line for each commit whose credit no
    receipt proves, naming what it says and what it should say.
    """
    if result["status"] == "refused":
        return [f"! {result['seat']}: commits not landed: {result['error']}"]
    count = result.get("count", len(result.get("commits") or []))
    what = {"created": "created", "moved": "moved", "current": "already at"}[result["status"]]
    line = f"branch: {result['branch']} {what} {result['tip'][:9]}"
    if result["status"] != "current":
        line += f", {count} commit(s) on {result['base'][:9]}"
    if result["status"] == "moved":
        line += f" (was {result['previous'][:9]})"
    lines = [line]
    proven = " or ".join(result.get("credits") or [])
    for item in result.get("wrong_credits") or []:
        lines.append(f"! {result['seat']}: commit {item['commit']} credits "
                     f"{'; '.join(item['says'])}, but its receipts prove {proven}; fix the "
                     "trailer before merging")
    return lines
