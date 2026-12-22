"""Freezing materials into a seat's workspace.

Materials are copied, never linked, and hashed once staged. A filename
carrying a model id, an author or a verdict puts that in the room, so seats
are shown a label when the plan gives one. Instruction files never travel
as materials: a staged AGENTS.md is a prompt injection with a filename.

A material's source may be relative to the project (or, with
`relative_to = "plan"`, to the plan), absolute, or home-relative, because
host files outside the project are a normal input: renders in a
scratchpad, a diff in `~/tmp`. It lands under `materials/` at its `path`
when that is relative, else at its `as`, else under its own name. A
directory expands to every file under it, at the same relative paths,
skipping hidden entries; a folder of screenshots is one entry.
"""

from __future__ import annotations

import fnmatch
import os
import re
from pathlib import Path, PurePosixPath

from convene.storage import relative

FORBIDDEN_PARTS = {"AGENTS.md", "CLAUDE.md", "CODEX.md", "GEMINI.md", ".claude", ".codex",
                   ".convene", ".gemini"}
# Files a seat looks at rather than reads as text. Told only that a
# screenshot was among its materials, a live Codex seat read the notes
# with `cat` and reviewed the layouts without opening one, so every seat
# is told which files are images, and each harness says how it sees them
# (`Harness.image_text`); Codex gets them attached as well.
IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp", ".gif")


def is_image(path):
    return PurePosixPath(str(path)).suffix.lower() in IMAGE_SUFFIXES


def images(paths):
    """The staged paths among ``paths`` that are images, in order."""
    return [p for p in paths if is_image(p)]


def _staged_name(value):
    """The relative path under `materials/` an entry lands at."""
    try:
        staged = relative(value)
    except ValueError:
        raise ValueError(
            f"a material lands under materials/ at a plain relative path, and {value!r} is "
            "not one; give the entry `as = \"NAME\"` for where it lands (its source may "
            "stay absolute or home-relative)") from None
    if any(part in FORBIDDEN_PARTS for part in staged.parts):
        raise ValueError(f"instruction files never travel as materials: {staged}")
    return staged


def _source(item, plan_dir, project_root):
    """The host path an entry copies from, and the relative name it lands at."""
    source_path = Path(str(item.get("source", item["path"]))).expanduser()
    base = Path(plan_dir) if item.get("relative_to") == "plan" else Path(project_root)
    physical = source_path if source_path.is_absolute() else base / source_path
    if "as" in item:
        name = item["as"]
    elif "source" in item or not Path(str(item["path"])).expanduser().is_absolute():
        name = item["path"]
    else:
        # An absolute path names a host file, not a place under materials/;
        # it lands under its own name.
        name = physical.name
    return Path(os.path.normpath(physical)), str(name)


def entries(item, plan_dir, project_root):
    """Normalize one material entry to a list of {path, label, source, content}.

    A file is one entry; a directory is one per file under it.
    """
    if isinstance(item, str):
        item = {"path": item}
    if not isinstance(item, dict) or "path" not in item and "text" not in item:
        raise ValueError(f"a material needs a path or text: {item!r}")
    label = item.get("label")
    if label is not None and (not isinstance(label, str) or not label.strip()):
        raise ValueError(f"material label must be text: {item.get('path')!r}")
    if "text" in item:
        staged = _staged_name(item.get("as", item["path"]))
        return [{"path": str(staged), "label": label, "source": {"kind": "inline"},
                 "content": str(item["text"]).encode("utf-8")}]
    physical, name = _source(item, plan_dir, project_root)
    staged = _staged_name(name)
    if physical.is_symlink():
        raise ValueError(f"material source is a symlink: {physical}; name the file it "
                         "points to")
    if physical.is_file():
        return [{"path": str(staged), "label": label,
                 "source": {"kind": "file", "path": str(physical)},
                 "content": physical.read_bytes()}]
    if not physical.is_dir():
        raise ValueError(f"material not found: {physical}")
    out = []
    for directory, dirs, files in os.walk(physical):
        dirs[:] = sorted(d for d in dirs if not d.startswith("."))
        for file in sorted(f for f in files if not f.startswith(".")):
            path = Path(directory) / file
            rel = path.relative_to(physical)
            if path.is_symlink():
                raise ValueError(f"material {physical} holds a symlink, {rel}; a staged "
                                 "tree is copied, never linked, so list its files instead")
            if not path.is_file():
                continue
            out.append({"path": str(_staged_name(str(staged / rel))),
                        "label": f"{label}, {rel}" if label else None,
                        "source": {"kind": "file", "path": str(path),
                                   "directory": str(physical), "directory_as": str(staged)},
                        "content": path.read_bytes()})
    if not out:
        raise ValueError(f"material directory {physical} holds no files (hidden ones are "
                         "skipped)")
    return out


