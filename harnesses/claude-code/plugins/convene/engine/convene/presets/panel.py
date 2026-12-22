"""Panel: a multi-seat review of a commit range.

The range becomes two staged materials, the net diff and the commit log,
so a seat with no shell can still read the change, and a seat standing in
the read-only repository can check any citation against the tree. Given
paths, both hold only what touches them.
"""

from __future__ import annotations

import subprocess
from pathlib import Path


def git(project_root, *args):
    result = subprocess.run(["git", "-C", str(project_root), *args], capture_output=True,
                            text=True, check=False)
    if result.returncode:
        raise ValueError(f"git {' '.join(args)} failed: {result.stderr.strip()[:300]}")
    return result.stdout


def _log(project_root, spec, paths, *options):
    # Git's default history drops a commit on a merged side branch whose
    # effect on the paths was later undone; a review is of every commit that
    # touched them.
    return git(project_root, "log", *(["--full-history"] if paths else []), *options, spec,
               "--", *paths)


def resolve_range(project_root, spec, paths=()):
    """Validate the delta and return it with the commits it covers.

    ``paths`` are git pathspecs from the project's root (`src/`, `*.md`,
    `:!vendor`); only the commits and changes that touch them count.
    """
    if not isinstance(paths, (list, tuple)) or any(not isinstance(p, str) or not p for p in paths):
        raise ValueError(f"panel paths must be a list of git pathspecs: {paths!r}")
    paths = list(paths)
    under = f" under {', '.join(paths)}" if paths else ""
    if spec in ("", None):
        raise ValueError("a panel needs a delta: pass --range A..B, or --range HEAD "
                         "for the uncommitted working tree")
    if spec == "HEAD":
        if not git(project_root, "status", "--porcelain", "--", *paths).strip():
            raise ValueError("--range HEAD means the uncommitted working tree, and it is clean"
                             + under)
        return {"spec": "HEAD", "kind": "worktree", "commits": [], "paths": paths}
    if ".." not in spec:
        raise ValueError(f"not a git range: {spec!r} (expected A..B, or HEAD)")
    commits = [line for line in _log(project_root, spec, paths, "--format=%H %s").splitlines()
               if line.strip()]
    every = int(git(project_root, "rev-list", "--count", spec).strip())
    if not commits:
        raise ValueError(f"{spec!r} covers no commits{under}; there is nothing to review"
                         + (f" ({every} touch other paths)" if every else ""))
    base, _, tip = spec.partition("..")
    return {"spec": spec, "kind": "range", "commits": commits, "paths": paths,
            "left_out": every - len(commits),
            "base": git(project_root, "rev-parse", base).strip(),
            "tip": git(project_root, "rev-parse", tip or "HEAD").strip()}


def materials(project_root, delta):
    """`diff.patch` and `log.txt` for the delta, as inline material entries."""
    paths = delta["paths"]
    if delta["kind"] == "worktree":
        diff = git(project_root, "diff", "HEAD", "--", *paths)
        untracked = git(project_root, "ls-files", "--others", "--exclude-standard", "--", *paths)
        log = "Uncommitted working tree against HEAD.\n\n" + git(
            project_root, "status", "--porcelain", "--", *paths)
        if untracked.strip():
            log += "\nUntracked files (not in the diff):\n" + untracked
    else:
        diff = git(project_root, "diff", delta["base"], delta["tip"], "--", *paths)
        log = _log(project_root, delta["spec"], paths, "--stat",
                   "--format=commit %H%nAuthor: %an%nDate:   %ad%n%n%B")
    return [
        {"path": "diff.patch", "text": diff,
         "label": "the change under review (net diff)"},
        {"path": "log.txt", "text": log,
         "label": "the commits and their messages" if delta["kind"] == "range"
         else "the working-tree status"},
    ]


def brief_prelude(delta, project_root):
    only = (f" The review is limited to these paths: {', '.join(delta['paths'])}. The diff and "
            "the log hold only what touches them." if delta["paths"] else "")
    if delta["kind"] == "worktree":
        return (f"The change under review is the uncommitted working tree of the repository at "
                f"{project_root}. Its net diff against HEAD is materials/diff.patch.{only}\n")
    count = len(delta["commits"])
    return (f"The change under review is `{delta['spec']}` in the repository at {project_root}: "
            f"{count} commit{'s' if count != 1 else ''}. The net diff is materials/diff.patch "
            f"and the commits with their messages are materials/log.txt.{only}\n")


# Seats a panel gets when the operator names none. Two harnesses when both
# are installed, because independence from the operator's own model is the
# point of convening a panel.
DEFAULT_SEATS = (
    {"id": "skeptic", "persona": "quinn-t-shun"},
    {"id": "maintainer", "persona": "connie-tinuity"},
    {"id": "security", "persona": "sec-urity"},
)
