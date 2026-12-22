"""Tier ``none``: the seat runs in the operator's own harness home."""

from __future__ import annotations

import os
from pathlib import Path

from convene.harnesses import base_environment
from convene.harnesses import Place
from convene.isolation import Launch

# The operator's session bus, as a harness that keeps its login in the
# keyring finds it.
BUS_VARIABLES = ("DBUS_SESSION_BUS_ADDRESS", "XDG_RUNTIME_DIR")


class Unisolated:
    name = "none"

    def available(self):
        return None

    def home(self, harness, seat_home):
        """Where this tier keeps the harness state: the operator's own."""
        return harness.real_home()

    def place(self, workspace, start_in=None):
        """No namespace here: the seat sees every path as the host does."""
        return Place(str(start_in or workspace), str(workspace))

    def wrap(self, argv, *, harness, seat_home, workspace, project_root, repo_ro,
             start_in=None, context="blind", hide=()):
        env = base_environment()
        env["HOME"] = str(Path.home())
        real = harness.real_home()
        if os.environ.get(harness.home_variable):
            env[harness.home_variable] = os.environ[harness.home_variable]
        bus = None
        if harness.bus_names:
            # The login a harness keeps in the keyring is reached over the
            # operator's own session bus, unfiltered: this tier runs the seat
            # as the operator, and the receipt says which bus it was given.
            env.update({k: os.environ[k] for k in BUS_VARIABLES if k in os.environ})
            if any(k in env for k in BUS_VARIABLES):
                bus = {"names": list(harness.bus_names), "proxy": None, "filtered": False}
        return Launch(list(argv), env, str(start_in or workspace), {
            "tier": "none", "enforced": False, "harness_home": str(real),
            "workspace": str(workspace), "chdir": str(start_in or workspace),
            "repository_read_only": None if not repo_ro else
            "by the seat's instructions only; nothing on this tier enforces it",
            "session_bus": bus,
            "note": "the seat runs in the operator's own harness home; project files "
                    "and the operator's memory are reachable, and session files land "
                    "in the operator's history"
                    + ("" if bus is None else "; it has the operator's unfiltered session bus")})
