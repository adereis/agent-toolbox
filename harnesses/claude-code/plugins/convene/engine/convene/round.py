"""Running one turn per acting seat and closing the round.

Every launch, however it ends, banks the same records: the prompt, the
launch (argv, wrapper, tier attestation, environment names), the event
stream, stderr and a receipt. A quota stop is classified rather than
filed as a failure, and it holds the round open instead of publishing an
absence: a published board is never rewritten.
"""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from convene import (board, harnesses, hostpaths, isolation, landing, observe, platform, quota,
                     runs, seal, sessions, staging, workspace)
from convene.storage import digest, event, hashes, lock, read, trail, write, write_text


def state_path(root, seat):
    return Path(root) / "records" / seat / "state.json"


def seat_named(plan, value):
    for seat in plan["seats"]:
        if seat["id"] == value:
            return seat
    raise ValueError(f"no seat {value!r}; seats: {', '.join(s['id'] for s in plan['seats'])}")


def turn_prompt(root, plan, seat, n, *, cold=False):
    """What a seat is told when the run moves.

    Round one delivers the standing assignment whole. Later rounds send one
    line: everything standing is already in the session, so repeating it
    would buy nothing and cost tokens on every seat. A cold seat (no
    session at round > 1) gets the assignment again and is told to read the
    boards it missed.
    """
    name = seat["id"]
    phase = board.phase_for(plan, n)
    start = (runs.seat_work(root, plan, name) / "START.md").read_text(encoding="utf-8")
    if plan["kind"] == "ask":
        return _ask_prompt(root, start, n, cold=cold,
                           deliverable=board.deliverable(plan, n, root),
                           task=seat["scope"] == "clone")
    first = next((r for r in range(1, n + 1) if name in board.acting(plan, r)), n)
    alone = len(plan["seats"]) == 1
    if n == 1:
        text = start + ("\nPost now." if alone else "\nNobody has posted yet. Post now.")
    elif n == first and not cold:
        # The seat's first scheduled turn: a synthesizer, or a seat a phase
        # kept quiet until now. It has the assignment and, when it sees the
        # board, the rounds so far.
        text = start + ("\nThe others have posted; the latest board is "
                        f"board/round-{n - 1:03d}/digest.md and earlier rounds are beside it. "
                        "Read them, then post." if seat["visibility"] == "board"
                        else "\nPost now.")
    elif cold and seat["visibility"] != "board":
        # No board is ever staged for this seat, so it cannot catch up by
        # reading one; it starts over from the assignment.
        text = (start + "\nYour earlier session could not be resumed. You work on your own and "
                "do not see the others' posts; post now from the assignment above.")
    elif cold:
        text = (start + "\nYou are joining a room already in progress. Read the boards under "
                f"board/, beginning with board/round-{n - 1:03d}/digest.md, then post as the "
                "others do. Answer your colleagues by name. You were expected earlier and could "
                "not be reached, so nothing the room has said is a reply to you.")
    elif alone:
        text = "Your next turn. Post again, going on from what you have posted."
    elif seat["visibility"] != "board":
        text = "Post again. You do not see the others' posts; continue from your own."
    elif board.others_spoke(root, plan, name, n - 1):
        text = (f"The board has moved: board/round-{n - 1:03d}/digest.md. Read it and post "
                "again. Answer your colleagues by name.")
    else:
        heard = board.last_heard(root, plan, name, n - 1)
        text = ("Nobody else has posted since"
                + (f" round {heard}: board/round-{heard:03d}/digest.md." if heard
                   else " the room opened.")
                + " Post again. Anything you asked them is still outstanding, not declined.")
    missed = [r for r in range(first, n) if name not in board.acting(plan, r)]
    if missed and n > first and not cold and seat["visibility"] == "board":
        text += (f" You did not post in round{'s' if len(missed) > 1 else ''} "
                 f"{', '.join(str(r) for r in missed)}; those boards are under board/ and are "
                 "worth reading first.")
    made = board.deliverable(plan, n)
    words = phase.get("length", plan["post_length"])
    if made:
        text += (f" Write the work itself to outbox/{made}, as finished text and nothing else, "
                 f"about {words} words. Your post is your note to the room about it, about "
                 f"{plan['post_length']} words.")
    elif words != plan["post_length"]:
        text += f" About {words} words this time."
    instruction = (phase.get("instruction") or "").strip()
    if instruction:
        text += " " + instruction
    new = board.released(plan, name, n, since=1 if cold or n == first else n)
    if new:
        text += ("\n\nNew files for this turn, under materials/ in your working directory:\n\n"
                 + staging.listing(new))
        if staging.images(m["path"] for m in new):
            text += "\n\n" + harnesses.get(seat["harness"]).image_text()
    note = board.chair_note(root, n)
    if note:
        text += f"\n\nFrom the chair, to everyone acting this round:\n\n{note}"
    return text + "\n"


def _ask_prompt(root, start, n, *, cold, deliverable=None, task=False):
    """An ask's turn: the question, then each follow-up as the asker wrote it.

    A follow-up is the chair note `convene ask --to` filed for its round,
    delivered alone because the session already holds the conversation. A
    seat whose session could not be resumed gets the question again and
    reads the earlier exchange from the boards, where each digest carries
    the follow-up that opened its round beside the answer.
    """
    extra = (f"\nWrite the requested output file to outbox/{deliverable}. "
             "Your final message is a brief note describing what you produced.\n"
             if deliverable else "")
    if n == 1:
        go = ("Carry it out now and commit your work; your final message tells the asker "
              "what you did." if task else "Answer now.")
        return start + extra + f"\n{go}\n"
    note = board.chair_note(root, n)
    if not note:
        raise RuntimeError(f"round {n} of an ask has no follow-up on file; "
                           "`convene ask --to` files one before it plays the round")
    if cold:
        return (start + "\nThis conversation began earlier, but your session could not be "
                f"resumed. The exchange so far is under board/, the latest in "
                f"board/round-{n - 1:03d}/digest.md; read it, then answer the follow-up "
                f"below.\n\nThe follow-up:\n\n{note}\n" + extra)
    return f"A follow-up from the same asker:\n\n{note}\n" + extra


def release(root, plan, n):
    """Copy the files a phase opening in round `n` holds into its seats' workspaces."""
    for name in board.acting(plan, n):
        for at, index, materials in board.releases(plan, name, n):
            for item in materials if at == n else ():
                target = runs.seat_work(root, plan, name) / "materials" / item["path"]
                if not target.exists():
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(runs.held_files(root, plan, index) / item["path"], target)
            if at == n:
                event(root, round=n, seat=name, event="released",
                      files=[m["path"] for m in materials])


def expected_inputs(plan, seat, n):
    """The hashes of what a seat's `materials/` holds in round `n`."""
    return {**seat["input_hashes"],
            **{m["path"]: m["sha256"] for m in board.released(plan, seat["id"], n)}}


