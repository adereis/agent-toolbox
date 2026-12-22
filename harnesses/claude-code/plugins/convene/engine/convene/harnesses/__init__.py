"""One protocol for every native CLI a seat can run on.

Quirework grew four argv builders for the same three CLIs and they drifted.
Here a harness is one object: it builds the command, says where its private
state lives, finds its own session files, and reads its own receipt. Policy
that is the same for every harness (tool sets, the environment allow-list,
prompt guard lines) lives in this module so it has exactly one definition.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

TOOL_SETS = ("none", "read", "write")
# What a seat can do beyond its tool set, each a plain switch on the seat:
# web search and fetch are on unless closed, image generation is off unless
# opened. They are the caller's choices and recorded as facts.
ABILITIES = {"web": True, "images": False}
MODES = ("start", "resume", "fork")

# How much a seat knows besides its brief, chosen by the caller on every
# run: an unbiased opinion wants `blind`, offloading a task as one would to
# one's own subagent wants `full`. There is no default.
CONTEXTS = {
    "blind": "the brief and its materials only: an independent opinion, a panel, a fanout",
    "project": "also the repository's own instruction files (CLAUDE.md, AGENTS.md, rules): "
               "work that should follow the project's conventions",
    "full": "also the operator's harness home (settings, global instructions, memory, "
            "skills, MCP servers, hooks): offloading a task as to one's own subagent",
}
# What each context opens, by the names the harness adapters close by
# default. Each adapter maps a name to its own flags.
DOORS = {"instructions": ("project", "full"), "settings": ("full",), "mcp": ("full",),
         "hooks": ("full",)}

# What reaches a seat from the operator's environment, and nothing else.
# Credentials are added per harness, per tier, never inherited wholesale.
ENV_ALLOW = ("PATH", "LANG", "LC_ALL", "TERM", "TZ", "HTTPS_PROXY", "HTTP_PROXY",
             "ALL_PROXY", "NO_PROXY", "SSL_CERT_FILE", "SSL_CERT_DIR")

_SEMVER = re.compile(r"(\d+)\.(\d+)\.(\d+)")


@dataclass(frozen=True)
class Place:
    """Where a seat starts and where its own directory is, as the seat sees them.

    A seat whose context loads the repository's instructions starts in the
    repository, so its harness finds them the way it always does; its own
    directory (materials, outbox, board) is then elsewhere.
    """
    cwd: str
    workspace: str

    def outside(self):
        return self.cwd != self.workspace


@dataclass(frozen=True)
class Capabilities:
    resume: bool
    fork: bool
    json_schema: bool
    system_prompt: bool
    window_pinned: bool  # whether compaction can be prevented, not only detected
    image_generation: bool = False


def base_environment(environ=None, extra=()):
    """The allow-list, plus the names a plan passes through on purpose."""
    environ = os.environ if environ is None else environ
    env = {k: environ[k] for k in (*ENV_ALLOW, *extra) if k in environ}
    env.update(USER=environ.get("USER", ""), DISABLE_AUTOUPDATER="1")
    return env


def may_search(seat):
    """Web search and fetch: on by default, closed by `web = false`.

    A seat with `tools = "none"` has no tools at all, so no web either.
    """
    return bool(seat.get("web", ABILITIES["web"])) and seat.get("tools") != "none"


def opened(seat, name):
    """Whether ability or door ``name`` is open on the seat."""
    if name == "web":
        return may_search(seat)
    if name in ABILITIES:
        return bool(seat.get(name, ABILITIES[name]))
    return seat.get("context") in DOORS[name]


# A shell command that fetches from the network. Mentioning a URL is not
# fetching one (`grep -rn https:// docs/`), so only the fetchers count.
NETWORK_COMMAND = re.compile(r"(?:^|[\s;&|(`$])(?:curl|wget)(?=\s|$)")

_CLOSED = {
    "mcp": ("mcp", "used MCP tools it was not given"),
    "web": ("web", "searched or fetched from the web after web was closed"),
    "images": ("images", "generated images without the images ability"),
}


def closed_tools_used(seat, used):
    """Warnings for tool calls outside what the seat was given.

    ``used`` is a list of ``(kind, name)`` pairs, kind being ``mcp``,
    ``web``, ``images`` or ``tool``. A seat is trusted: these are facts to
    read its answer with, never a reason to discard it.
    """
    out, by_kind = [], {}
    for kind, name in used:
        by_kind.setdefault(kind, []).append(name)
    if seat.get("tools") == "none" and used:
        names = sorted({name for _, name in used})
        out.append("used tools under tools = \"none\": " + ", ".join(names))
    for kind, (ability, text) in _CLOSED.items():
        allowed = opened(seat, ability)
        if by_kind.get(kind) and not allowed:
            out.append(f"{text}: " + ", ".join(sorted(set(by_kind[kind]))))
    return out


NO_WEB = "\nUse no web or external services. Work only with the supplied material.\n"
NO_TOOLS = "\nUse no tools. Return your answer directly.\n"


def guard_text(seat):
    """Prompt lines that restate what the flags already closed.

    Flags stop a tool from existing; these stop the model from asking for
    one and reading the refusal as a hint about its situation. A seat with
    the web open hears nothing about it.
    """
    if seat["tools"] == "none":
        return NO_WEB + NO_TOOLS
    return "" if may_search(seat) or opened(seat, "mcp") else NO_WEB


# A plan names a model family (`opus`, `terra`, `neon`) and the engine
# picks the newest member from the harness's own catalog at prepare time, so
# a release needs no code change here. The resolved id is frozen in the plan
# and the receipt; a version number in the name pins it instead.

def _tokens(name):
    return [t for t in re.split(r"[-_\s]+", str(name).strip().lower()) if t]


def _words(name):
    """The family words of a model name: every token that is not a version."""
    return [t for t in _tokens(name) if not t[0].isdigit()]


def _version(name):
    return tuple(int(n) for t in _tokens(name) if t[0].isdigit()
                 for n in re.findall(r"\d+", t))


def is_family(name):
    """Whether a model name names a family rather than a version: no digit."""
    return bool(_tokens(name)) and not re.search(r"\d", str(name))


def families(slugs):
    """The family names a catalog offers, for a refusal to list."""
    return sorted({"-".join(_words(s)) for s in slugs if _words(s)})


def newest_in_family(family, slugs):
    """The newest catalog slug in `family`, or None when nothing matches.

    A slug is in the family when every family word is one of its words.
    Among those, the members with the fewest words win, so `terra` means
    `gpt-5.6-terra` and not a later `gpt-6-terra-mini`. Two different word
    sets left tied are ambiguous, as `gemini` is across Neon, Carbon and
    Hydrogen, and the refusal names them. Inside the family the
    highest version wins.
    """
    wanted = set(_words(family))
    members = [s for s in slugs if wanted <= set(_words(s))]
    if not members:
        return None
    fewest = min(len(_words(s)) for s in members)
    members = [s for s in members if len(_words(s)) == fewest]
    shapes = families(members)
    if len(shapes) > 1:
        raise ValueError(f"model {family!r} names more than one family "
                         f"({', '.join(shapes)}); name one of them")
    return max(members, key=lambda s: (_version(s), s))


def model_text(seat):
    """A seat's model as status prints it: the id, and the family it came from."""
    asked = seat.get("model_requested")
    return f"{seat['model']} (from {asked})" if asked else seat["model"]


