"""Antigravity (`agy`) as a seat.

The least confinable of the three harnesses: it exposes no tool
allow-list, no setting-source switch, no numeric context ceiling and no
variable that relocates its home. A seat here therefore always runs with
write tools, its filesystem access is audited from the transcript rather
than enforced by a flag, and the private home exists only inside the
enforced jail, where `~/.gemini` is bound from the seat's private
directory. `private-home` is refused by name. Since agy 1.5.15 the
compaction threshold can be raised to the model's whole window through
`AGY_CLI_AUTO_COMPACT_OVERRIDE`, which the jailed seat's environment sets;
the plan still records compaction as detected, since nothing verifies the
setting was honored, and the transcript is read for a checkpoint, agy's
name for a compaction, after every turn.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from datetime import datetime
from pathlib import Path

from convene import quota
from convene.harnesses import (Capabilities, Harness, _tokens, closed_tools_used, families,
                               guard_text, is_family, newest_in_family, result_text)
from convene.observe import native_rows
from convene.storage import read, rows

TRANSCRIPT = "antigravity-cli/brain/{sid}/.system_generated/logs/transcript_full.jsonl"
DONE = ("SUCCESS", "COMPLETED", "DONE")
FORBIDDEN_WEB = re.compile(r"browser|search_web|web_search|google_web_search|read_url|fetch_url", re.I)
FORBIDDEN_MCP = re.compile(r"^mcp|mcp__|call_mcp_tool|^(read|list)_resources?$", re.I)
FORBIDDEN_DELEGATION = re.compile(r"invoke_subagent|run_workflow|^swarm$|send_message|schedule", re.I)
FORBIDDEN_IMAGES = re.compile(r"^generate_image$", re.I)


class Antigravity(Harness):
    name = "agy"
    product = "Antigravity"
    identity_names = ("Antigravity", "Gemini", "Google")
    home_name = ".gemini"
    # What a seat gets when the plan names no model: a family, never a
    # version. The plan's default effort (high) completes the slug.
    default_model = "neon"
    home_variable = ""  # nothing relocates it; only the jail can give it a private home
    efforts = ("low", "medium", "high", "xhigh", "max")
    capabilities = Capabilities(resume=True, fork=False, json_schema=False,
                                system_prompt=False, window_pinned=False,
                                image_generation=True)
    tool_sets = ("write",)
    # Its token lives in the login keyring, reached over the session bus.
    # The jail proxies this one name in, which still exposes every secret
    # the keyring holds, so the receipt flags it.
    bus_names = ("org.freedesktop.secrets",)
    reserved = {
        "--model": (None, "set model on the seat"), "--effort": (None, "set effort on the seat"),
        "--conversation": (None, "the engine owns sessions"),
        "--resume": (None, "the engine owns sessions"), "-r": (None, "the engine owns sessions"),
        "--continue": (None, "the engine owns sessions"), "-c": (None, "the engine owns sessions"),
        "--print": (None, "the engine owns the launch mode"), "-p": (None, "the engine owns the launch mode"),
        "--prompt": (None, "the engine owns the launch mode"),
        "--prompt-interactive": (None, "the engine owns the launch mode"),
        "-i": (None, "the engine owns the launch mode"),
        "--remote-agent": (None, "the engine owns the launch mode"),
        "--remote-control": (None, "the engine owns the launch mode"),
        "--output-format": (None, "the engine owns the stream"),
        "--input-format": (None, "the engine owns the stream"),
    }

    def private_env(self, home):
        # Nothing relocates the home; what the seat's environment can carry
        # is the compaction threshold, at the model's whole window.
        return {"AGY_CLI_AUTO_COMPACT_OVERRIDE": "100%"}

    def image_text(self):
        return ("The files marked image above are pictures. Open each one with your view_file "
                "tool, which shows it to you, and look at every one before you answer; a file "
                "name is not a description of what it shows.")

    def credited_model(self, served):
        # A slug carries the turn's effort (`gemini-4-neon-medium`), which is
        # a setting of the turn, not part of the model's API id.
        return re.sub(r"-(" + "|".join(self.efforts) + r")$", "", super().credited_model(served))

    def models(self, timeout=45):
        """The slugs `agy models` lists, or None when the lookup fails."""
        try:
            result = subprocess.run(["agy", "models"], capture_output=True, text=True,
                                    timeout=timeout, check=False)
        except (OSError, subprocess.TimeoutExpired):
            return None
        if result.returncode:
            return None
        out = []
        for raw in result.stdout.split("\n"):
            line = raw.rsplit("\r", 1)[-1]
            if line.strip() and not line.startswith(("Fetching", " ")):
                out.append(line.split()[0])
        return out

    def resolve(self, model, effort, environ=None):
        if effort not in self.efforts:
            raise ValueError(f"agy effort must be one of {', '.join(self.efforts)}: {effort!r}")
        model = "-".join(_tokens(model))
        if not model:
            raise ValueError("agy model must not be empty")
        if "orchestrator" in model:
            raise ValueError(f"agy model {model!r} runs a two-model planner and executor, "
                             "so its receipt cannot name one served model; name a model "
                             "family such as neon, carbon or hydrogen")
        available = self.models()
        out = {"model": model, "effort": effort, "context_window": None,
               "model_evidence": "stream init or result model"}
        if available is None:
            if is_family(model):
                raise ValueError(f"agy model {model!r} is a family, and resolving it needs "
                                 "`agy models`, which did not answer; name an exact slug")
            out["catalog"] = "agy models did not answer; the model is taken as written"
            return out
        # A slug carries its effort as a suffix (`gemini-4-neon-high`); the
        # family is resolved on the model with the suffix taken off.
        # Orchestrator rows combine a planner and an executor, never one model.
        single = [s for s in available if "orchestrator" not in s]
        suffix = re.compile(r"-(" + "|".join(self.efforts) + r")$")
        bases = sorted({suffix.sub("", s) for s in single})
        if model not in single and is_family(model):
            model = newest_in_family(model, bases) or model
        if model not in single and f"{model}-{effort}" in single:
            model = f"{model}-{effort}"
        if model not in single:
            offered = sorted(m.group(1) for s in single
                             if (m := suffix.search(s)) and suffix.sub("", s) == model)
            if offered:
                raise ValueError(f"agy offers {model} at efforts {', '.join(offered)}, "
                                 f"not {effort!r}")
            raise ValueError(f"agy does not list {model!r}; it offers the families "
                             f"{', '.join(families(bases))}, which resolve to their newest "
                             "version, or an exact slug from `agy models`")
        if m := suffix.search(model):
            effort = m.group(1)
        out.update(model=model, effort=effort, catalog="agy models")
        return out

    def prepare_home(self, home):
        Path(home).mkdir(parents=True, exist_ok=True)

    def credential_files(self, real_home):
        # Bound read-only where a machine has them, at launch, so a sign-in
        # made after prepare reaches the seat. agy keeps its login in the
        # login keyring, reached over the session bus the jail proxies in.
        # When the keyring cannot be read (seen on 1.5.29 with oo7-daemon:
        # "Unknown object '/org/freedesktop/secrets/prompt/p0'") it falls
        # back to `antigravity-cli/antigravity-oauth-token`, and a jail
        # without that file reads as signed out. A seat that refreshes the
        # token cannot save it back and goes on with the refreshed copy in
        # memory; Google keeps the refresh token, so the operator's stays
        # good. The other names are what the Gemini CLI it grew out of
        # left behind.
        real_home = Path(real_home)
        return [real_home / name
                for name in ("oauth_creds.json", "google_accounts.json", "installation_id",
                             "antigravity-cli/antigravity-oauth-token")
                if (real_home / name).exists()]

    def credential_env(self, real_home, environ=None):
        # No file proves a keyring login, so none is required: a seat that is
        # not logged in fails at its first turn with agy's own message.
        # Requiring `oauth_creds.json` refused every agy seat on a machine
        # whose agy answered fine.
        return {}

    def credential_status(self, real_home):
        # No file shows a keyring login, so the doctor asks agy. `agy usage`
        # reads the account's quota without calling a model; with no login it
        # refuses ("Please sign in to view account usage", seen on 1.5.24).
        # It reaches the network, as the `--model` probe does.
        from convene.doctor import first_line
        try:
            result = subprocess.run([self.name, "usage"], capture_output=True, text=True,
                                    timeout=60, stdin=subprocess.DEVNULL)
        except (OSError, subprocess.TimeoutExpired) as exc:
            return f"unconfirmed: `agy usage` did not run ({exc})"
        if result.returncode == 0:
            return "confirmed (`agy usage` read the account)"
        out = (result.stdout or "") + (result.stderr or "")
        said = first_line(out)
        if "sign in" in out.lower():
            return f"missing: agy is not signed in; run `agy` once to log in ({said})"
        return f"unconfirmed: `agy usage` exited {result.returncode}" + (f": {said}" if said else "")

    def preflight(self, seat, argv, launched, home):
        """Ask agy inside the seat's own wrapper whether it is signed in.

        A login the host has can still be missing where the seat runs: a
        keyring the jail's bus cannot read, a token file the jail does not
        bind. Then the turn ends in under a second with "authentication
        required" and no conversation, which reads as a broken receipt.
        `agy usage` reads the account without calling a model, so a seat
        that is signed out is refused before its turn, with the fix. A
        check that cannot reach a verdict (no network, a timeout) lets the
        turn run and is recorded, since the turn itself will say more.
        """
        from convene.doctor import first_line
        wrapper = launched.argv[: len(launched.argv) - len(argv)]
        try:
            result = subprocess.run([*wrapper, self.name, "usage"], capture_output=True,
                                    text=True, timeout=90, env=launched.env, cwd=launched.cwd,
                                    pass_fds=launched.pass_fds, stdin=subprocess.DEVNULL)
        except (OSError, subprocess.TimeoutExpired) as exc:
            return {"login": f"unconfirmed: `agy usage` did not finish in the seat ({exc})"}
        if result.returncode == 0:
            return {"login": "confirmed in the seat (`agy usage` read the account)",
                    "quota_left": self._quota_left(result.stdout, seat["model"])}
        out = (result.stdout or "") + (result.stderr or "")
        said = first_line(out)
        if re.search(r"sign in|log in|authenticat|not logged", out, re.I):
            raise RuntimeError(
                f"agy is not signed in where this seat runs: `agy usage` there said "
                f"\"{said}\". It was refused before its turn and no model was called. agy "
                "keeps its login in the login keyring, or in "
                "~/.gemini/antigravity-cli/antigravity-oauth-token when the keyring cannot "
                "be read, and the seat gets both. Run `agy` once to sign in, check "
                "`convene doctor`, and run the round again; `convene doctor --live agy` "
                "compares a jailed turn with an unjailed one")
        return {"login": f"unconfirmed: `agy usage` exited {result.returncode} in the seat"
                         + (f": {said}" if said else "")}

    def _quota_left(self, said, model):
        """The rows of `agy usage` for the model's own quota group.

        Tab-separated: the group, `Weekly Limit Remaining`, `59%` and, once
        some is used, the reset as an ISO time. Gemini models share one
        group and the other vendors' models another.
        """
        out = []
        for line in said.splitlines():
            cells = line.split("\t")
            left = re.fullmatch(r"(\d+(?:\.\d+)?)%", cells[2].strip()) if len(cells) > 2 else None
            if left and cells[0].startswith("Gemini") == model.startswith("gemini"):
                try:
                    resets = int(datetime.fromisoformat(cells[3].strip()).timestamp())
                except (IndexError, ValueError, OverflowError):
                    resets = None
                name = cells[1].strip().removesuffix(" Limit Remaining").lower()
                out.append(quota.window({"five hour": "5-hour"}.get(name, name), left[1], resets))
        return out

    def stage_credentials(self, home, real_home):
        raise RuntimeError("agy has no private-home tier: nothing relocates ~/.gemini; use "
                           "isolation = \"enforced\" (Linux, bubblewrap) or \"none\"")

    def unstage_credentials(self, home):
        return None

    def command(self, seat, mode, session_id, prompt, place):
        prompt = prompt + guard_text(seat)
        args = ["stdbuf", "-oL", "-eL"] if shutil.which("stdbuf") else []
        args += ["agy", "--print=", "--input-format", "stream-json", "--output-format",
                 "stream-json", "--model", seat["model"], "--effort", seat["effort"],
                 "--disable-slash-commands", "--print-timeout", "60m",
                 "--dangerously-skip-permissions"]
        if mode == "fork":
            raise ValueError("agy exposes no native fork")
        if mode != "start":
            args += ["--conversation", session_id]
        for directory in seat.get("dirs") or []:
            # A trusted seat's own working directories, added to its workspace.
            args += ["--add-dir", directory]
        args += list(seat.get("args") or [])
        import json
        payload = json.dumps({"event": "user", "message": {
            "role": "user", "content": [{"type": "text", "text": prompt}]}}) + "\n"
        return args, payload.encode("utf-8")

    def session_paths(self, home, session_id):
        return sorted(Path(home).glob(TRANSCRIPT.format(sid=session_id)))

    def classify_stop(self, record):
        return quota.classify("agy", record)

    def receipt(self, seat, record, home, expected_session=None):
        record = Path(record)
        stream = rows(record / "events.jsonl")
        results = [r["result"] for r in stream if r.get("event") == "result"]
        ids = {cid for r in stream
               if (cid := r.get("conversation_id") or (r.get("result") or {}).get("conversation_id"))}
        if len(results) == 1 and results[0].get("status") not in DONE:
            # A turn agy refused before it opened a conversation (no login,
            # an unknown model) has a result and no id; its own error is the
            # reason, not the missing id.
            result = results[0]
            said = str(result.get("error") or result.get("response") or "")[:200]
            hint = ("; agy was not signed in where the seat ran, so run `agy` once to sign in "
                    "and check `convene doctor`" if re.search(r"authenticat|sign in|log in",
                                                               said, re.I) else "")
            raise RuntimeError(f"agy result status {result.get('status')!r}: {said}{hint}")
        if len(results) != 1 or len(ids) != 1:
            raise RuntimeError("agy has no unique completed result")
        result = results[0]
        sid = ids.pop()
        if expected_session and sid != expected_session:
            raise RuntimeError(f"resume landed in conversation {sid}, not {expected_session}")
        evidence = "result.model in the stream" if result.get("model") else "init.model in the stream"
        model = result.get("model") or next(
            (r.get("init", {}).get("model") for r in stream if r.get("event") == "init"), None)
        if model != seat["model"]:
            raise RuntimeError(f"agy served {model!r}, requested {seat['model']!r}")
        answer = result.get("response", "") or ""
        usage = result.get("usage")
        paths = self.session_paths(home, sid)
        if len(paths) != 1:
            raise RuntimeError(f"expected one native agy transcript for {sid}, found {len(paths)}")
        calls = []
        for row in stream:
            step = row.get("step_update") or {}
            if step.get("step_type") == "tool" and step.get("state") == "ACTIVE":
                calls.append({"name": step.get("tool_name") or "",
                              "parameters": (step.get("tool_info") or {}).get("parameters") or {}})
        warnings = self._audit(seat, record, calls, sid)
        if not answer.strip():
            raise RuntimeError("empty completed answer")
        return {
            "session_id": sid, "model": model, "requested_model": seat["model"],
            "model_evidence": evidence, "effort": seat["effort"],
            "effort_evidence": "CLI selection", "usage": usage, "tool_calls": len(calls),
            "tools_used": sorted({c["name"] for c in calls}),
            "native_transcripts": [str(paths[0])], "answer": answer,
            "filesystem": "audited from the transcript; agy has no tool allow-list",
            "warnings": warnings,
        }

    def file_access(self, record, native=()):
        files, commands = [], []
        for row in native_rows(Path(record) / "events.jsonl"):
            step = row.get("step_update") or {}
            info = step.get("tool_info") or {}
            given = info.get("parameters")
            # A step is reported as it starts and again when it is done.
            if (step.get("step_type") != "tool" or step.get("state") not in DONE
                    or not isinstance(given, dict)):
                continue
            output = result_text(info.get("output"))
            if re.match(r"(read|view)_file", step.get("tool_name") or ""):
                if not re.match(r"\s*error\b", output, re.I):
                    files += [v for v in given.values() if isinstance(v, str)]
            elif step.get("tool_name") == "run_command":
                commands += [(v, output) for k, v in given.items() if "command" in k.lower()
                             and isinstance(v, str)]
        return files, commands

    def _audit(self, seat, record, calls, session_id):
        """Warnings for what agy's flags cannot close; delegation fails the turn.

        agy has no tool allow-list, so its transcript is read instead. A
        seat is trusted: a closed tool it used, or a path it reached beyond
        its scope, is reported for the reader of its answer and never
        discards that answer. A delegation does, because a sub-agent's work
        would be credited to a model the receipt cannot name.
        """
        launch = read(record / "launch.json") if (record / "launch.json").exists() else {}
        attestation = launch.get("isolation") or {}
        cwd = attestation.get("chdir") or launch.get("cwd")
        allowed = [Path(os.path.normpath(p)) for p in
                   (cwd, attestation.get("repository_read_only")) if p]
        # agy keeps each conversation's working files in its own session
        # directory: long tool output is spilled to `steps/N/output.txt` and
        # read back, and `generate_image` writes there before the seat
        # copies the image to `outbox/`. That directory is the seat's own.
        if attestation.get("workspace"):
            allowed.append(Path(os.path.normpath(attestation["workspace"])))
        # Under context = "full" the seat reads the operator's home and what
        # it links to, which is what that context gives it.
        if seat.get("context") == "full" and attestation.get("harness_home"):
            allowed.append(Path(os.path.normpath(attestation["harness_home"])))
            allowed += [Path(t) for t in
                        (attestation.get("harness_home_overlay") or {}).get("link_targets", [])]
        if attestation.get("harness_home") and session_id:
            allowed.append(Path(os.path.normpath(attestation["harness_home"]))
                           / "antigravity-cli" / "brain" / session_id)
        used, outside = [], []
        for call in calls:
            name = call["name"]
            if FORBIDDEN_DELEGATION.search(name):
                raise RuntimeError(f"delegation or messaging tool reached the seat: {name}; its "
                                   "work would be credited to a model the receipt cannot name")
            used.append(("mcp" if FORBIDDEN_MCP.search(name) else
                         "images" if FORBIDDEN_IMAGES.search(name) else
                         "web" if FORBIDDEN_WEB.search(name) else "tool", name))
            params = call["parameters"] if isinstance(call["parameters"], dict) else {}
            for key, value in params.items():
                if isinstance(value, str) and (
                        any(w in key.lower() for w in ("path", "file", "directory"))
                        or key.lower() == "cwd"):
                    path = Path(value).expanduser()
                    if not path.is_absolute():
                        if not cwd:
                            outside.append(value)
                            continue
                        path = Path(cwd) / path
                    # Normalize lexically in the seat's namespace, not via
                    # resolve() in the operator's different mount namespace.
                    path = Path(os.path.normpath(path))
                    if not any(path == root or root in path.parents for root in allowed):
                        outside.append(value)
        warnings = closed_tools_used(seat, used)
        if outside:
            unique = list(dict.fromkeys(outside))
            shown = ", ".join(unique[:5]) + (f" (+{len(unique) - 5} more)" if len(unique) > 5 else "")
            warnings.append("reached outside its scope (the workspace, the repository and its "
                            f"own session directory): {shown}")
        return warnings

    def usage_totals(self, usage):
        if not isinstance(usage, dict) or not usage:
            return None
        return {"input": usage.get("input_tokens") or 0, "output": usage.get("output_tokens") or 0,
                "reasoning": usage.get("thinking_tokens") or 0,
                "cache_read": usage.get("cache_read_tokens") or 0, "cost_usd": None,
                "cache_inside_input": False}

    @property
    def probes(self):
        from convene.doctor import Probe
        return (Probe("--model", ("-p", "x", "--model", "bogus-model-xyz"),
                      needles=("not recognized", "Available models"), offline=False,
                      why="agy renames its models often and a seat's model is its only receipt"),)