def materials_opened(root, plan, seat, n, transcripts, workspace_path):
    """Which materials the seat's tool calls opened by round `n`, and which not.

    Read over every turn so far, a quota-stopped attempt included, because
    the session remembers what it read then. Each turn is matched against
    the files it had: a glob of round one names nothing released later. A
    resumed session appends to one native file, so the marks taken before
    each launch say which rows are whose. A stream that cannot be read
    shows nothing.
    """
    harness, turns = harnesses.get(seat["harness"]), []
    for r in range(1, n + 1):
        record = Path(root) / "records" / seat["id"] / f"r{r:03d}"
        for turn in (*sorted((record / "attempts").glob("[0-9][0-9]")), record):
            if (turn / "events.jsonl").exists():
                marks = read(turn / "launch.json").get("session_marks") or []
                turns.append((r, turn, {m["path"]: m["size"] for m in marks}))
    native = dict.fromkeys([*(p for _, _, marks in turns for p in marks), *map(str, transcripts)])
    seen = set()
    for i, (r, turn, marks) in enumerate(turns):
        following = turns[i + 1][2] if i + 1 < len(turns) else {}
        last = i + 1 == len(turns)
        try:
            # A file no later launch marked is the last turn's, if it is this
            # session's at all.
            rows = [row for path in native if Path(path).exists() and (last or path in following)
                    for row in observe.native_rows(path, marks.get(path, 0), following.get(path))]
            files, commands = harness.file_access(turn, rows)
        except ValueError:
            continue
        had = [*seat["reads"], *(m["path"] for m in board.released(plan, seat["id"], r))]
        seen.update(staging.opened(had, files, commands, workspace_path))
    paths = [*seat["reads"], *(m["path"] for m in board.released(plan, seat["id"], n))]
    return {"opened": [p for p in paths if p in seen],
            "not_opened": [p for p in paths if p not in seen]}


def open_round(root, plan, n):
    """Put the previous digest inside every board seat's workspace, read-only.

    Blind seats are never shown a board; a seat that rests this round still
    receives it, because it will read it when it next acts.
    """
    if n == 1:
        return None
    source = Path(root) / "board" / "rounds" / f"r{n - 1:03d}" / "digest.md"
    if not source.exists():
        raise RuntimeError(f"round {n - 1} has not been promoted; nothing to show")
    for seat in plan["seats"]:
        if seat["visibility"] != "board":
            continue
        target = runs.seat_work(root, plan, seat["id"]) / "board" / f"round-{n - 1:03d}"
        target.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target / "digest.md")
    event(root, round=n, event="board-published", digest_sha256=digest(source))
    if seal.judge_of(plan) in board.acting(plan, n) and not seal.nothing_to_judge(root, plan, n):
        seal.stage_for_judge(root, plan, n)
    return source


def _promote(root, plan, n):
    """Publish round `n`, file a judge's post as the judgment it is, and land commits.

    Landing comes last, after the board is whole: a branch that refuses to
    move is reported on the round, never a reason to leave it unpublished.
    """
    published = board.promote(root, n)
    seal.file_judgment(root, plan, n)
    published["landed"] = landing.after_round(root, plan, n)
    return published


def _terminate(proc):
    for number in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(os.getpgid(proc.pid), number)
        except (ProcessLookupError, PermissionError):
            return
        try:
            proc.wait(timeout=20)
            return
        except subprocess.TimeoutExpired:
            continue


def run_seat(root, plan, seat, n, *, timeout=None):
    name = seat["id"]
    work = runs.seat_work(root, plan, name)
    state = read(state_path(root, name))
    if str(n) in state["rounds"]:
        return state["rounds"][str(n)]["status"]
    if hashes(work / "materials") != expected_inputs(plan, seat, n):
        raise RuntimeError(f"seat materials changed since prepare: {name}")
    if digest(work / "START.md") != seat["start_sha256"]:
        raise RuntimeError(f"standing assignment changed since prepare: {name}")
    resume = state.get("session_id")
    # A seat with no session at round > 1 had an earlier turn that produced
    # nothing at all. Refusing it for the rest of the run costs the seat;
    # so it opens a session now and joins in progress, and `status` reports
    # the round it joined so no reading mistakes a late arrival for an
    # independent opening position.
    first = next((r for r in range(1, n + 1) if name in board.acting(plan, r)), n)
    cold = n > first and not resume
    mode = "resume" if resume else "start"
    return launch(root, plan, seat, n, turn_prompt(root, plan, seat, n, cold=cold), mode, resume,
                  timeout=timeout, min_quota=seat.get("min_quota"))


def starting_point(plan, seat, work):
    """Where a seat whose context loads project instructions starts, or None.

    Claude reads CLAUDE.md from its working directory upward and Codex reads
    AGENTS.md from the git root down to it, so a seat that should follow the
    repository's conventions starts in the repository, and its harness finds
    them the way it always does.
    """
    if not harnesses.opened(seat, "instructions"):
        return None
    if seat["scope"] == "repo":
        return Path(plan["project_root"])
    if seat["scope"] == "clone":
        return Path(work) / workspace.REPO
    return None


def where_you_are(seat, place):
    """The paragraph that tells a seat started in the repository where its own files are."""
    here = ("the repository, read-only" if seat["scope"] == "repo"
            else "your own clone of the repository (the repo/ named below)")
    return (f"You start in {here}, at {place.cwd}, so its instruction files apply. Your own "
            f"directory is {place.workspace}: every materials/, outbox/ or board/ path below "
            f"is inside it, as in {place.workspace}/materials/.\n\n")


def _play(launched, payload, record, timeout, started):
    """Run the wrapped CLI to its end; returns (exit code, whether it timed out).

    ``started`` is called with the process once it runs.
    """
    with (record / "events.jsonl").open("xb") as out, (record / "stderr.log").open("xb") as err:
        try:
            proc = subprocess.Popen(launched.argv, stdin=subprocess.PIPE, stdout=out,
                                    stderr=err, cwd=launched.cwd, env=launched.env,
                                    start_new_session=True, pass_fds=launched.pass_fds)
        finally:
            launched.release()
        started(proc)
        try:
            proc.communicate(payload, timeout=timeout)
        except subprocess.TimeoutExpired:
            _terminate(proc)
            proc.communicate()
            return proc.returncode, True
    return proc.returncode, False


