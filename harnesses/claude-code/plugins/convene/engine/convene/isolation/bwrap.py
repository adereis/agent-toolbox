"""Tier ``enforced``: a bubblewrap jail, Linux only.

Ported from quirework's blind launcher, and an allow-list all the way
down. The root is assembled from the system trees a CLI needs (`/usr`,
`/etc` and a few optional ones), bound read-only at their own paths, so the
operator's home, network shares and removable media never enter the jail
and no mount table is consulted: there is nothing to enumerate, probe or
race. The home is a tmpfs and an allow-list is bound back, because a
deny-list is one forgotten directory from a leak, and the directories that
leak are the ones nobody lists. Order is load-bearing: bwrap applies
operations in sequence, so the home is blanked before anything is bound
into it, the private harness home before the launcher and credentials that
live inside it, and the writable workspace last so no read-only bind can
shadow it.

The seat gets its own pid, ipc, uts and cgroup namespaces and bwrap's
minimal `/dev`. `/run/user/<uid>` is never bound: the session bus there is
a door out of any sandbox, because `systemd --user` starts processes on
request outside the jail. A harness that needs a bus name gets a filtered
proxy socket instead, and the receipt says so.
"""

from __future__ import annotations

import json
import os
import select
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from convene import platform
from convene import workspace as worktrees
from convene.harnesses import Place, base_environment
from convene.isolation import Launch

BWRAP = "bwrap"
BUS_PROXY = "xdg-dbus-proxy"
BLANKED = ("$HOME", "/tmp", "/var/tmp")
# The cap on each blanked tmpfs, so a runaway seat cannot fill the host's
# memory. The workspace and the private harness home are binds, not tmpfs,
# so real output never counts against it.
TMPFS_BYTES = 2 * 1024 ** 3
WORKSPACE_NAME = "workspace"
# Directories of a harness home that hold its own history and caches. The
# scan for links that point out of the home skips them: they are large, and
# nothing in them configures the seat.
HISTORY_DIRS = frozenset({"projects", "file-history", "sessions", "shell-snapshots",
                          "paste-cache", "downloads", "backups", "cache", "todos", "tmp",
                          "log", "logs", "packages", "brain", "statsig"})


def outward_links(home):
    """Where the links in a harness home point outside it, resolved.

    An operator's harness home often links its instructions, hooks and
    skills from a checkout elsewhere (`~/.claude/instructions/x.md ->
    ~/projects/toolbox/...`). Under `context = "full"` the jail binds each
    target read-only at its own path, or the seat would load a home whose
    global instructions silently dangle.
    """
    home = Path(home)
    found = set()
    for directory, dirs, files in os.walk(home):
        names = list(files) + [d for d in dirs if os.path.islink(os.path.join(directory, d))]
        dirs[:] = [d for d in dirs if d not in HISTORY_DIRS
                   and not os.path.islink(os.path.join(directory, d))]
        for name in names:
            path = os.path.join(directory, name)
            if not os.path.islink(path):
                continue
            target = Path(os.path.realpath(path))
            if home in target.parents or target == home:
                continue
            # The runtime directory holds the session bus (J3), and /proc
            # and /dev are the jail's own.
            if any(Path(p) == target or Path(p) in target.parents
                   for p in ("/run", "/proc", "/dev")):
                continue
            if target.is_file() or target.is_dir():
                found.add(target)
    # A bound directory carries everything under it.
    return sorted(t for t in found if not any(o in t.parents for o in found))
# What the engine staged for the seat, bound back read-only over the
# writable workspace: a seat may not rewrite its brief, its materials, the
# board it answers, or the letters a judge rules on.
READ_ONLY_IN_WORKSPACE = ("materials", "START.md", "board", "sealed")
# Host trees a CLI needs, bound read-only at their own paths. A required
# tree that is missing fails the launch by name; an optional one is bound
# when present. `/var/lib` rather than `/var`: on Silverblue `/var/mnt` and
# `/var/home` are where media and homes live, and the point of the list is
# that nothing of the operator's arrives by accident.
REQUIRED_TREES = ("/usr", "/etc")
OPTIONAL_TREES = ("/opt", "/var/lib", "/sys", "/nix", "/snap")
# Merged-usr aliases: recreated as symlinks where the host has symlinks,
# bound read-only where it still has real directories.
USR_ALIASES = ("/bin", "/sbin", "/lib", "/lib32", "/lib64", "/libx32")
NAMESPACES = ("--unshare-pid", "--unshare-ipc", "--unshare-uts", "--unshare-cgroup-try")
# Bubblewrap refuses more than 9000 arguments; the rest of a jail takes a few
# hundred, so hidden paths may take this many.
MASK_ARGUMENTS = 8000
BUS_READY_SECONDS = 15
# The record each bus directory keeps of the proxy that owns it, and how old
# a directory must be before a sweep may judge it. The grace covers the gap
# between creating the directory and starting the proxy, so a concurrent
# launch's directory is never taken for a dead one.
BUS_OWNER = "proxy.json"
BUS_SWEEP_GRACE = 4 * BUS_READY_SECONDS