def check_unique(staged):
    """Refuse two entries landing on one path, or a file where a folder goes.

    `stage` writes in order, so a second file of the same name would
    silently replace the first: two screenshots called `home.png` from two
    folders is the usual way to get there.
    """
    seen = {}
    for item in staged:
        path = str(PurePosixPath(item["path"]))
        if path in seen:
            raise ValueError(f"two materials land at materials/{path} ({seen[path]} and "
                             f"{_origin(item)}); give one of them `as = \"NAME\"`")
        seen[path] = _origin(item)
    for name in seen:
        for parent in PurePosixPath(name).parents:
            if str(parent) in seen:
                raise ValueError(f"materials/{parent} is a file and also the folder of "
                                 f"materials/{name}; give one of them `as = \"NAME\"`")


def _origin(item):
    return (item.get("source") or {}).get("path") or "inline text"


# Commands that name a file without showing what is in it, or search it.
NOT_READING = {"ls", "find", "stat", "wc", "file", "tree", "du", "test", "[", "echo", "grep", "rg",
               "sha256sum", "md5sum"}


def _braces(word):
    """`ch{1,2}.md` as the shell expands it."""
    match = re.search(r"\{([^{}]*,[^{}]*)\}", word)
    if not match:
        return [word]
    return [out for part in match[1].split(",")
            for out in _braces(word[:match.start()] + part + word[match.end():])]


def _names(path, pattern):
    """Whether a shell glob names `path`: `*` stays inside one folder, and only
    a pattern that starts a name with a dot matches a hidden one."""
    parts, globs = path.split("/"), pattern.split("/")
    return len(parts) == len(globs) and all(
        fnmatch.fnmatchcase(part, glob) and (part[0] != "." or glob[:1] == ".")
        for part, glob in zip(parts, globs))


def _complaint(names, output):
    """Whether a command's output says it could not read one of `names`."""
    one = "(?:" + "|".join(re.escape(name) for name in names if name) + ")"
    return re.search(rf"{one}['\"’]?(?: for reading)?: (?:No such file|Permission denied)"
                     rf"|No such file or directory: \W{{1,3}}\S*?{one}", output)


def opened(paths, files, commands, workspace):
    """The staged ``paths`` one turn's tool calls opened, in order.

    ``paths`` are the materials that turn had, ``files`` the paths its
    file-reading tool read, and ``commands`` its shell commands (or code
    that runs them), each with its output. ``workspace`` is the directory
    holding `materials/`, so another folder of that name is not taken for
    it. A path counts where it is named, or matched by a glob, by a command
    that is not one that only lists or searches, unless the output says it
    could not be read. This is read from the calls, not from the filesystem:
    it cannot say a file was read to its end, and a loop over names built at
    run time escapes it.
    """
    def under(word):
        """The part of `word` below the seat's `materials/`, or None."""
        head, found, rest = word.partition("materials/")
        if word.startswith(f"{workspace}/materials/"):
            head, rest = "", word.removeprefix(f"{workspace}/materials/")
        # A variable or `~` cannot be resolved here, and is given the benefit.
        if not found or head not in ("", "./") and head[0] not in "$~":
            return None
        return os.path.normpath(rest) if rest else ""

    hits = {under(str(f)) for f in files}
    for command, output in commands:
        command = command.replace("\\n", "\n")
        inside = None
        for segment in re.split(r"&&|\|\||[;|\n]", command):
            moved = re.search(r"\bcd\s+['\"]?([^\s;&|'\"]+)", segment)
            if moved:
                inside = under(moved[1].rstrip("/") + "/")
                continue
            listing = False
            for word in (w for part in re.split(r"[\s'\"`()<>=]+", segment) for w in _braces(part)):
                word = word.rstrip(",:")
                if os.path.basename(word) in NOT_READING:
                    listing = True
                elif word and not listing:
                    name = under(word)
                    if name is None and inside is not None and word[0] not in "/$~":
                        name = os.path.normpath(os.path.join(inside, word))
                    if name:
                        hits |= {p for p in paths if (p == name or _names(p, name))
                                 and not _complaint({p, word}, output)}
    return [p for p in paths if p in hits]


def stage(staged, directory):
    """Write staged entries under `directory`; returns the list without bytes."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    listed = []
    for item in staged:
        target = directory / item["path"]
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(item["content"])
        listed.append({k: v for k, v in item.items() if k != "content"})
    return listed


def listing(staged):
    """The materials as a seat is told about them: label first, path second.

    An image is marked as one, so the seat knows to look at it.
    """
    lines = []
    for item in staged:
        shown, image = f"materials/{item['path']}", is_image(item["path"])
        if item.get("label"):
            lines.append(f"- {item['label']} ({shown}{', image' if image else ''})")
        else:
            lines.append(f"- {shown}{' (image)' if image else ''}")
    return "\n".join(lines)