def launch(root, plan, seat, n, prompt, mode, session_id, *, timeout=None, min_quota=None):
    """Run one turn and bank what it produced, however it ended.

    ``min_quota`` holds the turn before it starts when the harness reads
    that little left, in the shape of a provider's own refusal.
    """
    root, name = Path(root), seat["id"]
    if mode not in ("start", "resume"):
        # A fork continues another session's history, so it must pin to the
        # version that session was served, which lives in the parent seat's
        # state, not this one's. Nothing forks through here yet; refusing
        # keeps the first caller from getting an unpinned seat by accident.
        raise ValueError(f"launch drives start and resume turns, not {mode!r}; a fork "
                         "must pin to its parent session's served model")
    harness = harnesses.get(seat["harness"])
    pinned = read(state_path(root, name)).get("model_served") if mode != "start" else None
    if pinned == seat["model"]:
        pinned = None  # the plan already names the exact version
    if pinned:
        # A family such as `opus` means whatever is newest when the CLI
        # runs; a resumed session must keep the version it began on, so a
        # release between rounds cannot switch the seat's model.
        seat = {**seat, "model_pinned": pinned}
    tier = isolation.get(seat["isolation"])
    work, seat_home = runs.seat_work(root, plan, name), runs.seat_home(root, plan, name)
    record = root / "records" / name / f"r{n:03d}"
    record.mkdir(parents=True, exist_ok=True)
    start_in = starting_point(plan, seat, work)
    place = tier.place(work, start_in)
    if place.outside():
        prompt = where_you_are(seat, place) + prompt
    write_text(record / "prompt.md", prompt)
    requested = session_id if mode != "start" else str(uuid.uuid4())
    released = [m["path"] for m in board.released(plan, name, n, since=1 if mode == "start" else n)]
    argv, payload = harness.command({**seat, "released": released}, mode, requested, prompt, place)
    withheld = workspace.withheld(seat, plan["project_root"])
    launched = tier.wrap(argv, harness=harness, seat_home=seat_home, workspace=work,
                         project_root=plan["project_root"],
                         repo_ro=seat["scope"] == "repo", start_in=start_in,
                         context=seat["context"], hide=withheld["named"] + withheld["ignored"])
    # Environment names a plan passes through on purpose, on every tier.
    launched.env.update({k: os.environ[k] for k in seat.get("env") or [] if k in os.environ})
    home = tier.home(harness, seat_home)
    marks = sessions.marks(harness.session_paths(home, session_id)) if session_id else []
    write(record / "launch.json", {
        "mode": mode, "session_requested": requested, "argv": argv,
        "wrapper": launched.argv[: len(launched.argv) - len(argv)],
        "cwd": launched.cwd, "environment": sorted(launched.env),
        "isolation": launched.attestation, "harness_home": str(home),
        "harness_version": harness.version(), "session_marks": marks,
    })
    event(root, round=n, seat=name, event="launching", mode=mode, tier=seat["isolation"])
    timed_out, code = False, None
    try:
        # Inside the try, so a refused seat still has its tier's staging
        # undone; before the clock, because no turn has started yet.
        checked = harness.preflight(seat, argv, launched, home)
        held = quota.below(checked.get("quota_left"), min_quota)
        started = time.time()
        if held:
            launched.release()
        else:
            code, timed_out = _play(launched, payload, record, timeout, lambda proc: event(
                root, round=n, seat=name, event="running", pid=proc.pid,
                process_identity=platform.process_identity(proc.pid)))
    finally:
        finish = getattr(tier, "finish", None)
        if finish:
            finish(harness, seat_home)
    seconds = round(time.time() - started, 2)
    event(root, round=n, seat=name, event="exited", code=code, seconds=seconds,
          timed_out=timed_out)
    try:
        if held:
            raise RuntimeError(held["detail"])
        got = harness.receipt(seat, record, home, expected_session=session_id)
        status, detail = "answered", None
    except (RuntimeError, ValueError, OSError, KeyError) as exc:
        got, status, detail = {}, "failed", str(exc)
    answer = got.pop("answer", "")
    if status == "answered":
        write_text(record / "answer.md", answer if answer.endswith("\n") else answer + "\n")
    compacted = observe.compaction(record / "events.jsonl")
    for path in got.get("native_transcripts", []):
        compacted += observe.compaction(Path(path))
    stop = (held or harness.classify_stop(record)) if status == "failed" else None
    if stop:
        status = "quota"
        # The quota, not the receipt it cut short, ended the turn. Its own
        # words are kept as the error because some providers name the reset
        # only there ("try again at 4:05 PM"), with no time to record.
        if stop.get("detail"):
            detail = "provider quota: " + stop["detail"]
    intact = hashes(work / "materials") == expected_inputs(plan, seat, n)
    warnings = []
    if compacted:
        warnings.append("compaction observed: the seat's context was rewritten mid-turn")
    if launched.attestation.get("advisory"):
        warnings.append("isolation is advisory (private-home): the seat could open any absolute "
                        "path, so its scope rested on it not looking")
    if launched.attestation.get("tier") == "none" and not seat.get("trusted"):
        # A trusted seat ran here because the caller said so, which `access`
        # records; anywhere else no isolation is news about the answer.
        warnings.append("no isolation: the seat ran in the operator's own harness home")
    if seat["visibility"] == "sealed" and not launched.attestation.get("enforced"):
        # Only the jail keeps the run directory out of reach; anywhere else
        # the judge's blindness rests on it not looking.
        warnings.append("judging is advisory: nothing stopped the judge from opening the run "
                        "directory, where the key sits beside the letters")
    materials = None
    if status == "answered" and (seat["reads"] or board.released(plan, name, n)):
        materials = materials_opened(root, plan, seat, n, got.get("native_transcripts", []),
                                     place.workspace)
        # Only a phase's own files are worth a warning: a panel seat may
        # answer from the repository without the staged log.
        this_phase = [m["path"] for m in board.releases(plan, name, n)[-1][2]] \
            if board.phase_for(plan, n).get("materials") else []
        skipped = [p for p in this_phase if p in materials["not_opened"]]
        if skipped:
            warnings.append("answered without opening files released for this phase, as far as "
                            f"its tool calls show: {', '.join(skipped)}")
    later = board.released(plan, name, sum(p["rounds"] for p in plan["phases"]), since=n + 1)
    if later and not launched.attestation.get("enforced"):
        warnings.append("staged reading is advisory: nothing stopped the seat from opening the "
                        "files held back for its later rounds")
    if min_quota is not None and not checked.get("quota_left"):
        warnings.append(f"min_quota not checked: {seat['harness']} gave no reading of the quota "
                        "left before the turn")
    if not intact:
        warnings.append("the seat's materials changed during the turn")
    hidden = [str(p.relative_to(plan["project_root"])) for p in withheld["named"]]
    if ".git" not in hidden:
        committed = [p for p in hidden if workspace.tracked(plan["project_root"], p)]
        if committed:
            warnings.append(f"hidden but committed: {', '.join(committed)}; the files were empty "
                            "to the seat, and git history still held them (hide .git as well to "
                            "withhold it)")
    warnings += got.pop("warnings", []) + checked.pop("warnings", [])
    # What the plan gave the seat beyond the defaults. These are the caller's
    # choices, recorded as facts; they are not warnings.
    bus = launched.attestation.get("session_bus")
    access = {key: value for key, value in (
        ("web", "closed" if seat.get("web") is False else None),
        ("images", seat.get("images") or None),
        ("args", seat.get("args")), ("env", seat.get("env")),
        ("trusted", "ran on the host as you: your home, logins and files"
         if seat.get("trusted") else None),
        ("dirs", seat.get("dirs")),
        ("hidden", {"paths": hidden, "ignored": len(withheld["ignored"])}
         if hidden or withheld["ignored"] else None),
        ("context_widened", seat.get("context_widened")),
        ("session_bus", bus["names"] if bus else None),
        ("mcp_servers", checked.get("mcp_servers")),
        ("tools_widened", seat.get("tools_relaxed"))) if value}
    write(record / "receipt.json", {
        **got, **checked, "status": status, "exit_code": code, "seconds": seconds,
        "timed_out": timed_out,
        "error": detail, "isolation": launched.attestation, "compaction_markers": compacted,
        "compaction_observed": bool(compacted), "quota_stop": stop["phase"] if stop else None,
        "quota_scope": stop.get("scope") if stop else None, "quota_held": held,
        "quota_resets_at": stop.get("resets_at") if stop else None,
        "inputs_intact": intact, "materials": materials, "context": seat["context"], "warnings": warnings,
        "access": access,
        **({"model_pinned": pinned} if pinned else {}),
    })
    if compacted:
        event(root, round=n, seat=name, event="compacted", markers=len(compacted))
    state = read(state_path(root, name))
    if got.get("session_id"):
        state["session_id"] = got["session_id"]
    elif stop and stop.get("session_id") and stop["phase"] == "interrupted":
        state["session_id"] = stop["session_id"]
    # The version a session began on is recorded from its first turn that
    # shows one, answered or not. A turn a quota cut partway has already
    # written that model's reasoning into the session, and its continuation
    # must resume on the same version rather than on whatever the family
    # alias means by then. A served id that does not match the seat's model
    # is not adopted: pinning to it would enshrine the mismatch.
    served = got.get("model") or harness.served_model(record)
    if (served and state.get("session_id") and not state.get("model_served")
            and harnesses.model_matches(seat["model"], served)):
        state["model_served"] = served
    state["rounds"][str(n)] = {"status": status, "seconds": seconds, "error": detail,
                               **({"quota_stop": stop["phase"], "quota_scope": stop.get("scope")}
                                  if stop else {})}
    state["status"] = status
    write(state_path(root, name), state)
    event(root, round=n, seat=name, event="collected", status=status, error=detail)
    return status