def resolver_paths(resolv=Path("/etc/resolv.conf"), root=Path("/")):
    """Where the resolver file points when that is outside `/etc`.

    Fedora and Ubuntu link `/etc/resolv.conf` to systemd-resolved's stub
    under `/run`, which the allow-list does not bind. Without the target
    nothing in the jail resolves a name, and the seat cannot reach its
    provider. Only a target under `/run` is followed, where every resolver
    manager keeps its file; a link anywhere else is refused by name rather
    than bound, so a stray symlink cannot pull a private path into the
    jail. A dangling link is skipped: the host has no resolver either.
    """
    resolv = Path(resolv)
    if not resolv.is_symlink():
        return []
    target = resolv.resolve()
    if root / "etc" in target.parents or not target.exists():
        return []
    if root / "run" not in target.parents:
        raise RuntimeError(f"{resolv} points at {target}, outside /etc and /run; the jail "
                           "binds only a resolver under /run. Point it at a file under "
                           "/run or make it a regular file")
    return [target]


def system_root(root=Path("/")):
    """`(op, source, target)` triples that build the read-only allow-list root.

    Everything is bound at its own path, so `/usr/bin/git` is `/usr/bin/git`
    inside as well. `root` exists for tests that build a fake host tree.
    """
    out = []
    for tree in REQUIRED_TREES:
        path = root / tree.lstrip("/")
        if not path.is_dir():
            raise RuntimeError(f"{path} is missing; the enforced jail binds it read-only "
                               "and cannot run without it")
        out.append(("--ro-bind", str(path), str(path)))
    for tree in OPTIONAL_TREES:
        path = root / tree.lstrip("/")
        if path.is_dir() and not path.is_symlink():
            out.append(("--ro-bind", str(path), str(path)))
    for alias in USR_ALIASES:
        path = root / alias.lstrip("/")
        if path.is_symlink():
            out.append(("--symlink", os.readlink(path), str(path)))
        elif path.is_dir():
            out.append(("--ro-bind", str(path), str(path)))
    for target in resolver_paths(root / "etc/resolv.conf", root):
        out.append(("--ro-bind", str(target), str(target)))
    return out


def bound_trees(triples):
    """The host paths a set of root triples makes visible."""
    return [Path(source) for op, source, _ in triples if op != "--symlink"]


def visible(path, trees):
    """Whether `path` lies inside one of the bound host trees."""
    path = Path(path)
    return any(path == tree or tree in path.parents for tree in trees)


def offline_jail(home=None):
    """A wrapper for running a CLI with no network, for the doctor's probes.

    The same root the seats get, plus the operator's own home read-write,
    because a probe answers whether a flag still exists in this
    installation, not whether the operator's state is hidden. Its one
    enforcement is `--unshare-net`.
    """
    home = str(home or Path.home())
    argv = [BWRAP, "--die-with-parent", *NAMESPACES]
    for triple in system_root():
        argv += list(triple)
    return argv + ["--dev", "/dev", "--proc", "/proc", "--bind", home, home,
                   "--tmpfs", "/tmp", "--unshare-net"]


def blanked_paths(project_root, repo_ro, trees):
    """The host paths the jail empties before it binds anything back.

    A project inside a bound tree (say `/opt/src/thing`) would otherwise
    stay readable through that tree. One outside every bound tree does not
    exist in the jail and needs nothing.
    """
    out = [str(Path.home()) if b == "$HOME" else b for b in BLANKED]
    if (not repo_ro and visible(project_root, trees)
            and not visible(project_root, [Path(b) for b in out])):
        out.append(str(project_root))
    return out


