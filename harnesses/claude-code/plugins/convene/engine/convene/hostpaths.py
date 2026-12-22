"""Refuse a brief that points a jailed seat at host files it cannot see.

A seat under the enforced tier sees the system trees, its own workspace
and, for `scope = "repo"`, the repository at its own path. A brief that names
`~/tmp/review.diff` or a scratchpad image sends the seat looking for a
file that does not exist inside the jail: it spends its turn on the
search and then answers without the material. That is the caller's
mistake, so it is refused before any model is called, naming each path
and the fix (`--file`, or the `materials/` name a staged file has).

Only paths that exist on the host are checked, so prose that merely
looks like a path (`/tools`, `A/B`) passes, and so do URLs.
"""

from __future__ import annotations

import glob
import os
import re
from pathlib import Path

from convene import workspace
from convene.isolation import bwrap

# An absolute or home-relative path, not preceded by anything that would
# make it part of a URL (`https://host/x`), a relative path (`src/x`) or a
# variable (`$HOME/x`). It runs until whitespace, a quote or a bracket.
PATH = re.compile(r"(?<![\w:/.~$%@-])(~/[^\s`'\"()<>\[\]{},;|]*|/[^\s`'\"()<>\[\]{},;|]+)")
GLOB = re.compile(r"[*?]")
# What every jailed seat sees at its own path, beside its workspace.
VISIBLE_TREES = (*bwrap.REQUIRED_TREES, *bwrap.OPTIONAL_TREES, *bwrap.USR_ALIASES,
                 "/dev", "/proc")


def _candidates(text):
    for match in PATH.finditer(text):
        raw = match.group(1).rstrip(".,:;!?")
        if len(raw) < 2:
            continue
        expanded = os.path.expanduser(raw)
        if GLOB.search(expanded):
            found = sorted(glob.glob(expanded)) or [os.path.dirname(expanded)]
        else:
            found = [expanded]
        for path in found:
            if path and os.path.lexists(path):
                yield raw, Path(os.path.normpath(path))


def _inside(path, roots):
    return any(path == root or root in path.parents for root in roots)


def unseen(text, seat, project_root, materials):
    """Lines naming each host path in ``text`` this seat cannot see.

    ``materials`` are the seat's staged entries, each with its
    ``source.path`` on the host and its ``path`` under `materials/`.
    Empty when the seat's tier does not hide the host (`private-home`,
    `none`), because there an absolute path opens.
    """
    if seat.get("isolation") != "enforced":
        return []
    project = Path(os.path.normpath(project_root))
    staged = {os.path.normpath(m["source"]["path"]): m["path"] for m in materials
              if (m.get("source") or {}).get("kind") == "file"}
    # A directory staged whole is named in a brief by its own path too.
    staged.update({os.path.normpath(m["source"]["directory"]): m["source"]["directory_as"]
                   for m in materials if (m.get("source") or {}).get("directory_as")})
    visible = [Path(t) for t in VISIBLE_TREES]
    if seat.get("scope") == "repo":
        visible.append(project)
    lines, seen, hidden = [], set(), None
    for raw, path in _candidates(text):
        if raw in seen:
            continue
        if _inside(path, visible):
            if seat.get("scope") != "repo" or not _inside(path, [project]):
                continue
            if hidden is None:
                hidden = [p for kind in workspace.withheld(seat, project).values() for p in kind]
            if not _inside(path, hidden):
                continue
        seen.add(raw)
        if str(path) in staged:
            lines.append(f"{raw}: staged for the seat as materials/{staged[str(path)]}; "
                         "write that path instead")
        elif hidden and _inside(path, hidden):
            lines.append(f"{raw}: hidden from the seat, by hide or because git ignores it; stage "
                         "it as a material (--file PATH, a `materials` entry), or show the seat "
                         "ignored files (ignored = true, convene ask --ignored)")
        elif seat.get("scope") == "clone" and _inside(path, [project]):
            lines.append(f"{raw}: the seat works in its own clone of the repository; write "
                         f"the path relative to the repository root ({path.relative_to(project)})")
        else:
            kind = "directory" if path.is_dir() else "file"
            lines.append(f"{raw}: this {kind} is outside what the seat can see; stage the "
                         "file(s) it needs with --file PATH (convene ask) or a `materials` "
                         "entry (a plan), and name them as materials/NAME, or run the seat "
                         "trusted (--trusted, trusted = true) so it opens host paths as you")
    return lines


def refuse(text, seats, project_root, materials_of, where):
    """Raise ValueError naming every unseen path, per seat, before a turn."""
    problems = {}
    for seat in seats:
        lines = unseen(text, seat, project_root, materials_of(seat))
        if lines:
            problems[seat["id"]] = lines
    if not problems:
        return
    body = []
    for seat_id, lines in problems.items():
        body.append(f"seat {seat_id!r}:")
        body += [f"  - {line}" for line in lines]
    raise ValueError(f"the {where} names host paths a jailed seat cannot see, so it would "
                     "look for them, find nothing and answer without them. No model was "
                     "called.\n" + "\n".join(body))