ATTEMPT_FILES = ("events.jsonl", "stderr.log", "prompt.md", "launch.json", "receipt.json")


def continue_seat(root, n, name, *, timeout=None):
    """Take one seat's turn again after a provider limit stopped it.

    Refused: nothing ran, so the native session is rewound to the mark taken
    before submission and the identical prompt is delivered again. With no
    session yet, it is simply launched again. A turn `min_quota` held is the
    same case, and is not measured against the floor a second time: asking
    for it now is the operator's decision to spend. Interrupted: the session holds
    the reasoning, so it is resumed with a task-free continuation note. Any
    other failure is refused here: a crash or a timeout looks identical at
    the command line, and re-running one can duplicate work that happened.
    """
    root, plan = runs.load(root)
    seat = seat_named(plan, name)
    runs.require_environment(root, plan)
    # The run lock, as `run` and `promote` take it: a held round is not
    # playing, so it is free, and holding it keeps a second continue, a
    # promote that would file the seat as absent mid-retry, and a run that
    # would launch the same turn again all out until this one is done.
    try:
        with lock(root / "run.lock"):
            return _continue_seat(root, plan, seat, n, name, timeout=timeout)
    except RuntimeError as exc:
        if "another operator owns" in str(exc):
            raise RuntimeError(f"{plan['name']} is busy: a round, a promote or another "
                               "continue holds it; retry once that finishes") from exc
        raise


def _continue_seat(root, plan, seat, n, name, *, timeout=None):
    record = root / "records" / name / f"r{n:03d}"
    state = read(state_path(root, name))
    attempt = state.get("rounds", {}).get(str(n))
    if not attempt:
        raise ValueError(f"{name} has no round {n} to continue")
    if attempt["status"] == "answered":
        raise ValueError(f"{name} already answered round {n}")
    if board.post_path(root, name, n).exists():
        raise RuntimeError(f"round {n} is already published for {name}")
    if n in board.published_rounds(root):
        raise RuntimeError(f"round {n} is published without {name}, so its board is fixed; a "
                           "retaken turn could never join it. Play the next round instead")
    harness = harnesses.get(seat["harness"])
    receipt = read(record / "receipt.json") if (record / "receipt.json").exists() else {}
    stop = receipt.get("quota_held") or harness.classify_stop(record)
    if not stop:
        raise RuntimeError(f"{name} does not carry a provider quota stop in round {n}; "
                           "diagnose the failure rather than taking the turn again")
    launch_record = read(record / "launch.json")
    resume = quota.resumable_session(stop)
    if resume:
        prompt, mode, session = quota.continuation(), "resume", resume
    else:
        sessions.rewind(launch_record.get("session_marks") or [])
        prompt = (record / "prompt.md").read_text(encoding="utf-8")
        session = state.get("session_id")
        mode = "resume" if session else "start"
    number = len(list((record / "attempts").glob("[0-9][0-9]"))) + 1
    folder = record / "attempts" / f"{number:02d}"
    folder.mkdir(parents=True)
    for item in ATTEMPT_FILES:
        if (record / item).exists():
            shutil.move(str(record / item), str(folder / item))
    del state["rounds"][str(n)]
    state.setdefault("attempts", []).append({"round": n, "attempt": number,
                                             "quota_stop": stop["phase"],
                                             "quota_scope": stop.get("scope"), "resumed": resume})
    write(state_path(root, name), state)
    event(root, round=n, seat=name, event="continuing", quota_stop=stop["phase"],
          resumed=resume, attempt=number)
    return launch(root, plan, seat, n, prompt, mode, session, timeout=timeout)