def model_matches(expected, actual):
    """Whether the served model id satisfies the requested one."""
    if not actual:
        return False
    if is_family(expected):
        return set(_words(expected)) <= set(_words(actual))
    return actual == expected or bool(re.fullmatch(re.escape(expected) + r"-\d{8}", actual))


def result_text(value):
    """A tool result as text, whether it came as text, blocks or an object."""
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        return value["text"] if isinstance(value.get("text"), str) else json.dumps(value)
    return "\n".join(map(result_text, value)) if isinstance(value, list) else ""


class Harness:
    """Base class; subclasses fill the methods the engine calls."""

    # The model a seat gets when the plan names none. Every harness sets it,
    # as a family rather than a version so it never goes stale; there is no
    # cross-harness default, because a name means nothing outside the
    # catalog that lists it.
    default_model = None

    # Flags the engine owns, or that open a door the seat's context keeps
    # closed. A seat's raw `args` may not carry them: an engine-owned flag
    # would be passed twice with the last one winning, and a door flag would
    # open what the context recorded in the receipt says is closed.
    reserved: dict = {}  # flag -> (door that unlocks it, or None) and a hint
    tool_sets: tuple = TOOL_SETS  # the tool policies this harness can enforce

    def check_args(self, seat):
        for arg in seat.get("args") or []:
            key = arg.split("=", 1)[0]
            for prefix, (unlock, hint) in self.reserved.items():
                if key == prefix or arg.startswith(prefix + "=") or (
                        prefix.endswith(".") and key.startswith(prefix)):
                    if unlock and opened(seat, unlock):
                        break
                    raise ValueError(f"seat {seat['id']!r}: {arg!r} in args: {hint}")

    name = ""
    # The product a commit credits, as in `Assisted-by: Codex (gpt-6.1-sol)`.
    product = ""
    # Proper names of this harness's maker or model line, as prose uses them.
    # A fanout letter that uses one may name its author, and `seal` says so
    # as a lead to read, not proof: "Google the error" matches too, which
    # beats missing "my maker is Google".
    identity_names: tuple = ()
    capabilities: Capabilities
    home_name = ""       # the directory name of the harness's own state dir
    home_variable = ""   # the environment variable that relocates it
    efforts: tuple = ()
    # Session-bus names the CLI must reach to run at all. The enforced jail
    # never binds the raw bus; it proxies exactly these names in and records
    # them in the receipt's `access`. Empty for a CLI that needs none.
    bus_names: tuple = ()

    def served_model(self, record):
        """The model a turn's own stream names, even if the turn failed.

        None where the stream names none or more than one. The engine uses it
        to pin a session whose first turn was cut off before a receipt could
        be written; a harness whose seats already run a frozen exact id needs
        nothing here, because there is nothing to pin.
        """
        return None

    def credited_model(self, served):
        """The model id a commit credits for a served id: the bare API id.

        A context-window suffix such as `[1m]` names a variant, not a model.
        """
        return served.split("[", 1)[0]

    def image_text(self):
        """How a seat with image materials is told to look at them.

        A seat told only a file's name reviews the name: every harness
        says which tool shows it the picture, or that it is attached.
        """
        return ("The files marked image above are pictures. Open each one with your file-reading "
                "tool, which shows it to you, and look at every one before you answer; a file "
                "name is not a description of what it shows.")

    def check_materials(self, seat, paths):
        """Refuse at prepare a staged path this harness cannot be handed.

        ``paths`` are the seat's materials as they land under `materials/`.
        """

    def file_access(self, record, native=()):
        """What a turn's calls read: (paths a file tool read, [(command, output)]).

        Only calls that succeeded. ``record`` holds the turn's stream and
        ``native`` are the rows it added to its session files.
        `staging.opened` matches the result against the materials, so a
        reader who skipped one is seen.
        """
        return [], []

    def preflight(self, seat, argv, launched, home):
        """Receipt fields read before the turn, or a RuntimeError refusing it.

        Runs inside the seat's own wrapper (`launched`), after the tier has
        staged it and before the model is called, so a door the flags failed
        to close is refused without spending the turn. A `warnings` list in
        the result joins the receipt's, and a `quota_left` list (rows of
        `window`, `left_percent`, `resets_at` in epoch seconds) is what
        `min_quota` is held against. A harness whose own stream proves
        what it loaded, as Claude's init row does, needs nothing here.
        """
        return {}

    def installed(self):
        return shutil.which(self.name)

    def version(self):
        try:
            result = subprocess.run([self.name, "--version"], capture_output=True,
                                    text=True, timeout=60)
        except (OSError, subprocess.TimeoutExpired):
            return None
        match = _SEMVER.search(result.stdout or result.stderr or "")
        return match.group(0) if match else None

    def real_home(self, environ=None):
        """The operator's own state directory for this harness."""
        environ = os.environ if environ is None else environ
        configured = environ.get(self.home_variable)
        return Path(configured).expanduser() if configured else Path.home() / self.home_name

    def prepare_full_home(self, private, real):
        """Copy into a `full` seat's private home what its overlay cannot show.

        The overlay shows the operator's harness home; a file the harness
        reads from outside that home is copied here, into the upper layer.
        """

    def masked_in_full(self, real):
        """Files of the operator's home a `full` seat sees replaced, by content.

        A credential that rotates on refresh is masked: a seat refreshing it
        would revoke the copy the operator's own session holds.
        """
        return {}

    def private_env(self, home):
        """Environment that points the harness at a private state directory."""
        return {self.home_variable: str(home)}

    def credential_status(self, real_home):
        """What `convene doctor` says about the operator's login, in a few words.

        The default reads what a seat would be given: the environment the
        harness asks for and the files an enforced jail binds. A harness
        whose login no file shows asks its CLI instead, and says
        `confirmed`, `missing: ...` or `unconfirmed: ...`.
        """
        try:
            self.credential_env(real_home)
        except RuntimeError as exc:
            return str(exc)
        missing = [str(f) for f in self.credential_files(real_home) if not f.exists()]
        return "missing: " + ", ".join(missing) if missing else "present"

    # Subclasses implement:
    #   resolve(model, effort, environ) -> dict with model, effort, evidence
    #   prepare_home(home)              -> None; onboarding state a fresh home needs
    #   credential_files(real_home)     -> [Path]; what an enforced jail binds read-only
    #   credential_env(real_home, environ) -> {name: value} for tiers with no bind
    #   stage_credentials(home, real_home) / unstage_credentials(home)
    #   command(seat, mode, session_id, prompt, cwd) -> (argv, stdin_bytes)
    #   session_paths(home, session_id) -> [Path]
    #   receipt(seat, record, home, expected_session=None) -> dict
    #   preflight(seat, argv, launched, home) -> dict (optional; see above)
    #   credential_status(real_home)    -> str (optional; see above)
    #   usage_totals(usage) -> dict | None
    #   probes -> tuple of doctor.Probe


def registry():
    from convene.harnesses import agy, claude, codex
    return {"claude": claude.Claude(), "codex": codex.Codex(), "agy": agy.Antigravity()}


def get(name):
    harnesses = registry()
    if name not in harnesses:
        raise ValueError(f"unknown harness {name!r}; convene supports {', '.join(harnesses)}")
    return harnesses[name]
