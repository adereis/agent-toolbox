"""Free checks that a run's assumptions still hold on this machine.

Every probe here is rejected during argument parsing, before a token is
spent. The reason they exist is codex's asymmetry, which generalizes: an
unknown config key is accepted in silence while an invalid value errors
loudly. A renamed knob does not break; it quietly stops doing anything.
Feeding a deliberately invalid value turns that silent failure into a loud
one: if the error stops arriving, the key is dead. Where an invalid value
proves nothing, as for a codex feature, whose value is type-checked whether
or not the feature exists, a probe asks the CLI to show the setting applied
and matches its `patterns` against what it shows.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
from dataclasses import dataclass

from convene import harnesses, isolation, platform
from convene.isolation import bwrap


@dataclass(frozen=True)
class Probe:
    label: str
    args: tuple
    expect: str = "error"   # "error" | "ok"
    needles: tuple = ()
    why: str = ""
    offline: bool = True
    patterns: tuple = ()    # regular expressions the output must match


_SPINNER = re.compile(r"^[⠀-⣿]")   # a braille spinner frame, as agy draws
_ESCAPE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
# What a CLI prints when it stops for a login before reading its flags.
_LOGIN = ("authentication required", "sign in", "log in", "not logged in", "/login")


def first_line(out, width=160):
    """The first line a CLI printed that says something: progress spinner
    frames and terminal escapes are skipped, and a line ends at `\\r` too."""
    for line in re.split(r"[\r\n]+", _ESCAPE.sub("", out or "")):
        line = line.strip()
        if line and not _SPINNER.match(line):
            return line[:width]
    return ""


def run_probe(name, probe):
    """``(ok, detail)``. Output is matched, never the exit status: claude
    prints `Invalid setting source: bogus` and still exits 0.

    A CLI that wants a login can stop before it reads the flag (agy does,
    because it refreshes its token first), so a probe that fails on a login
    request says the flag went untested, not that it died.
    """
    argv = [name, *probe.args]
    if probe.offline and sys.platform.startswith("linux") and shutil.which(bwrap.BWRAP):
        argv = bwrap.offline_jail() + argv
    try:
        result = subprocess.run(argv, capture_output=True, text=True, timeout=120,
                                stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, f"probe did not run ({exc})"
    out = (result.stdout or "") + (result.stderr or "")
    low = out.lower()
    said = first_line(out)
    login = any(phrase in said.lower() for phrase in _LOGIN)
    if probe.expect == "ok":
        if result.returncode != 0:
            return False, f"rejected (exit {result.returncode}): {out.strip()[:120]}"
    elif not any(w in low for w in ("error", "invalid", "unknown", "not recognized", "not found")):
        if login:
            return False, f"untested: {name} asked for a login before reading the flag ({said})"
        return False, ("accepted a deliberately invalid value; the key is dead and the flag is "
                       "now a silent no-op" + (f"; it printed: {said}" if said else ""))
    missing = [n for n in probe.needles if n.lower() not in low]
    if missing:
        if login:
            return False, f"untested: {name} asked for a login before reading the flag ({said})"
        return False, (f"output no longer mentions {', '.join(missing)}"
                       + (f"; it printed: {said}" if said else ""))
    unmatched = [p for p in probe.patterns if not re.search(p, out, re.M)]
    if unmatched:
        return False, f"output no longer matches {', '.join(unmatched)}"
    return True, ""


def report(*, probes=True, project_root=None):
    out = {"python": sys.version.split()[0], "platform": sys.platform,
           "state_home": str(platform.state_home()), "harnesses": {}, "tiers": {}}
    if project_root:
        out["project_root"] = str(project_root)
    for name, harness in harnesses.registry().items():
        entry = {"installed": harness.installed(), "version": None, "credentials": None,
                 "probes": []}
        if entry["installed"]:
            entry["version"] = harness.version()
            entry["credentials"] = harness.credential_status(harness.real_home())
            if probes:
                for probe in harness.probes:
                    ok, detail = run_probe(name, probe)
                    entry["probes"].append({"label": probe.label, "ok": ok,
                                            "detail": detail, "why": probe.why})
        out["harnesses"][name] = entry
    for name, tier in isolation.tiers().items():
        out["tiers"][name] = tier.available()
    if sys.platform.startswith("linux"):
        out["jail_root"] = [str(t) for t in bwrap.bound_trees(bwrap.system_root())]
        out["bus_proxy"] = shutil.which(bwrap.BUS_PROXY)
    return out


def render(data):
    lines = [f"python {data['python']} on {data['platform']}",
             f"state under {data['state_home']}"]
    if data.get("project_root"):
        lines.append(f"project {data['project_root']}")
    for name, entry in data["harnesses"].items():
        if not entry["installed"]:
            lines.append(f"✗ {name}: not on PATH")
            continue
        lines.append(f"✓ {name} {entry['version'] or '?'} at {entry['installed']}; "
                     f"credentials {entry['credentials']}")
        for probe in entry["probes"]:
            mark = "✓" if probe["ok"] else "✗"
            lines.append(f"  {mark} {probe['label']}" + ("" if probe["ok"] else
                         f": {probe['detail']} ({probe['why']})"))
    for name, reason in data["tiers"].items():
        lines.append(f"{'✓' if reason is None else '✗'} isolation {name}" +
                     ("" if reason is None else f": {reason}"))
    if data.get("jail_root"):
        # Only the enforced tier has a root of its own. `private-home` and
        # `none` give the seat the real root, so say where this applies.
        where = ("the enforced jail" if data["tiers"].get("enforced") is None
                 else "the enforced jail, which is unavailable here")
        lines.append(f"  root of {where}: " + ", ".join(data["jail_root"])
                     + " read-only; nothing else exists inside (other tiers give the "
                     "seat the real root)")
        proxy = data.get("bus_proxy")
        lines.append(f"  {bwrap.BUS_PROXY} {proxy}" if proxy else
                     f"  {bwrap.BUS_PROXY} missing: an agy seat cannot use the enforced "
                     "jail (Fedora: dnf install xdg-dbus-proxy)")
    bad = any(not e["installed"] or any(not p["ok"] for p in e["probes"])
              for e in data["harnesses"].values())
    return "\n".join(lines), bad


# The one question a live check asks. It needs no tools, no files and no
# web, so a failure is about launching the seat, not about the task.
LIVE_QUESTION = "Reply with the single word OK and nothing else."


def live(harness_name, project_root=None, *, timeout=None):
    """One tiny turn jailed and one unjailed, for "is the jail breaking it?".

    The jailed turn runs as every seat does: the strongest tier, blind. The
    unjailed one runs under the `none` tier with context = "full", which is
    as close to running the CLI by hand as convene gets. Each is an ask of
    its own, so `status`, `board` and `prune` work on it. Two model calls'
    worth of quota, spent only when asked.
    """
    import time

    from convene import ask

    harness = harnesses.get(harness_name)
    if not harness.installed():
        raise ValueError(f"{harness_name} is not on PATH")
    try:
        strongest = isolation.resolve("strongest", harness)
    except ValueError as exc:
        strongest, why = None, str(exc)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    turns = []
    for label, tier, context in (("jailed", strongest, "blind"), ("unjailed", "none", "full")):
        entry = {"label": label, "tier": tier, "context": context}
        if tier is None:
            entry.update(status="refused", error=why)
        elif label == "jailed" and tier == "none":
            entry.update(status="refused", error="no tier stronger than none is available "
                         "here, so there is no jail to compare; run `convene doctor`")
        else:
            name = f"doctor-live-{harness_name}-{label}-{stamp}"
            try:
                # No tools where the harness can withhold them; agy cannot,
                # and takes its narrowest set.
                tools = "none" if "none" in harness.tool_sets else None
                root = ask.start(LIVE_QUESTION, harness_name, context=context,
                                 project=project_root, scope="none", tools=tools,
                                 web=False, name=name, timeout=timeout, tier=tier)
                got = ask.result(root, 1)
                entry.update(run=got["name"], status=got["status"], served=got["served"],
                             seconds=got["seconds"], error=got["error"],
                             answer=(got["answer"] or "").strip()[:80] or None,
                             warnings=got["warnings"])
            except (ValueError, RuntimeError) as exc:
                entry.update(run=name, status="refused", error=str(exc))
        turns.append(entry)
    return {"harness": harness_name, "turns": turns}


def render_live(data):
    lines = []
    for turn in data["turns"]:
        mark = "✓" if turn["status"] == "answered" else "✗"
        head = (f"{mark} {data['harness']} {turn['label']} (tier {turn['tier'] or 'none available'}, "
                f"context {turn['context']}): {turn['status']}")
        if turn.get("served"):
            head += f", served {turn['served']}"
        if turn.get("seconds") is not None:
            head += f", {turn['seconds']:.1f}s"
        lines.append(head)
        if turn.get("run"):
            lines.append(f"  run {turn['run']}")
        if turn.get("answer"):
            lines.append(f"  answered: {turn['answer']}")
        if turn.get("error") and turn["status"] != "answered":
            lines.append(f"  error: {turn['error'][:600]}")
        lines += [f"  ! {w}" for w in turn.get("warnings") or []]
    jailed, unjailed = data["turns"]
    if jailed["status"] != "answered" and unjailed["status"] == "answered":
        lines.append("The CLI works on its own and fails in the jail: the error above is the "
                     "jail's. Report it with this output.")
    elif "refused" in (jailed["status"], unjailed["status"]):
        lines.append("convene refused a turn before calling the CLI; the error above says why, "
                     "and it is convene's, not the CLI's.")
    elif jailed["status"] != "answered" and unjailed["status"] != "answered":
        lines.append("Both turns reached the CLI and failed, so the CLI itself is not working "
                     "(login, network or quota); run it by hand to see why.")
    bad = any(t["status"] != "answered" for t in data["turns"])
    return "\n".join(lines), bad