def run_round(root, n, *, jobs=None, timeout=None):
    root, plan = runs.load(root)
    with lock(root / "run.lock"):
        allowed = board.budget(root, plan)
        if n < 1 or n > allowed:
            raise ValueError(f"round must be 1..{allowed}; `convene extend` raises the budget")
        if n in board.published_rounds(root):
            raise ValueError(f"round {n} is already published")
        if n > 1 and (n - 1) not in board.published_rounds(root):
            raise ValueError(f"round {n - 1} is not published yet")
        # Before open_round, which would recreate the board folders of a
        # workspace that is gone and leave it looking present.
        runs.require_environment(root, plan)
        # A note written by hand into chair/ reaches every seat acting this
        # round; one naming a host file the jail hides costs every turn.
        note = board.chair_note(root, n)
        if note:
            hostpaths.refuse(note, [s for s in plan["seats"] if s["id"] in board.acting(plan, n)],
                             plan["project_root"], lambda s: plan["materials"] + s["materials"]
                             + board.released(plan, s["id"], n),
                             f"chair note for round {n} (chair/r{n:03d}.md)")
        jobs = jobs or plan.get("jobs") or 1
        # Concurrency is capped per harness, not only overall: seats sharing
        # one account meet the same quota wall together, while seats on
        # different harnesses are independent and should not wait for it.
        per_harness = plan.get("per_harness") or 1
        # Built before any worker starts: created lazily inside the workers,
        # two seats of one harness could each make a gate of their own.
        gates = {s["harness"]: threading.Semaphore(max(1, per_harness)) for s in plan["seats"]}
        # `jobs` caps the whole round. Taken after the harness gate, always in
        # that order, so no seat holds the round's slot while it waits on its
        # harness. Prepare's default sums each harness's cap, so this binds
        # only when a plan or `--jobs` asks for fewer.
        overall = threading.Semaphore(max(1, jobs))
        event(root, round=n, event="round-opened", jobs=jobs, per_harness=per_harness)
        release(root, plan, n)
        open_round(root, plan, n)
        speaking = board.acting(plan, n)
        if seal.nothing_to_judge(root, plan, n):
            # Every attempt failed, so the judge has no letters; it rests and
            # the round records it as absent, as a judge that failed would be.
            judge = seal.judge_of(plan)
            speaking = [s for s in speaking if s != judge]
            event(root, round=n, seat=judge, event="nothing-to-judge",
                  judged=seal.judged_round(plan, n))
        for seat in plan["seats"]:
            if seat["id"] not in speaking:
                event(root, round=n, seat=seat["id"], event="resting")
        results = {}

        def task(seat):
            try:
                with gates[seat["harness"]], overall:
                    return seat["id"], run_seat(root, plan, seat, n, timeout=timeout)
            except (RuntimeError, ValueError, OSError, subprocess.SubprocessError) as exc:
                event(root, round=n, seat=seat["id"], event="stopped", error=str(exc))
                return seat["id"], f"stopped: {exc}"

        # One worker per speaking seat, because a seat waiting on its harness
        # gate holds its thread. Sizing the pool by `jobs` lets the seats
        # submitted first fill it and block, leaving a seat of another
        # harness queued behind a gate it never contends for. The gates are
        # what limit concurrency; the pool only has to not get in their way.
        acting = [s for s in plan["seats"] if s["id"] in speaking]
        with ThreadPoolExecutor(max_workers=max(1, len(acting))) as pool:
            futures = [pool.submit(task, s) for s in acting]
            for future in futures:
                name, outcome = future.result()
                results[name] = outcome
        held = sorted(k for k, v in results.items() if v == "quota")
        if held:
            event(root, round=n, event="round-held", waiting_on=held)
            results["_board"] = {"held": held}
            return results
        results["_board"] = _promote(root, plan, n)
    return results


def run(root, *, rounds=None, jobs=None, timeout=None):
    """Play rounds until the budget runs out, the room converges, or a hold.

    A run that declared phases is not asked whether it has converged: its
    schedule says how long it runs, and the stop rule cannot tell a room
    that has exhausted the question from a critique phase whose revision
    comes next. The signal is still measured and recorded every round.
    """
    root, plan = runs.load(root)
    played = []
    while True:
        allowed = board.budget(root, plan)
        ceiling = allowed if rounds is None else min(rounds, allowed)
        number = len(board.published_rounds(root)) + 1
        if number > ceiling:
            return played, "done" if number > allowed else "round limit reached"
        outcome = run_round(root, number, jobs=jobs, timeout=timeout)
        played.append((number, outcome))
        if outcome["_board"].get("held"):
            return played, "held on " + ", ".join(outcome["_board"]["held"])
        signal = outcome["_board"]["convergence"]
        if signal["converged"] and len(plan["phases"]) == 1 and not plan["phases"][0].get("seats"):
            return played, f"converged on {signal['reason']}"


def promote_held(root, n):
    """Close a round every seat has now answered or been given up on."""
    root, plan = runs.load(root)
    with lock(root / "run.lock"):
        if n in board.published_rounds(root):
            raise ValueError(f"round {n} is already published")
        runs.require_environment(root, plan)
        waiting = [s["id"] for s in plan["seats"] if s["id"] in board.acting(plan, n)
                   and read(state_path(root, s["id"])).get("rounds", {}).get(str(n), {}).get("status") == "quota"]
        if waiting:
            raise RuntimeError(f"round {n} is still held on {', '.join(waiting)}; continue them "
                               "first, or accept their absence with --absent")
        return _promote(root, plan, n)


def promote_absent(root, n):
    """Publish a held round with the stopped seats recorded as absent."""
    root, plan = runs.load(root)
    with lock(root / "run.lock"):
        if n in board.published_rounds(root):
            raise ValueError(f"round {n} is already published")
        runs.require_environment(root, plan)
        for seat in plan["seats"]:
            state = read(state_path(root, seat["id"]))
            turn = state.get("rounds", {}).get(str(n))
            if turn and turn["status"] == "quota":
                turn["status"] = "given-up"
                state["status"] = "given-up"
                write(state_path(root, seat["id"]), state)
                event(root, round=n, seat=seat["id"], event="given-up")
        return _promote(root, plan, n)


def _spans(numbers):
    """[1, 2, 3, 5] -> "1-3, 5", because a Python list repr is not a notation."""
    spans = []
    for n in sorted(numbers):
        if spans and n == spans[-1][1] + 1:
            spans[-1][1] = n
        else:
            spans.append([n, n])
    return ", ".join(str(a) if a == b else f"{a}-{b}" for a, b in spans)


def _unfinished(root, plan, *, published, budget, held, withheld, converged):
    """Why the run still needs its environment, or None once it does not.

    A run is finished exactly where `run` leaves it: no round held on a
    seat's session, no judge seat yet to rule, and no round left to play
    unless the room converged. Going on past that, by playing past
    convergence or extending the budget, is the operator's call, and so is
    pruning first. Reading a round sealed needs only the records.
    """
    if held:
        waiting = ", ".join(held[0].get("waiting_on") or []) or "a seat"
        return f"round {held[0].get('round')} is held on {waiting}"
    # Read once: `withheld` was computed earlier, and an unseal in between
    # can empty the list.
    pending = seal.pending(root, plan) if withheld else []
    if pending:
        n = pending[-1]
        rules = seal.judge_round(root, plan, n)
        if rules and rules not in published:
            return f"the judge {seal.judge_of(plan)} has yet to rule on round {n}"
    if len(published) < budget and not converged:
        return f"{len(published)} of {budget} rounds are published"
    return None


