"""Clones: portable write isolation without a jail.

A `clone` seat gets a private clone of the operator's repository under
`work/<seat>/repo`, checked out detached at the run's base commit. It can
edit, build, commit and run anything there without touching the operator's
checkout. Promotion captures what it changed as `changes.patch` (committed,
tracked and untracked alike), records what it committed as a git bundle
(`landing.py` turns that into a branch of the operator's repository), and
`prune` deletes the clone.

A clone rather than a linked `git worktree`, which the scope was once named
after. Linked worktrees share the operator's .git, so
under the jail its object store had to be bound read-only and no seat could
commit; anywhere else, `git log --all` in one seat listed every other
seat's commits, and `git worktree list` named every seat. A clone holds its
own refs and objects, and `--local` hardlinks the object files, so it costs
little on one filesystem. Its origin remote is removed, so nothing in it
points back at the operator's repository, and the operator's repository
learns of a seat's work only when its commits are landed.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

REPO = "repo"
# A seat's private home has no git identity, so `git commit` would refuse.
# Its commits can land in the operator's repository as a branch, so the
# clone commits as the operator does (`identity`). This one is the fallback
# for an operator whose repository names no author either; it names no seat,
# so a fanout's identical identities say nothing about who wrote which.
IDENTITY = (("user.name", "convene seat"), ("user.email", "seat@convene.invalid"))


def git(cwd, *args, check=True):
    result = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True,
                            check=False)
    if check and result.returncode:
        raise RuntimeError(f"git {' '.join(args)} failed in {cwd}: {result.stderr.strip()[:300]}")
    return result.stdout


def base_commit(project_root):
    return git(project_root, "rev-parse", "HEAD").strip()


def outside_git_dirs(project_root):
    """The directories a checkout's git state lives in, when outside the checkout.

    A linked worktree's `.git` is a file naming a directory inside the main
    checkout's `.git`, which holds the objects and refs both share. A seat
    shown the worktree alone has the files and no history: every git
    command fails. The shared directory holds the per-worktree one, so it
    is usually the only entry; a submodule or a `--separate-git-dir`
    checkout is the same case. Empty for an ordinary checkout, and for a
    directory outside git.
    """
    root = Path(project_root).resolve()
    out = git(root, "rev-parse", "--path-format=absolute", "--git-common-dir", "--git-dir",
              check=False)
    found = []
    for line in out.splitlines():
        path = Path(line)
        if not any(path == other or other in path.parents for other in (root, *found)):
            found.append(path)
    return found


# What every checkout of a repository shares in its git directory, with the
# `*_HEAD` files, which only name commits. The rest (the index, a rebase or
# merge in progress, the submodules' own directories) is one checkout's
# state and may hold content nobody committed.
SHARED_GIT = frozenset({"objects", "refs", "packed-refs", "reftable", "HEAD", "config",
                        "config.worktree", "info", "shallow", "logs", "hooks", "description",
                        "branches", "worktrees", "lfs", "annex"})


def other_checkouts(project_root):
    """The git state of the repository's other checkouts, which a seat need not see.

    Returns (paths, own): `paths` to empty, and `own`, this checkout's
    directory under a listed `worktrees`, or None. From a linked worktree
    that is the main checkout's index and the like, and every other
    worktree's directory; from the main checkout, the worktrees' alone. What
    the repository shares stays readable: a stash, and the bare contents of
    a file staged elsewhere, which sit in the common object store.
    """
    out = git(project_root, "rev-parse", "--path-format=absolute", "--git-common-dir",
              "--git-dir", check=False).splitlines()
    if len(out) != 2:
        return [], None
    common, own = map(Path, out)
    linked = own.parent == common / "worktrees"
    if common != own and not linked:
        return [], None
    paths = [common / "worktrees"] if (common / "worktrees").is_dir() else []
    if linked:
        paths += [p for p in sorted(common.iterdir())
                  if p.name not in SHARED_GIT and not p.name.endswith("_HEAD")
                  and not p.is_symlink()]
        paths += [p for p in [common / "logs" / "HEAD"] if p.is_file()]
    return paths, own if linked else None


def empty_index(project_root, target):
    """Write a valid index naming no files, which git reads where an empty file stops it."""
    done = subprocess.run(["git", "-C", str(project_root), "update-index",
                           "--force-write-index"],
                          capture_output=True, text=True, check=False,
                          env={**os.environ, "GIT_INDEX_FILE": str(target)})
    if done.returncode:
        raise RuntimeError(f"git could not write an empty index: {done.stderr.strip()[:300]}")


def tracked(project_root, path):
    """Whether git tracks `path`, or anything under it, in the repository that holds it."""
    path = Path(path) if Path(path).is_absolute() else Path(project_root) / path
    return bool(git(path.parent, "ls-files", "--", f":(literal){path.name}", check=False).strip())


def ignored(project_root):
    """The paths git ignores in a checkout, a wholly ignored directory as one.

    A symlink is left out: it holds no content, and masking one would mask
    whatever it points to. A repository inside the checkout, a submodule or
    a plain nested one, answers for itself, because git lists none of its
    ignored files from outside. Empty outside git.
    """
    result = subprocess.run(["git", "-C", str(project_root), "ls-files", "--others", "--ignored",
                             "--exclude-standard", "--directory", "-z"],
                            capture_output=True, check=False)
    paths = [Path(project_root) / os.fsdecode(name) for name in result.stdout.split(b"\0") if name]
    paths = [p for p in paths if not p.is_symlink()]
    for nested in _nested(project_root):
        paths += ignored(nested)
    return paths


def in_history(project_root, path, content, *, inside=True):
    """Whether git could print a file to a seat that has this checkout's history.

    By content, so a copy kept anywhere else is found too, and by path, so an
    earlier or later version is: in any commit a ref or a reflog reaches, or
    in the index. ``inside`` also counts a repository whose git directory
    lies in this checkout or its git directory, as a submodule's does.
    """
    def ask(cwd, *args, **options):
        return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, check=False,
                              **options)

    def common(cwd):
        said = ask(cwd, "rev-parse", "--path-format=absolute", "--git-common-dir").stdout
        return Path(os.fsdecode(said).strip()) if said.strip() else None

    path, shared = Path(path), common(project_root)
    if shared is None:
        return False
    # git answers for the empty blob whether or not anyone stored it.
    if content:
        name = ask(project_root, "hash-object", "--stdin", input=content).stdout.decode().strip()
        if ask(project_root, "cat-file", "-e", name).returncode == 0:
            return True
    holder = common(path.parent)
    if holder is None or not (holder == shared or inside and (
            shared in holder.parents or Path(project_root) in holder.parents)):
        return False
    return tracked(path.parent, path) or bool(ask(
        path.parent, "rev-list", "-1", "--all", "--reflog", "--full-history", "--",
        f":(literal){path.name}").stdout.strip())


def _nested(project_root):
    """The checked-out repositories directly inside a checkout, ignored ones aside."""
    def names(*args):
        done = subprocess.run(["git", "-C", str(project_root), "ls-files", "-z", *args],
                              capture_output=True, check=False)
        return [os.fsdecode(name) for name in done.stdout.split(b"\0") if name]
    found = [line.partition("\t")[2] for line in names("--stage") if line.startswith("160000 ")]
    # git names an untracked repository as a directory and looks no further.
    found += [n for n in names("--others", "--exclude-standard") if n.endswith("/")]
    # An uninitialized submodule is an empty folder, where git would answer
    # for the repository around it.
    return [p for p in (Path(project_root) / n for n in dict.fromkeys(found))
            if (p / ".git").exists() and not p.is_symlink()]


def withheld(seat, project_root):
    """What a `repo` seat's jail hides from it now: {"named", "ignored"}.

    `named` are the paths the caller asked to hide and `ignored` the ones
    git ignores, when the seat does not see those. Read at each launch,
    because a scratch folder can appear after prepare. Only the jail hides
    anything, so every other tier withholds nothing.
    """
    out = {"named": [], "ignored": []}
    if seat["scope"] != "repo" or seat["isolation"] != "enforced":
        return out
    kept = []
    for kind, paths in (("named", [Path(project_root) / p for p in seat.get("hide") or []]),
                        ("ignored", [] if seat.get("ignored", True) else ignored(project_root))):
        for path in sorted(paths):
            # A path under a masked one has nothing left to mask.
            if path.exists() and not any(path == k or k in path.parents for k in kept):
                kept.append(path)
                out[kind].append(path)
    return out


def identity(project_root):
    """The author the operator's own commits carry here, and where it came from.

    Read through `git config`, so a repository's own setting wins over the
    operator's global one exactly as it does for their own commits. Returns
    (pairs, "operator") or, when either half is unset, the generic identity
    and "generic": a commit with no author would be refused, and the seat
    would spend its turn failing to commit.
    """
    pairs = tuple((key, git(project_root, "config", key, check=False).strip())
                  for key, _ in IDENTITY)
    if all(value for _, value in pairs):
        return pairs, "operator"
    return IDENTITY, "generic"


def create(project_root, work, commit, author=IDENTITY):
    """A private clone at `work/repo`, checked out detached at `commit`."""
    target = Path(work) / REPO
    if target.exists():
        raise RuntimeError(f"seat repository path exists: {target}")
    source = Path(project_root).resolve()
    git(source, "clone", "--local", "--no-checkout", "--quiet", str(source), str(target))
    git(target, "remote", "remove", "origin")
    for key, value in author:
        git(target, "config", key, value)
    git(target, "checkout", "--quiet", "--detach", commit)
    return target


def is_linked(tree):
    """A linked worktree from a run prepared before seats got clones."""
    return (Path(tree) / ".git").is_file()


def capture(tree, base):
    """The seat's changes against the base commit, untracked files included.

    The diff runs from `base`, not from HEAD: a seat that commits moves
    HEAD, and a diff from there would drop everything it committed.
    `git add -N` records intent-to-add so untracked files appear in the
    diff; the index is reset afterwards so the tree is left as the seat
    left it.
    """
    tree = Path(tree)
    git(tree, "add", "-N", "--", ".")
    try:
        patch = git(tree, "diff", "--binary", base, "--", ".")
    finally:
        git(tree, "reset", "-q", "--", ".", check=False)
    return patch


def is_dirty(tree):
    """Whether tracked files differ from HEAD: work a commit would not carry.

    Untracked files are left out: a checkout's build output is untracked
    too, and the operator's copy of it never reaches a seat anyway.
    """
    return bool(git(tree, "status", "--porcelain", "--untracked-files=no").strip())


def uncommitted(tree):
    """Whether the seat left work its commits do not carry, untracked files included.

    The same files `capture` collects past HEAD, so the answer matches what
    changes.patch holds beyond the branch.
    """
    return bool(git(tree, "status", "--porcelain").strip())


def bundle(tree, base, target):
    """The seat's commits since `base` as a git bundle at `target`.

    Returns {"tip", "commits"}, or None when HEAD carries nothing past
    `base` (no commits, or a reset back to it or behind it). The bundle
    names HEAD as its one ref and `base` as its prerequisite, which the
    operator's repository has because it was HEAD there when the run was
    prepared.
    """
    tree = Path(tree)
    tip = git(tree, "rev-parse", "HEAD").strip()
    count = int(git(tree, "rev-list", "--count", tip, f"^{base}").strip() or 0)
    if tip == base or not count:
        return None
    Path(target).parent.mkdir(parents=True, exist_ok=True)
    git(tree, "bundle", "create", "--quiet", str(target), "HEAD", f"^{base}")
    return {"tip": tip, "commits": count}


def remove(project_root, tree):
    """Delete a seat's repository.

    A clone is deleted outright. A linked worktree left by a run prepared
    before clones is removed through git, so the operator's repository does
    not keep its registration.
    """
    tree = Path(tree)
    if is_linked(tree):
        git(project_root, "worktree", "remove", "--force", str(tree))
        git(project_root, "worktree", "prune", check=False)
    elif tree.exists():
        shutil.rmtree(tree)
