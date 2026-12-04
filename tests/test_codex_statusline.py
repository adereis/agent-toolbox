"""Exercise the native footer's stdio provider with synthetic thread states."""

import json
from pathlib import Path
import subprocess
import sys
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "harnesses/codex/scripts/codex-statusline.py"


class StatuslineTests(unittest.TestCase):
    def test_discovery_and_reads_use_the_displayed_thread(self):
        uri = "ui://toolbox-statusline/footer"
        state = {
            "thread": {
                "model": {"display_name": "Demo Model", "reasoning_level": "high"},
                "usage": {"context": {"used_percentage": 54, "context_window_size": 828400,
                                      "used_tokens": 447336}},
            },
            "account": {"rate_limits": [{"limit_id": "codex", "primary_limit": {"used_percent": 10},
                                         "secondary_limit": {"used_percent": 81}}]},
        }
        next_state = {"thread": {"model": {"display_name": "Other Model"}}}
        requests = [("initialize", {}), ("tools/list", {}), *[
            ("resources/read", {"uri": uri, "_meta": {"com.openai/codex-statusline-state": snapshot}})
            for snapshot in (state, next_state)
        ], ("resources/read", {"uri": "ui://wrong"})]
        messages = [{"jsonrpc": "2.0", "method": "notifications/initialized"}]
        messages.extend({"jsonrpc": "2.0", "id": i, "method": method, "params": params}
                        for i, (method, params) in enumerate(requests))
        run = subprocess.run([sys.executable, str(SCRIPT)], check=True, text=True, capture_output=True, timeout=5,
                             input="".join(json.dumps(message) + "\n" for message in messages))
        init, inventory, first, second, error = [json.loads(line) for line in run.stdout.splitlines()]
        self.assertEqual(init["result"]["protocolVersion"], "2025-06-18")
        entry, = inventory["result"]["tools"][0]["_meta"]["openai/ui"]["entrypoints"]
        self.assertEqual(entry, {"type": "statusline", "resourceUri": uri})
        self.assertEqual(error["error"]["code"], -32602)

        def read(reply):
            resource, = reply["result"]["contents"]
            self.assertEqual(resource["mimeType"], "application/json")
            tree = json.loads(resource["text"])
            self.assertEqual(tree["props"]["wrap"], "wrap")
            columns = {}
            for column in tree["children"]:
                self.assertEqual(column["type"], "col")
                header, value = column["children"]
                columns[header["children"][0]] = (value["children"][0], value["props"]["color"])
            return columns

        columns = read(first)
        self.assertEqual(list(columns), ["model", "effort", "context", "limit", "tokens", "quota", "week"])
        self.assertEqual(columns["context"], ("54%", "yellow"))
        self.assertEqual(columns["limit"], ("828,400", "cyan"))
        self.assertEqual(columns["week"], ("81%", "red"))
        self.assertEqual(read(second), {"model": ("Other Model", "green")})