def next_step(root, plan, *, published, budget, held, withheld, converged, gone=None):
    """The one command to type next.

    Every other verb ends by naming the verb that follows it; status read
    the state and stopped, so a prepared run and a finished one ended the
    same way and neither told the operator what to do. The branches mirror
    `run`'s stop rule and `seal.guard`'s wording, so a reader is never sent
    to a command the engine would refuse. `gone`, when set, says why the
    environment no longer exists; then no seat takes a turn and no round is
    promoted, and only reading the board is left.
    """
    name = plan["name"]
    ended = (f"convene board {name}, then convene export {name} DIR; no seat can take "
             f"another turn, because the run's environment is gone ({gone})")
    if held and gone:
        return ended
    if held:
        waiting = held[0].get("waiting_on") or []
        first = waiting[0] if waiting else "SEAT"
        more = f" (and {len(waiting) - 1} more)" if len(waiting) > 1 else ""
        return (f"convene continue {name} {first}{more} once the window resets, "
                f"then convene promote {name} {held[0].get('round')}")
    pending = seal.pending(root, plan) if withheld else []
    if pending:
        n = pending[-1]
        rules = seal.judge_round(root, plan, n)
        # Without an environment the judge seat cannot rule, and the round is
        # read sealed by hand like any other.
        if rules and rules not in published and not gone:
            # A judge seat rules before anybody reads the letters, so the
            # next step is its round, not `seal`.
            return f"convene run {name}; the judge {seal.judge_of(plan)} reads round {n} sealed next"
        judgment = Path(root) / "sealed" / f"r{n:03d}" / seal.JUDGMENT
        if judgment.exists():
            by = seal.judged_by(root, plan, n)["seat"]
            return f"convene unseal {name}; the judgment by {by} is on file at {judgment}"
        if not seal.is_sealed(root, n):
            return f"convene seal {name}"
        return (f"read {root}/sealed/r{n:03d}/, write its {seal.JUDGMENT}, "
                f"then convene unseal {name}")
    if len(published) < budget and gone:
        return ended
    if len(published) < budget and not converged:
        return f"convene run {name}"
    if plan["kind"] == "ask":
        # Finished is where an ask waits: the conversation goes on only when
        # the asker sends another message, as with a subagent.
        return (f"convene ask --to {name} \"FOLLOW-UP\" continues the conversation; "
                f"convene board {name} shows it whole")
    if converged and len(published) < budget:
        # `run` would play one more round and stop again if the signal holds,
        # so say both halves: the room thinks it is done, and going past
        # that is the operator's call, usually made by extending the budget.
        return (f"convene board {name}, then convene export {name} DIR; the run "
                f"converged, and convene run {name} plays past it")
    return f"convene board {name}, then convene export {name} DIR"


def status(root, *, reveal=False):
    """A read-only view, safe while a run is in progress.

    For a fanout, trail rows that carry a seat are always left out of
    `last_events`, because a seat beside its post's hash is the key;
    ``reveal`` keeps them, and its caller records the look.
    """
    root, plan = runs.load(root, verify=False)
    withheld = seal.withheld(root, plan)
    masked = seal.masked(root, plan)
    budget = board.budget(root, plan)
    digests = {n: read(root / "board" / "rounds" / f"r{n:03d}" / "digest.json")
               for n in board.published_rounds(root)}
    seats = {}
    for seat in plan["seats"]:
        state = read(state_path(root, seat["id"]))
        receipts = {}
        for path in sorted((root / "records" / seat["id"]).glob("r[0-9][0-9][0-9]/receipt.json")):
            got = read(path)
            n = int(path.parent.name[1:])
            receipts[n] = {
                k: got.get(k) for k in ("status", "model", "requested_model", "seconds",
                                        "tool_calls", "warnings", "access", "error",
                                        "quota_stop", "quota_resets_at",
                                        "compaction_observed", "materials")}
            receipts[n]["tier"] = (got.get("isolation") or {}).get("tier")
            if n in masked:
                # Seconds and tool counts are near-unique per seat: printed
                # beside the seat id they are the identity key by arithmetic.
                receipts[n]["seconds"] = receipts[n]["tool_calls"] = "withheld"
                receipts[n]["materials"] = None
            elif seat["id"] in digests.get(n, {}).get("unmade", []):
                # Left out while withheld: the letter without its file would
                # name its seat.
                receipts[n]["unmade"] = digests[n]["deliverable"]
        answered = sorted(int(r) for r, v in state.get("rounds", {}).items()
                          if v.get("status") == "answered")
        # The rounds this seat speaks in. It listens through the others, so
        # they are not turns it owes, and counting them would report a
        # phase seat as permanently behind. Read over the budget rather than
        # the declared count so an extended run counts its own rounds.
        acting = [n for n in range(1, budget + 1) if seat["id"] in board.acting(plan, n)]
        seats[seat["id"]] = {
            "label": board.label(seat), "harness": seat["harness"], "model": seat["model"],
            "model_requested": seat.get("model_requested"),
            "effort": seat["effort"], "tools": seat["tools"], "isolation": seat["isolation"],
            "scope": seat["scope"], "context": seat["context"],
            "trusted": bool(seat.get("trusted")),
            "status": state.get("status"),
            "session_id": state.get("session_id"), "receipts": receipts,
            "attempts": state.get("attempts", []), "acting_rounds": acting,
            # A seat whose first answered round is not the first round it was
            # expected in heard the room before it spoke.
            "joined_late": answered[0] if answered and answered[0] != (acting[0] if acting else 1)
            else None,
        }
    rows = trail(root)
    published = board.published_rounds(root)
    convergence = [read(root / "board" / "rounds" / f"r{n:03d}" / "convergence.json")
                   for n in published if (root / "board" / "rounds" / f"r{n:03d}" / "convergence.json").exists()]
    signals = [{k: c[k] for k in ("round", "novelty", "closing", "converged", "reason")}
               for c in convergence]
    spoken = sorted(int(p.stem[1:]) for p in (root / "chair").glob("r[0-9][0-9][0-9].md"))
    held = [r for r in rows if r.get("event") == "round-held"]
    still_held = held[-1:] if held and held[-1].get("round") not in published else []
    # A phased run is not asked whether it converged, so its measured signal
    # must not be allowed to end the run early here either. Only the latest
    # round counts, as it does for `run`: a room that converged at round five
    # and was extended and played past it has not converged at round seven
    # unless its latest signal says so again.
    unphased = len(plan["phases"]) == 1 and not plan["phases"][0].get("seats")
    converged = unphased and bool(signals) and signals[-1]["converged"]
    # A letter that names its author is a fact about how the round may be
    # read, so it counts with the seats' warnings and is printed with them.
    naming = [f"round {m}: {line}" for m in seal.sealed_rounds(root)
              for line in seal.naming_warnings(seal.naming_leads(root, m))]
    naming += [seal.reveal_warning(row) for row in seal.revealed(root)]
    naming += [f"round {m}: no attempt posted, so there is nothing to judge; prepare the "
               "run again to retry" for m in seal.empty_rounds(root, plan)]
    if seal.blind(plan) and not reveal:
        # Raw rows pair a seat with its post's hash and its files, which is
        # the key. Decided by kind, not by what is withheld at this instant:
        # a round's `promoted` rows land before it is published, when nothing
        # is withheld yet. `status --json --reveal` keeps them and records it.
        rows = [row for row in rows if "seat" not in row]
    warned = len(naming) + sum(len(got.get("warnings") or [])
                               for one in seats.values() for got in one["receipts"].values())
    gone = runs.environment_gone(root, plan)
    return {"run": str(root), "name": plan["name"], "title": plan["title"], "kind": plan["kind"],
            "environment": {"path": str(runs.environment(root, plan)), "gone": gone},
            "sealed": seal.sealed_rounds(root), "withheld": withheld, "naming": naming,
            "rounds": budget, "declared_rounds": plan["rounds"],
            "phases": plan["phases"], "published_rounds": published, "held": still_held,
            "convergence": signals, "converged": converged, "warnings": warned,
            "chair": {"delivered": [r for r in spoken if r in published],
                      "queued": [r for r in spoken if r not in published]},
            "seats": seats, "last_events": rows[-8:],
            "unfinished": _unfinished(root, plan, published=published, budget=budget,
                                      held=still_held, withheld=withheld, converged=converged),
            "next": next_step(root, plan, published=published, budget=budget, held=still_held,
                              withheld=withheld, converged=converged, gone=gone)}