def launcher_paths(link, hops=10):
    """Every directory needed to follow a launcher's symlink chain.

    One hop at a time rather than `resolve()`, collecting each element's
    parent, so an intermediate link like codex's `current` still has
    somewhere to point inside the jail.
    """
    out, seen, current = [], set(), Path(link)
    for _ in range(hops):
        if current in seen:
            break
        seen.add(current)
        out.append(current.parent)
        if not current.is_symlink():
            break
        current = Path(os.path.normpath(os.path.join(current.parent, os.readlink(current))))
    out.append(current if current.is_dir() else current.parent)
    return list(dict.fromkeys(out))


def version():
    try:
        result = subprocess.run([BWRAP, "--version"], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return result.stdout.strip() or None


def bus_proxy_missing():
    """Why a filtered session bus cannot be built here, or None."""
    if shutil.which(BUS_PROXY) is None:
        return (f"{BUS_PROXY} not found on PATH (Fedora: dnf install xdg-dbus-proxy; Debian: "
                "apt install xdg-dbus-proxy); the jail never binds the raw session bus, "
                "so without the proxy use isolation = \"none\"")
    return None


def host_bus_address(environ=None):
    """The operator's session bus, as the proxy will dial it."""
    environ = os.environ if environ is None else environ
    address = environ.get("DBUS_SESSION_BUS_ADDRESS")
    if address:
        return address
    runtime = environ.get("XDG_RUNTIME_DIR")
    if runtime and (Path(runtime) / "bus").exists():
        return f"unix:path={runtime}/bus"
    raise RuntimeError("no session bus: DBUS_SESSION_BUS_ADDRESS is unset and "
                       "$XDG_RUNTIME_DIR/bus does not exist; run from a desktop session, "
                       "or use isolation = \"none\"")


def bus_socket_dir(environ=None):
    """A fresh private directory for the proxy's socket.

    Under the runtime directory when there is one, because socket paths are
    limited to 107 bytes and that is the shortest private place there is;
    under `~/tmp` otherwise. Directories a killed run left behind are swept
    first, so they do not collect until logout.
    """
    environ = os.environ if environ is None else environ
    runtime = environ.get("XDG_RUNTIME_DIR")
    base = Path(runtime) / "agent-toolbox" if runtime else Path.home() / "tmp"
    base.mkdir(mode=0o700, parents=True, exist_ok=True)
    sweep_buses(base)
    return Path(tempfile.mkdtemp(prefix="bus.", dir=base))


def sweep_buses(base, now=None):
    """Remove bus directories whose proxy is gone; return what was removed.

    `finish` removes a directory when its seat ends, but a run killed with
    SIGKILL never reaches it. The proxy itself dies with the jail, so what
    remains is a directory and a dead socket. A directory is removed only
    when its recorded proxy no longer exists as the same process, or when it
    never recorded one and is older than the grace period. A directory
    another launch is still setting up is therefore never touched.
    """
    now = time.time() if now is None else now
    removed = []
    for directory in sorted(Path(base).glob("bus.*")):
        if not directory.is_dir() or directory.is_symlink():
            continue
        try:
            age = now - directory.stat().st_mtime
            owner = json.loads((directory / BUS_OWNER).read_text())
        except FileNotFoundError:
            owner = None
        except (OSError, ValueError):
            continue
        if owner is None:
            dead = age > BUS_SWEEP_GRACE
        else:
            dead = platform.process_identity(owner["pid"]) != owner["identity"]
        if dead:
            shutil.rmtree(directory, ignore_errors=True)
            removed.append(directory)
    return removed


def mask_arguments(paths, empty):
    """Bubblewrap arguments that empty each path in place, read-only.

    A directory becomes an empty one and a file an empty file, because a
    bind cannot remove a name from a read-only tree.
    """
    out = []
    for path in map(str, paths):
        out += (["--tmpfs", path, "--remount-ro", path] if os.path.isdir(path)
                else ["--ro-bind", str(empty), path])
    if len(out) > MASK_ARGUMENTS:
        raise RuntimeError(f"{len(paths)} paths of the repository are hidden from this seat, more "
                           "than one jail can mask. Usually they are build output git ignores "
                           "file by file: clean it, build outside the tree, or show the seat "
                           "the ignored files (ignored = true, or convene ask --ignored)")
    return out


def mask_checkouts(project_root, seat_home):
    """Bubblewrap arguments that empty the git state of the repository's other
    checkouts, and the paths they cover (`workspace.other_checkouts`)."""
    paths, own = worktrees.other_checkouts(project_root)
    out, empty = [], Path(seat_home) / ".empty"
    empty.touch()
    for path in paths:
        if path.name == "worktrees":
            out += ["--tmpfs", str(path)]
            out += ["--ro-bind", str(own), str(own)] if own else []
            out += ["--remount-ro", str(path)]
        elif path.name == "index":
            index = Path(seat_home) / ".empty-index"
            worktrees.empty_index(project_root, index)
            out += ["--ro-bind", str(index), str(path)]
        else:
            out += mask_arguments([path], empty)
    return out, paths


class Enforced:
    name = "enforced"

    def __init__(self):
        self._buses = {}

    def available(self):
        if not sys.platform.startswith("linux"):
            return (f"bubblewrap confinement is Linux-only (this is {sys.platform}); "
                    "use isolation = \"private-home\"")
        if shutil.which(BWRAP) is None:
            return ("bwrap not found on PATH (Fedora: dnf install bubblewrap; Debian: "
                    "apt install bubblewrap); or use isolation = \"private-home\"")
        return None

    def home(self, harness, seat_home):
        return Path(seat_home) / harness.name

    def place(self, workspace, start_in=None):
        """The seat's own directory is `~/workspace` inside the jail; a clone
        inside it moves with it, and a read-only repository keeps its path."""
        virtual = Path.home() / WORKSPACE_NAME
        if start_in is None:
            return Place(str(virtual), str(virtual))
        start_in, workspace = Path(start_in), Path(workspace)
        if workspace in start_in.parents:
            return Place(str(virtual / start_in.relative_to(workspace)), str(virtual))
        return Place(str(start_in), str(virtual))

    def shows(self, path, *, harness, project_root, repo_ro, context):
        """Whether a seat's jail holds the host's `path`, its repository aside.

        The system trees, less what is emptied, and what is bound back over
        that: the launcher's directories and, under `context = "full"`, the
        operator's harness home with whatever it links to.
        """
        launcher = shutil.which(harness.name)
        bound = launcher_paths(Path(launcher)) if launcher else []
        if context == "full":
            real = harness.real_home()
            bound += [real, *(outward_links(real) if real.is_dir() else [])]
        trees = bound_trees(system_root())
        return (visible(path, [p.resolve() for p in bound]) or visible(path, trees)
                and not visible(path, [Path(b) for b in
                                       blanked_paths(project_root, repo_ro, trees)]))

    def wrap(self, argv, *, harness, seat_home, workspace, project_root, repo_ro,
             start_in=None, context="blind", hide=()):
        reason = self.available()
        if reason:
            raise RuntimeError(reason)
        launcher = shutil.which(harness.name)
        if launcher is None:
            raise RuntimeError(f"{harness.name} is not on PATH")
        home = Path.home()
        private = self.home(harness, seat_home)
        private.mkdir(parents=True, exist_ok=True)
        harness.prepare_home(private)
        virtual_harness_home = home / harness.home_name
        virtual_workspace = home / WORKSPACE_NAME
        workspace, project_root = Path(workspace), Path(project_root)
        root = system_root()
        trees = bound_trees(root)
        jail = [BWRAP, "--die-with-parent", *NAMESPACES]
        for triple in root:
            jail += list(triple)
        jail += ["--dev", "/dev", "--proc", "/proc"]
        blanked = blanked_paths(project_root, repo_ro, trees)
        for target in blanked:
            jail += ["--size", str(TMPFS_BYTES), "--tmpfs", target]
        read_only, overlay = [], None
        if context == "full":
            # The operator's harness home, read-only, under the seat's private
            # one: the seat loads every setting, instruction, memory and skill
            # the operator's session would, and whatever it writes (sessions,
            # memory) lands in its own home, never in the operator's.
            real = harness.real_home()
            if not real.is_dir():
                raise RuntimeError(f"context = \"full\" shows the seat the operator's "
                                   f"{harness.name} home, and {real} does not exist; run "
                                   f"{harness.name} once, or use context = \"project\"")
            scratch = Path(seat_home) / ".overlay-work" / harness.name
            scratch.mkdir(parents=True, exist_ok=True)
            harness.prepare_full_home(private, real)
            jail += ["--overlay-src", str(real), "--overlay", str(private), str(scratch),
                     str(virtual_harness_home)]
            masks = Path(seat_home) / ".masked" / harness.name
            for name, content in harness.masked_in_full(real).items():
                mask = masks / name
                mask.parent.mkdir(parents=True, exist_ok=True)
                mask.write_text(content, encoding="utf-8")
                read_only.append((str(mask), str(virtual_harness_home / name)))
            links = [t for t in outward_links(real)
                     if not visible(t, trees) or visible(t, [Path(b) for b in blanked])]
            read_only += [(str(t), str(t)) for t in links]
            overlay = {"lower": str(real), "upper": str(private),
                       "masked": sorted(harness.masked_in_full(real)),
                       "link_targets": [str(t) for t in links]}
        else:
            jail += ["--bind", str(private), str(virtual_harness_home)]
        for path in launcher_paths(Path(launcher)):
            read_only.append((str(path), str(path)))
        real = harness.real_home()
        for file in harness.credential_files(real):
            if file.exists():
                read_only.append((str(file), str(virtual_harness_home / file.relative_to(real))))
        # A linked worktree's history lives in the main checkout's .git; that
        # directory is bound and nothing else of that checkout is. A caller
        # who hides `.git` withholds the history, wherever it lives.
        git_dirs = (worktrees.outside_git_dirs(project_root)
                    if repo_ro and project_root / ".git" not in hide else [])
        if repo_ro:
            read_only += [(str(p), str(p)) for p in (project_root, *git_dirs)]
        for source, target in read_only:
            jail += ["--ro-bind", source, target]
        other = []
        if repo_ro and project_root / ".git" not in hide:
            arguments, other = mask_checkouts(project_root, seat_home)
            jail += arguments
        if hide:
            empty = Path(seat_home) / ".empty"
            empty.touch()
            jail += mask_arguments(hide, empty)
        jail += ["--bind", str(workspace), str(virtual_workspace)]
        staged = [name for name in READ_ONLY_IN_WORKSPACE if (workspace / name).exists()]
        for name in staged:
            jail += ["--ro-bind", str(workspace / name), str(virtual_workspace / name)]
        # A seat's repository is a private clone whose .git sits inside the
        # workspace, so the writable bind above already carries it and
        # nothing of the operator's repository is bound. A run prepared
        # before clones has a linked worktree, whose .git file points into
        # the operator's repository; it is refused rather than half-built.
        tree = workspace / worktrees.REPO
        if worktrees.is_linked(tree):
            raise RuntimeError(f"{tree} is a linked git worktree from a run prepared before "
                               "seats got private clones, and the enforced jail no longer binds "
                               "the operator's .git; `convene prepare` the plan again")
        env = base_environment()
        env["HOME"] = str(home)
        env.update(harness.private_env(virtual_harness_home))
        env.update(harness.credential_env(real))
        bus, pass_fds = None, ()
        if harness.bus_names:
            bus = self._start_bus(harness.bus_names, seat_home)
            runtime = Path(f"/run/user/{os.getuid()}")
            jail += ["--size", str(64 * 1024 ** 2), "--tmpfs", str(runtime),
                     "--ro-bind", str(bus["socket"]), str(runtime / "bus"),
                     "--sync-fd", str(bus["fd"])]
            env["XDG_RUNTIME_DIR"] = str(runtime)
            env["DBUS_SESSION_BUS_ADDRESS"] = f"unix:path={runtime / 'bus'}"
            pass_fds = (bus["fd"],)
        chdir = self.place(workspace, start_in).cwd
        jail += ["--chdir", chdir, "--setenv", "PWD", chdir, "--unsetenv", "OLDPWD"]
        launch = Launch(jail + list(argv), env, str(workspace), {
            "tier": "enforced", "enforced": True, "backend": "bwrap",
            "backend_version": version(),
            "root_read_only": [str(t) for t in trees],
            "root_symlinks": [f"{target} -> {link}" for op, link, target in root
                              if op == "--symlink"],
            "namespaces": [flag.removeprefix("--unshare-").removesuffix("-try")
                           for flag in NAMESPACES],
            "dev": "minimal", "tmpfs_bytes": TMPFS_BYTES, "blanked": blanked,
            "read_only_binds": [t for _, t in read_only],
            "writable": [str(virtual_workspace)], "read_only_in_workspace":
            [str(virtual_workspace / n) for n in staged],
            "harness_home": str(virtual_harness_home), "harness_home_source": str(private),
            "harness_home_overlay": overlay,
            "chdir": chdir, "workspace": str(virtual_workspace),
            "repository_read_only": str(project_root) if repo_ro else None,
            "repository_git_dirs": [str(p) for p in git_dirs],
            "repository_other_checkouts": {
                "hidden": [str(p) for p in other],
                "still_shared": "the object store, refs and stash: a stash made in any checkout, "
                                "and by its object id a file staged in one"} if other else None,
            "repository_hidden": [str(p) for p in hide],
            "session_bus": None if bus is None else
            {"names": list(harness.bus_names), "proxy": BUS_PROXY, "filtered": True},
            "note": "the root is an allow-list of system trees bound read-only, so the "
                    "operator's home, network shares and removable media do not exist "
                    "inside; the home is a tmpfs and only the private harness home, the "
                    "launcher, credentials and the declared workspace are bound back; "
                    "the runtime directory and its session bus are absent"
                    + ("" if bus is None else
                       " except for a proxied bus filtered to the names listed")},
            pass_fds)
        if bus is not None:
            bus["launch"] = launch
        return launch

    def _start_bus(self, names, seat_home):
        """A filtered session bus for the jail, ready before this returns.

        The proxy writes a byte to its `--fd` when it listens and exits when
        every reader of that pipe is gone. bwrap holds the read end through
        `--sync-fd`, so the proxy lives exactly as long as the jail.
        """
        reason = bus_proxy_missing()
        if reason:
            raise RuntimeError(reason)
        address = host_bus_address()
        socket_dir = bus_socket_dir()
        socket = socket_dir / "bus"
        if len(str(socket).encode()) > 107:
            shutil.rmtree(socket_dir, ignore_errors=True)
            raise RuntimeError(f"socket path {socket} exceeds 107 bytes; set XDG_RUNTIME_DIR "
                               "to a shorter directory")
        reader, writer = os.pipe()
        argv = [BUS_PROXY, f"--fd={writer}", address, str(socket), "--filter"]
        argv += [f"--talk={name}" for name in names]
        try:
            proc = subprocess.Popen(argv, pass_fds=(writer,), stdin=subprocess.DEVNULL,
                                    stderr=subprocess.PIPE)
        except OSError:
            os.close(reader)
            os.close(writer)
            shutil.rmtree(socket_dir, ignore_errors=True)
            raise
        os.close(writer)
        # Written before the proxy is known to be ready, so a sweep can tell
        # this directory's owner apart from a dead one from the start.
        (socket_dir / BUS_OWNER).write_text(json.dumps(
            {"pid": proc.pid, "identity": platform.process_identity(proc.pid)}))
        ready, _, _ = select.select([reader], [], [], BUS_READY_SECONDS)
        if not ready or os.read(reader, 1) == b"":
            os.close(reader)
            proc.kill()
            error = (proc.communicate()[1] or b"").decode(errors="replace").strip()
            shutil.rmtree(socket_dir, ignore_errors=True)
            raise RuntimeError(f"{BUS_PROXY} did not come up on {socket}"
                               + (f": {error}" if error else ""))
        bus = {"process": proc, "fd": reader, "socket": socket, "dir": socket_dir,
               "launch": None}
        self._buses[str(seat_home)] = bus
        return bus

    def finish(self, harness, seat_home):
        """Reap the bus proxy and remove the mount-point stubs the binds leave.

        bwrap creates the target of a file bind inside the private home; after
        the jail exits that is a zero-byte `auth.json` that reads as a staged
        login to anyone listing the directory. Only an empty file is removed:
        a non-empty one was written by something else and is kept visible.
        """
        bus = self._buses.pop(str(seat_home), None)
        if bus is not None:
            # Idempotent: the runner released the pipe once the jail held it.
            # A launch that never happened still holds it here, and the proxy
            # waits for exactly this close.
            if bus["launch"] is not None:
                bus["launch"].release()
            else:
                os.close(bus["fd"])
            try:
                bus["process"].wait(timeout=BUS_READY_SECONDS)
            except subprocess.TimeoutExpired:
                bus["process"].kill()
                bus["process"].wait()
            bus["process"].stderr.close()
            shutil.rmtree(bus["dir"], ignore_errors=True)
        real = harness.real_home()
        private = self.home(harness, seat_home)
        for file in harness.credential_files(real):
            stub = private / file.relative_to(real)
            if stub.is_file() and not stub.is_symlink() and stub.stat().st_size == 0:
                stub.unlink()
