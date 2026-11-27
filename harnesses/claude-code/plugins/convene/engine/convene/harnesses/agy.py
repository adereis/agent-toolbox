"""Antigravity (`agy`) as a seat.

The least confinable of the three harnesses: it exposes no tool
allow-list, no setting-source switch, no context ceiling and no variable
that relocates its home. A seat here therefore always runs with write
tools, its filesystem access is audited from the transcript rather than
enforced by a flag, compaction can only be detected, and the private home
exists only inside the enforced jail, where `~/.gemini` is bound from the
seat's private directory. `private-home` is refused by name.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

from convene import quota
from convene.harnesses import (Capabilities, Harness, _tokens, families, granted, guard_text,
                               is_family, newest_in_family)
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
        return {}

    def credited_model(self, served):
        # A slug carries the turn's effort (`gemini-4-argon-medium`), which is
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
                             "family such as neon, carbon, hydrogen or argon")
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
        real_home = Path(real_home)
        optional = [real_home / name for name in ("google_accounts.json", "installation_id")
                    if (real_home / name).exists()]
        return [real_home / "oauth_creds.json", *optional]

    def credential_env(self, real_home, environ=None):
        if not (Path(real_home) / "oauth_creds.json").exists():
            raise RuntimeError(f"no Antigravity login at {real_home}/oauth_creds.json; run `agy` "
                               "once to log in")
        return {}

    def stage_credentials(self, home, real_home):
        raise RuntimeError("agy has no private-home tier: nothing relocates ~/.gemini; use "
                           "isolation = \"enforced\" (Linux, bubblewrap) or \"none\"")

    def unstage_credentials(self, home):
        return None

    def command(self, seat, mode, session_id, prompt, cwd):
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
        if len(results) != 1 or len(ids) != 1:
            raise RuntimeError("agy has no unique completed result")
        result = results[0]
        if result.get("status") not in DONE:
            raise RuntimeError(f"agy result status {result.get('status')!r}: "
                               f"{str(result.get('error') or result.get('response') or '')[:200]}")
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
        self._audit(seat, record, calls)
        if not answer.strip():
            raise RuntimeError("empty completed answer")
        return {
            "session_id": sid, "model": model, "requested_model": seat["model"],
            "model_evidence": evidence, "effort": seat["effort"],
            "effort_evidence": "CLI selection", "usage": usage, "tool_calls": len(calls),
            "tools_used": sorted({c["name"] for c in calls}),
            "native_transcripts": [str(paths[0])], "answer": answer,
            "filesystem": "audited from the transcript; agy has no tool allow-list",
        }

    def _audit(self, seat, record, calls):
        """What a flag cannot enforce here, the transcript is checked for."""
        launch = read(record / "launch.json") if (record / "launch.json").exists() else {}
        attestation = launch.get("isolation") or {}
        cwd = attestation.get("chdir") or launch.get("cwd")
        allowed = [Path(os.path.normpath(p)) for p in
                   (cwd, attestation.get("repository_read_only")) if p]
        # `generate_image` writes into the seat's own brain directory inside
        # its private home before the seat copies it to `outbox/`; allow
        # reading from that isolated brain dir when `images` is granted.
        if (granted(seat, "images") and attestation.get("tier") != "none"
                and attestation.get("harness_home")):
            allowed.append(Path(os.path.normpath(attestation["harness_home"]))
                           / "antigravity-cli" / "brain")
        for call in calls:
            name = call["name"]
            if FORBIDDEN_DELEGATION.search(name):
                raise RuntimeError(f"delegation or messaging tool reached the seat: {name}")
            if FORBIDDEN_MCP.search(name) and not granted(seat, "mcp"):
                raise RuntimeError(f"an MCP tool reached the seat: {name}")
            if FORBIDDEN_IMAGES.search(name) and not granted(seat, "images"):
                raise RuntimeError(f"image generation tool reached the seat without the images grant: {name}")
            if FORBIDDEN_WEB.search(name) and not (granted(seat, "web") or seat["tools"] == "research"):
                raise RuntimeError(f"network tool use violates the declared policy: {name}")
            params = call["parameters"] if isinstance(call["parameters"], dict) else {}
            for key, value in params.items():
                if isinstance(value, str) and (
                        any(w in key.lower() for w in ("path", "file", "directory"))
                        or key.lower() == "cwd"):
                    path = Path(value).expanduser()
                    if not path.is_absolute():
                        if not cwd:
                            raise RuntimeError("agy path audit has no declared working directory")
                        path = Path(cwd) / path
                    # The jail also exposes runtime paths such as /etc; its
                    # presence does not make every filesystem call in scope.
                    # Normalize lexically in the seat's namespace, not via
                    # resolve() in the operator's different mount namespace.
                    path = Path(os.path.normpath(path))
                    if not any(path == root or root in path.parents for root in allowed):
                        raise RuntimeError(f"agy reached a path outside the declared workspace: {value}")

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