def _turn_line(n, got):
    """One round's receipt, leaving absent fields out rather than printing them.

    A missing tool count used to render as the Python `None` and a withheld
    duration as `withhelds`, and both appear exactly when a turn failed or a
    round is blind, which is the worst moment to hand the reader a repr.
    """
    bits = [got.get("status") or "unknown"]
    if got.get("unmade"):
        bits.append(f"{got['unmade']} NOT MADE")
    if got.get("model"):
        bits.append(f"served {got['model']}")
    seconds = got.get("seconds")
    if seconds == "withheld":
        bits.append("duration withheld")
    elif seconds is not None:
        bits.append(f"{seconds:.1f}s")
    calls = got.get("tool_calls")
    if calls == "withheld":
        bits.append("tool calls withheld")
    elif calls is not None:
        bits.append(f"{calls} tool calls")
    if got.get("materials"):
        bits.append(opened_text(got["materials"]))
    if got.get("tier"):
        bits.append(f"tier {got['tier']}")
    return f"    r{n:03d}: " + ", ".join(bits)


def opened_text(materials):
    count = len(materials["opened"])
    return f"opened {count} of {count + len(materials['not_opened'])} materials"


def _seat_line(name, seat):
    """A seat's record across the run, not just how its last turn ended.

    The seat state file keeps one `status`, overwritten every turn, so a
    seat that answered three rounds and failed the fourth used to read
    `status=failed`, which looks like a verdict on the seat.
    """
    receipts = seat["receipts"]
    expected = len(seat["acting_rounds"]) or len(receipts)
    done = sum(1 for got in receipts.values() if got.get("status") == "answered")
    trouble = [f"r{n:03d} {got.get('status')}" if got.get("status") != "answered"
               else f"r{n:03d} without {got['unmade']}"
               for n, got in sorted(receipts.items())
               if got.get("status") != "answered" or got.get("unmade")]
    if not receipts:
        summary = f"not started, {expected} round" + ("" if expected == 1 else "s") + " to speak in"
    else:
        summary = f"answered {done} of {expected} round" + ("" if expected == 1 else "s")
        if trouble:
            summary += ", " + ", ".join(trouble)
    if seat.get("joined_late"):
        summary += f", JOINED LATE in round {seat['joined_late']}"
    return f"- {name} ({seat['label']}): {summary}"


def _resets_at(data, n, waiting):
    """The soonest quota reset among the seats holding round `n` open."""
    times = sorted({t for s in waiting
                    for t in [data["seats"].get(s, {}).get("receipts", {})
                              .get(n, {}).get("quota_resets_at")] if t})
    return times[0] if times else None


def render_status(data):
    published, budget = data["published_rounds"], data["rounds"]
    rounds = f"  rounds: {len(published)} of {budget} published"
    if published:
        rounds += f" ({_spans(published)})"
    if budget != data["declared_rounds"]:
        rounds += f"; budget raised from the {data['declared_rounds']} declared"
    lines = [f"{data['title']}  [{data['kind']}, {data['name']}]", f"  {data['run']}"]
    environment = data["environment"]
    if environment["gone"]:
        lines.append(f"  environment: gone ({environment['gone']})")
    elif environment["path"] != data["run"]:
        lines.append(f"  environment: {environment['path']}")
    lines.append(rounds)
    if len(data["phases"]) > 1 or data["phases"][0].get("seats"):
        lines.append("  phases: " + ", ".join(f"{p['name']} x{p['rounds']}"
                                              + (f" [{', '.join(p['seats'])}]" if p.get("seats") else "")
                                              for p in data["phases"]))
    if len(data["convergence"]) > 1:
        # Novelty is the room's own stop rule. Printing it only once it has
        # fired hides the approach, which is the part worth watching. A lone
        # round is left out: with nothing to differ from it is always 100%.
        measured = ", ".join(f"r{s['round']:03d} {s['novelty'] or 0:.0f}%"
                             for s in data["convergence"])
        fired = next((f"  (converged at round {s['round']} on {s['reason']})"
                      for s in data["convergence"] if s["converged"]), "")
        lines.append(f"  novelty: {measured}{fired}")
    if data["warnings"]:
        lines.append(f"  warnings: {data['warnings']} (marked ! below)")
    if data["held"]:
        waiting = data["held"][0].get("waiting_on", [])
        number = data["held"][0].get("round")
        when = _resets_at(data, number, waiting)
        lines.append(f"  HELD: round {number} waiting on {', '.join(waiting)} "
                     f"(provider quota{f'; resets {when}' if when else ''})")
    if data["withheld"]:
        lines.append(f"  blind: round {_spans(data['withheld'])} is read sealed; "
                     + ("sealed so far: " + ", ".join(f"r{n:03d}" for n in data["sealed"])
                        if data["sealed"] else "no drafts lettered yet"))
    lines += [f"  ! {line}" for line in data.get("naming") or []]
    if data["chair"]["queued"]:
        lines.append("  chair note queued for round " + ", ".join(str(r) for r in data["chair"]["queued"]))
    for name, seat in data["seats"].items():
        lines.append(_seat_line(name, seat))
        lines.append(f"    {seat['harness']}/{harnesses.model_text(seat)} effort={seat['effort']} "
                     f"context={seat['context']} tools={seat['tools']} "
                     f"isolation={seat['isolation']}{' (trusted)' if seat.get('trusted') else ''} "
                     f"scope={seat['scope']}")
        for n, got in sorted(seat["receipts"].items()):
            lines.append(_turn_line(n, got))
            if got.get("error"):
                lines.append(f"      error: {got['error'][:200]}")
            if got.get("access"):
                lines.append(f"      gave: {access_text(got['access'])}")
            for warning in got.get("warnings") or []:
                lines.append(f"      ! {warning}")
    lines.append(f"next: {data['next']}")
    return "\n".join(lines)


