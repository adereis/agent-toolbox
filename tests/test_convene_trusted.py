"""Trusted seats: run on the host as the operator, chosen on purpose and said so."""

import contextlib
import io
import json
import os
import unittest

from convene_support import Sandbox

from convene import ask, plan, round as round_, runs
from convene.cli import main
from convene.storage import read


def stub_calls(home):
    path = home / "stub-calls.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


class TrustedSeatTests(unittest.TestCase):
    def setUp(self):
        # A machine with the jail: a trusted seat must leave it by choice,
        # not because nothing stronger was there.
        self.box = Sandbox(self, fake_bwrap=True)
        self.box.tier("enforced", "private-home", "none")
        (self.box.home / ".gemini").mkdir(exist_ok=True)
        self.work = self.box.root / "site"
        self.work.mkdir()

    def prepare(self, **fields):
        fields.setdefault("kind", "room")
        fields.setdefault("scope", "none")
        return plan.prepare(self.box.plan(**fields), project_root=self.box.project)

    def test_a_trusted_seat_runs_on_the_host_and_its_receipt_says_it_was_chosen(self):
        root, frozen = self.prepare(trusted=True, seats=[
            {"id": "c", "persona": "quinn-t-shun", "harness": "codex", "model": "gpt-5.5",
             "effort": "low"}])
        seat = frozen["seats"][0]
        self.assertEqual((seat["isolation"], seat["trusted"], seat["context"]),
                         ("none", True, "blind"), "Codex keeps its context on the host")
        round_.run(root)
        got = read(root / "records/c/r001/receipt.json")
        self.assertEqual(got["status"], "answered", got.get("error"))
        self.assertEqual(got["isolation"]["tier"], "none")
        self.assertEqual(got["access"]["trusted"],
                         "ran on the host as you: your home, logins and files")
        self.assertFalse([w for w in got["warnings"] if w.startswith("no isolation")],
                         "a tier the caller chose is a fact, not a warning")
        self.assertEqual(len(stub_calls(self.box.home / ".codex")), 1,
                         "it ran in the operator's own Codex home")
        self.assertIn("not in a sandbox", (runs.seat_work(root, frozen, "c") / "START.md")
                      .read_text())
        self.assertIn("isolation=none (trusted)", round_.render_status(round_.status(root)))

    def test_an_untrusted_seat_on_the_same_machine_stays_jailed(self):
        _, frozen = self.prepare(seats=[
            {"id": "c", "persona": "quinn-t-shun", "harness": "codex", "model": "gpt-5.5",
             "effort": "low"},
            {"id": "t", "persona": "sec-urity", "harness": "codex", "model": "gpt-5.5",
             "effort": "low", "trusted": True}])
        tiers = {s["id"]: s["isolation"] for s in frozen["seats"]}
        self.assertEqual(tiers, {"c": "enforced", "t": "none"})

    def test_a_trusted_agy_seat_widens_an_inherited_context_and_refuses_its_own(self):
        _, frozen = self.prepare(trusted=True, seats=[
            {"id": "g", "persona": "quinn-t-shun", "harness": "agy",
             "model": "gemini-4-hydrogen", "effort": "low"}])
        seat = frozen["seats"][0]
        self.assertEqual(seat["context"], "full")
        self.assertEqual(seat["context_widened"]["requested"], "blind")
        self.assertIn("your own ~/.gemini", seat["context_widened"]["why"])
        with self.assertRaisesRegex(ValueError, r"trusted agy seat runs in your own ~/\.gemini.*"
                                    r"context = \"blind\" cannot hold"):
            self.prepare(trusted=True, seats=[
                {"id": "g", "persona": "quinn-t-shun", "harness": "agy",
                 "model": "gemini-4-hydrogen", "effort": "low", "context": "blind"}])

    def test_a_trusted_agy_seat_reaches_the_operators_own_session_bus(self):
        root, _ = self.prepare(trusted=True, seats=[
            {"id": "g", "persona": "quinn-t-shun", "harness": "agy",
             "model": "gemini-4-hydrogen", "effort": "low"}])
        round_.run(root)
        got = read(root / "records/g/r001/receipt.json")
        self.assertEqual(got["status"], "answered", got.get("error"))
        self.assertEqual(got["isolation"]["session_bus"],
                         {"names": ["org.freedesktop.secrets"], "proxy": None, "filtered": False})
        launch = read(root / "records/g/r001/launch.json")
        self.assertIn("DBUS_SESSION_BUS_ADDRESS", launch["environment"])
        self.assertEqual(got["access"]["context_widened"]["used"], "full")
        self.assertEqual(got["login"], "confirmed in the seat (`agy usage` read the account)")

    def test_dirs_are_given_to_each_harness_and_named_in_the_assignment(self):
        root, frozen = self.prepare(trusted=True, tools="write", dirs=[str(self.work)], seats=[
            {"id": "c", "persona": "quinn-t-shun", "harness": "codex", "model": "gpt-5.5",
             "effort": "low"},
            {"id": "k", "persona": "sec-urity", "harness": "claude"},
            {"id": "g", "persona": "ada-versary", "harness": "agy",
             "model": "gemini-4-hydrogen", "effort": "low"}])
        start = (runs.seat_work(root, frozen, "c") / "START.md").read_text()
        self.assertIn(f"These directories are yours to read, edit and create files in for "
                      f"this work:\n\n- {self.work}\n", start)
        round_.run(root)
        codex = read(root / "records/c/r001/launch.json")["argv"]
        roots = next(a for a in codex if a.startswith("sandbox_workspace_write.writable_roots="))
        self.assertIn(str(self.work), json.loads(roots.split("=", 1)[1]))
        for seat in ("k", "g"):
            argv = read(root / f"records/{seat}/r001/launch.json")["argv"]
            self.assertEqual(argv[argv.index(str(self.work)) - 1], "--add-dir", seat)
        got = read(root / "records/c/r001/receipt.json")
        self.assertEqual(got["access"]["dirs"], [str(self.work)])
        self.assertIn(f"dirs {self.work}", round_.access_text(got["access"]))

    def test_dirs_need_a_trusted_seat_and_must_exist(self):
        with self.assertRaisesRegex(ValueError, "only a trusted seat"):
            self.prepare(dirs=[str(self.work)])
        with self.assertRaisesRegex(ValueError, "not a directory"):
            self.prepare(trusted=True, dirs=[str(self.work / "missing")])

    def test_a_trusted_seat_may_be_sent_to_a_host_path(self):
        """The refusal that protects a jailed seat from a hidden path does
        not apply where every path opens."""
        note = self.box.home / "tmp/proposal.md"
        note.write_text("fictitious\n")
        root = ask.start(f"Review {note}.", "codex", context="blind", project=self.box.project,
                         trusted=True, name="q-host")
        self.assertEqual(read(root / "records/codex/r001/receipt.json")["status"], "answered")
        with self.assertRaisesRegex(ValueError, "host paths a jailed seat cannot see"):
            ask.start(f"Review {note}.", "codex", context="blind", project=self.box.project,
                      name="q-jailed")

    def test_a_fanout_refuses_a_trusted_seat(self):
        with self.assertRaisesRegex(ValueError, "fanout's attempts must not see each other"):
            plan.prepare(self.box.plan(kind="fanout", trusted=True, seats=[
                {"id": "a", "persona": "quinn-t-shun", "harness": "codex", "model": "gpt-5.5",
                 "effort": "low"}]), project_root=self.box.project)

    def test_the_cli_and_the_config_file_choose_it(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = main(["--project", str(self.box.project), "ask", "codex", "--context",
                         "blind", "--trusted", "--dir", str(self.work), "Look.",
                         "--name", "q-cli"])
        self.assertEqual(code, 0, out.getvalue())
        self.assertIn("gave: trusted, ran on the host as you", out.getvalue())
        seat = read(runs.resolve("q-cli", self.box.project) / "plan.json")["seats"][0]
        self.assertEqual((seat["trusted"], seat["dirs"]), (True, [str(self.work)]))
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = main(["--project", str(self.box.project), "prepare",
                         str(self.box.plan(kind="room", scope="none")), "--trusted"])
        self.assertEqual(code, 0, out.getvalue())
        self.assertIn("isolation=none (trusted)", out.getvalue())
        config = self.box.root / "config/agent-toolbox/convene.toml"
        config.parent.mkdir(parents=True)
        config.write_text("trusted = true\n")
        os.environ["XDG_CONFIG_HOME"] = str(self.box.root / "config")
        self.addCleanup(os.environ.pop, "XDG_CONFIG_HOME", None)
        _, frozen = self.prepare()
        self.assertTrue(frozen["seats"][0]["trusted"])


if __name__ == "__main__":
    unittest.main()
