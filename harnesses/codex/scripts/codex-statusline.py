#!/usr/bin/env python3
"""Render a Codex terminal footer from the displayed thread's MCP snapshot."""

from datetime import datetime
import json
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from _statusline import fit_path, format_window, safe_text, shorten, tier_color


URI = "ui://toolbox-statusline/footer"
STATE = "com.openai/codex-statusline-state"
RESOURCE = {"name": "footer", "uri": URI, "mimeType": "application/json"}
TOOL = {
    "name": "statusline",
    "title": "Agent Toolbox status line",
    "description": "Advertise the local Codex footer resource.",
    "inputSchema": {"type": "object", "properties": {}},
    "annotations": {"readOnlyHint": True, "openWorldHint": False},
    "_meta": {"openai/ui": {"entrypoints": [{"type": "statusline", "resourceUri": URI}]}},
}


def git_branch(cwd):
    # The footer has a one-second read deadline. A slow or absent checkout
    # must not stall it. symbolic-ref needs only HEAD, even in a large tree.
    try:
        result = subprocess.run(["git", "-C", cwd, "symbolic-ref", "--quiet", "--short", "HEAD"],
                                capture_output=True, errors="replace", timeout=0.15)
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return None
    return result.stdout.removesuffix("\n") if result.returncode == 0 else None


def render(state):
    thread = state.get("thread", {})
    model = thread.get("model", {})
    usage = thread.get("usage", {})
    context = usage.get("context", {})
    columns = []

    def add(header, value, color, cap=24):
        if value is None or value == "":
            return
        columns.append({"type": "col", "props": {"gap": 0}, "children": [
            {"type": "text", "props": {"color": "status-metadata"}, "children": [header]},
            {"type": "text", "props": {"color": color, "preserveWhitespace": True},
             "children": [shorten(safe_text(value), cap)]},
        ]})

    cwd = thread.get("workspace", {}).get("cwd")
    if cwd:
        home = str(Path.home())
        path = "~" + cwd[len(home):] if cwd == home or cwd.startswith(home + "/") else cwd
        add("workspace", fit_path(safe_text(path), 32), "blue", 32)
        add("branch", git_branch(cwd), "yellow")
    label = model.get("display_name") or model.get("id") or "Codex"
    if tier := model.get("service_tier_display_name"):
        label += f" ({tier})"
    add("model", label, "green", 34)
    add("effort", model.get("reasoning_level"), "magenta")
    percent = context.get("used_percentage")
    if percent is not None:
        add("context", f"{percent:.0f}%", tier_color(percent))
    if window := context.get("context_window_size"):
        add("limit", format_window(window), "cyan")
    if (tokens := context.get("used_tokens")) is not None:
        add("tokens", format_window(tokens), "cyan")
    if (cost := usage.get("cost", {}).get("total_cost_usd")) is not None:
        add("cost", f"${cost:.2f}", "cyan")

    for snapshot in state.get("account", {}).get("rate_limits", []):
        if snapshot.get("limit_id") != "codex":
            continue
        for key, header in (("primary_limit", "quota"), ("secondary_limit", "week")):
            limit = snapshot.get(key)
            if not limit:
                continue
            if key == "primary_limit" and (reset := limit.get("resets_at")):
                header = datetime.fromtimestamp(reset).strftime("↻%H:%M")
            percent = limit["used_percent"]
            add(header, f"{percent:.0f}%", tier_color(percent))
        break
    add("profile", state.get("config", {}).get("profile"), "cyan")
    add("approval", thread.get("approval", {}).get("policy"), "status-mode")
    return {"type": "row", "props": {"gap": 3, "wrap": "wrap"}, "children": columns}


def respond(method, params):
    if method == "initialize":
        return {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}, "resources": {}},
                "serverInfo": {"name": "toolbox-statusline", "version": "1.0"}}
    if method == "ping":
        return {}
    if method == "tools/list":
        return {"tools": [TOOL]}
    if method == "tools/call" and params.get("name") == TOOL["name"]:
        return {"content": [{"type": "text", "text": f"Footer resource: {URI}"}]}
    if method == "resources/list":
        return {"resources": [RESOURCE]}
    if method == "resources/templates/list":
        return {"resourceTemplates": []}
    if method == "resources/read":
        if params.get("uri") != URI:
            raise ValueError("Unknown footer resource")
        state = params.get("_meta", {}).get(STATE, {})
        return {"contents": [{**RESOURCE, "text": json.dumps(render(state), ensure_ascii=False)}]}
    raise NotImplementedError(method)


def main():
    for line in sys.stdin.buffer:
        response = {"jsonrpc": "2.0", "id": None}
        try:
            request = json.loads(line)
            if not isinstance(request, dict) or not isinstance(request.get("method"), str):
                response["error"] = {"code": -32600, "message": "Invalid request"}
            elif "id" not in request:
                continue  # JSON-RPC notifications have no reply.
            else:
                response["id"] = request["id"]
                response["result"] = respond(request["method"], request.get("params", {}))
        except json.JSONDecodeError:
            response["error"] = {"code": -32700, "message": "Parse error"}
        except NotImplementedError:
            response["error"] = {"code": -32601, "message": "Method not found"}
        except (KeyError, TypeError, ValueError, AttributeError, OSError, OverflowError):
            response["error"] = {"code": -32602, "message": "Invalid footer request or snapshot"}
        print(json.dumps(response), flush=True)


if __name__ == "__main__":
    main()