def access_text(access):
    """The caller's choices beyond the defaults, as one line of facts."""
    parts = []
    if access.get("web") == "closed":
        parts.append("web closed")
    if access.get("images"):
        parts.append("images")
    if access.get("args"):
        parts.append("args " + " ".join(access["args"]))
    if access.get("env"):
        parts.append("env " + ", ".join(access["env"]))
    if access.get("mcp_servers"):
        parts.append("MCP servers " + ", ".join(f"{name} ({count} tools)" for name, count
                                                in sorted(access["mcp_servers"].items())))
    if access.get("trusted"):
        parts.append("trusted, " + access["trusted"])
    if access.get("dirs"):
        parts.append("dirs " + ", ".join(access["dirs"]))
    if access.get("hidden"):
        paths, count = access["hidden"]["paths"], access["hidden"]["ignored"]
        parts.append("the repository without " + ", ".join(
            paths + ([f"{count} git-ignored path{'s' if count != 1 else ''}"] if count else [])))
    if access.get("context_widened"):
        widened = access["context_widened"]
        parts.append(f"context {widened['used']} for {widened['requested']} ({widened['why']})")
    if access.get("session_bus"):
        parts.append("session bus for " + ", ".join(access["session_bus"]))
    if access.get("tools_widened"):
        widened = access["tools_widened"]
        parts.append(f"tools {widened['used']} for {widened['requested']} ({widened['why']})")
    return "; ".join(parts)


def usage(root):
    root, plan = runs.load(root, verify=False)
    out = []
    for seat in plan["seats"]:
        harness = harnesses.get(seat["harness"])
        totals = {k: 0 for k in ("input", "output", "reasoning", "cache_read")}
        cost, priced, turns = 0.0, 0, 0
        for path in sorted((root / "records" / seat["id"]).glob("r[0-9][0-9][0-9]/receipt.json")):
            counted = harness.usage_totals(read(path).get("usage"))
            if not counted:
                continue
            turns += 1
            for key in totals:
                totals[key] += counted[key]
            if counted["cost_usd"] is not None:
                cost, priced = cost + counted["cost_usd"], priced + 1
        # The versions that answered, as every other attributed view names them.
        served = sorted({read(p).get("model") for p in (root / "records" / seat["id"]).glob(
            "r[0-9][0-9][0-9]/receipt.json")} - {None})
        out.append({"seat": seat["id"], "harness": seat["harness"],
                    "model": ", ".join(served) or seat["model"], "requested_model": seat["model"],
                    "turns": turns, **totals, "cost_usd": cost if priced else None})
    return out


def prune(root, *, force=False):
    """Remove the run's environment, keeping every record.

    The environment is each seat's workspace, repository and private home.
    A private home is the harness's own state, bound over the real one so a
    seat cannot reach the operator's; it is large and nothing else collects
    it. A seat's repository is a clone of the operator's, and its work is
    already captured as changes.patch. None of it is evidence: the receipts
    and the board already hold what was read from it, and a material is
    named in the plan by its path and hash. A seat still running is never
    pruned; a machine that cannot say whether one is running keeps
    everything unless forced.

    An unfinished run is refused unless forced: a held round's seat resumes
    its session from its home, and unplayed rounds need every seat's. The
    trail records a forced prune and what the run was still waiting for.

    A run prepared before environments moved to the cache keeps its
    workspaces inside the run directory, so only its repositories and homes
    go.
    """
    root, plan = runs.load(root)
    live = []
    for row in trail(root):
        if row.get("event") == "running" and row.get("pid"):
            try:
                identity = platform.process_identity(row["pid"])
            except RuntimeError as exc:
                if not force:
                    raise RuntimeError(f"{exc}; pass --force after checking by hand") from exc
                identity = None
            if identity is not None and identity == row.get("process_identity"):
                live.append((row.get("seat"), row["pid"]))
    if live:
        raise RuntimeError("seats still running: " + ", ".join(f"{s} (pid {p})" for s, p in live))
    why = None if runs.environment_gone(root, plan) else unfinished(root)
    if why and not force:
        raise RuntimeError(
            f"run {plan['name']} is not finished: {why}. Pruning removes the sessions and "
            f"workspaces it needs to go on; convene status {plan['name']} says what is next, "
            "and --force prunes it anyway")
    removed = []
    for path in runs.removable(root, plan):
        if workspace.is_linked(path):
            # A linked worktree from a run prepared before seats got clones:
            # removed through git, so the operator's repository forgets it.
            workspace.remove(plan["project_root"], path)
        else:
            shutil.rmtree(path)
        removed.append(str(path))
    event(root, event="pruned", removed=removed, **({"unfinished": why} if why else {}))
    return removed


def unfinished(root):
    """Why the run still needs its environment, or None once it does not."""
    return status(root)["unfinished"]


def footprint(root):
    """What a run's environment holds on disk, and whether it may go.

    `bytes` counts what `prune` would remove. A run that cannot be read is
    reported with its error rather than hiding the rest of the listing.
    """
    try:
        root, plan = runs.load(root, verify=False)
        gone = runs.environment_gone(root, plan)
        return {"name": plan["name"], "run": str(root),
                "environment": str(runs.environment(root, plan)), "gone": gone,
                "bytes": runs.disk_usage(runs.removable(root, plan)),
                "unfinished": None if gone else unfinished(root)}
    except (ValueError, RuntimeError, OSError, KeyError) as exc:
        return {"name": Path(root).name, "run": str(root), "error": str(exc)}


def prune_finished(project, env=None):
    """Prune every finished run of a project, one report row per run touched.

    A run with nothing left to remove is passed over. An unfinished run is
    kept and says why; one that refuses, a seat still running or a plan that
    no longer verifies, is kept with its error. No run's refusal stops the
    rest.
    """
    report = []
    for root in runs.listing(project, env):
        row = footprint(root)
        if row.get("error"):
            report.append({**row, "kept": row["error"], "failed": True})
        elif row["bytes"] and row["unfinished"]:
            report.append({**row, "kept": f"unfinished: {row['unfinished']}"})
        elif row["bytes"]:
            try:
                report.append({**row, "removed": prune(root)})
            except (ValueError, RuntimeError, OSError) as exc:
                report.append({**row, "kept": str(exc), "failed": True})
    return report
