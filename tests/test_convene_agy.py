"""The Antigravity adapter against its stub: audited tools, no private home."""

import os
import shutil
import unittest
from pathlib import Path
from unittest.mock import patch

from convene_support import Sandbox

from convene import harnesses, isolation, plan, round as round_
from convene.isolation import bwrap
from convene.storage import read, write


def behaviour(got):
    """The receipt's warnings about what the seat did, without the tier's own."""
    return [w for w in got["warnings"] if not w.startswith("no isolation")]


class AntigravityTests(unittest.TestCase):
    def setUp(self):
        self.box = Sandbox(self)
        (self.box.home / ".gemini").mkdir(exist_ok=True)
        for name in ("oauth_creds.json", "google_accounts.json", "installation_id"):
            (self.box.home / ".gemini" / name).write_text("{}")

    def prepare(self, **fields):
        fields.setdefault("seats", [{"id": "g", "persona": "quinn-t-shun", "harness": "agy",
                                     "model": "gemini-4-hydrogen", "effort": "low",
                                     "tools": "write"}])
        fields.setdefault("scope", "none")
        # Without the jail agy runs in the operator's own home: full context.
        fields.setdefault("context", "full")
        root, frozen = plan.prepare(self.box.plan(**fields), project_root=self.box.project,
                                    range_spec="HEAD~1..HEAD")
        return root, frozen

    def test_resolve_takes_the_effort_variant_and_marks_compaction_detected(self):
        root, frozen = self.prepare()
        seat = frozen["seats"][0]
        self.assertEqual(seat["model"], "gemini-4-hydrogen-low")
        self.assertEqual(seat["compaction"], "detected")
        self.assertIsNone(seat["context_window"])
        # Display-like spellings normalize to the catalog's hyphenated base,
        # and an explicit effort-suffixed slug carries its own effort.
        for said, effort, expected in (("Gemini-4 Neon", "xhigh", ("gemini-4-neon-xhigh", "xhigh")),
                                       ("Gemini 4 Carbon", "medium", ("gemini-4-carbon-medium", "medium")),
                                       ("gemini-4-argon-low", "high", ("gemini-4-argon-low", "low"))):
            with self.subTest(model=said):
                _, got = self.prepare(seats=[{"id": "g", "persona": "quinn-t-shun", "harness": "agy",
                                              "model": said, "effort": effort, "tools": "write"}])
                self.assertEqual((got["seats"][0]["model"], got["seats"][0]["effort"]), expected)
        with self.assertRaisesRegex(ValueError, "does not list 'gemini-9'"):
            self.prepare(seats=[{"id": "g", "persona": "quinn-t-shun", "harness": "agy",
                                 "model": "gemini-9", "effort": "low", "tools": "write"}])

    def test_a_family_resolves_to_its_newest_version_at_the_seat_effort(self):
        """The default is `neon`; each Gemini 4 family and `flash` resolve cleanly."""
        def seat(model, effort):
            return [{"id": "g", "persona": "quinn-t-shun", "harness": "agy", "model": model,
                     "effort": effort, "tools": "write"}]
        for family, effort, expected in (("neon", "xhigh", "gemini-4-neon-xhigh"),
                                         ("carbon", "medium", "gemini-4-carbon-medium"),
                                         ("hydrogen", "low", "gemini-4-hydrogen-low"),
                                         ("argon", "high", "gemini-4-argon-high"),
                                         ("flash", "low", "gemini-3.8-flash-low")):
            with self.subTest(family=family):
                _, frozen = self.prepare(seats=seat(family, effort))
                self.assertEqual(frozen["seats"][0]["model"], expected)
                self.assertEqual(frozen["seats"][0]["model_requested"], family)
        root, frozen = self.prepare(seats=[{"id": "g", "persona": "quinn-t-shun",
                                            "harness": "agy", "tools": "write"}], model=None)
        self.assertEqual(frozen["seats"][0]["model"], "gemini-4-neon-high")
        # Carbon has no xhigh; the refusal names the efforts it has.
        with self.assertRaisesRegex(ValueError, "gemini-4-carbon at efforts high, low, medium, not 'xhigh'"):
            self.prepare(seats=seat("carbon", "xhigh"))
        # Orchestrator rows combine two models and must not answer `gemini-pro`
        # or run under a single-model receipt.
        with self.assertRaisesRegex(ValueError, "does not list 'gemini-pro'"):
            self.prepare(seats=seat("gemini-pro", "high"))
        with self.assertRaisesRegex(ValueError, "two-model planner and executor"):
            self.prepare(seats=seat("gemini-pro-orchestrator", "high"))
        with self.assertRaisesRegex(ValueError, r"more than one family \(gemini-argon, gemini-carbon, "
                                                r"gemini-flash, gemini-hydrogen, gemini-neon\)"):
            self.prepare(seats=seat("gemini", "low"))
        with patch.object(type(harnesses.get("agy")), "models", return_value=None):
            with self.assertRaisesRegex(ValueError, "is a family.*name an exact slug"):
                self.prepare(seats=seat("neon", "high"))

    def test_only_write_tools_and_no_private_home(self):
        # Inherited from the plan's default, as a review panel writes it for
        # every seat: widened to what agy can enforce, and recorded.
        root, frozen = self.prepare(seats=[{"id": "g", "persona": "quinn-t-shun",
                                            "harness": "agy",
                                            "model": "gemini-3.8-flash-low", "effort": "low"}])
        seat = frozen["seats"][0]
        self.assertEqual(seat["tools"], "write")
        self.assertEqual(seat["tools_relaxed"]["requested"], "read")
        # Named on the seat itself, it is still refused.
        with self.assertRaisesRegex(ValueError, "cannot confine a seat to tools = \"read\""):
            self.prepare(seats=[{"id": "g", "persona": "quinn-t-shun", "harness": "agy",
                                 "model": "gemini-3.8-flash-low", "effort": "low",
                                 "tools": "read"}])
        # Unjailed, agy reads the operator's ~/.gemini, so only a full
        # context describes the seat truthfully; a blind one is refused.
        with self.assertRaisesRegex(ValueError, r"reads the operator's ~/\.gemini(?s:.*)"
                                                r"cannot hold on this machine(?s:.*)bubblewrap"):
            self.prepare(context="blind")
        agy = harnesses.get("agy")
        self.box.tier("enforced", "private-home", "none")
        with patch.object(bwrap.sys, "platform", "darwin"):
            # The strongest tier for agy off Linux is no tier at all, and the
            # receipt's warning says so.
            self.assertEqual(isolation.resolve("strongest", agy), "none")
            self.assertEqual(isolation.resolve("strongest", harnesses.get("claude")), "private-home")
        with patch.object(bwrap.sys, "platform", "linux"), \
             patch.object(bwrap.shutil, "which", return_value="/usr/bin/bwrap"):
            self.assertEqual(isolation.resolve("strongest", agy), "enforced")
            self.assertEqual(isolation.resolve("strongest", harnesses.get("claude")), "enforced")

    def test_seat_runs_with_a_served_model_receipt(self):
        root, _ = self.prepare()
        played, why = round_.run(root)
        self.assertEqual(why, "done")
        got = read(root / "records/g/r001/receipt.json")
        self.assertEqual(got["status"], "answered", got.get("error"))
        self.assertEqual(got["model"], "gemini-4-hydrogen-low")
        self.assertEqual(got["model_evidence"], "init.model in the stream")
        self.assertEqual(got["tool_calls"], 0)
        self.assertIn("audited", got["filesystem"])
        argv = read(root / "records/g/r001/launch.json")["argv"]
        self.assertEqual(argv[:4], ["stdbuf", "-oL", "-eL", "agy"])
        self.assertIn("--dangerously-skip-permissions", argv)
        self.assertNotIn("--conversation", argv)
        self.assertTrue(list((self.box.home / ".gemini/antigravity-cli/brain").rglob("transcript_full.jsonl")))
        self.assertEqual(round_.usage(root)[0]["output"], 120)
        self.assertIsNone(round_.usage(root)[0]["cost_usd"])

    def test_audit_warns_about_behaviour_and_keeps_the_answer(self):
        # A trusted seat that reaches beyond its scope or uses a closed
        # ability still delivers; the receipt says what it did.
        for scenario, warning in (("path-violation", "reached outside its scope"),
                                  ("web", "after web was closed")):
            with self.subTest(scenario=scenario):
                root, _ = self.prepare(brief={"text": f"[[stub:{scenario}]] Review."}, web=False)
                round_.run(root)
                got = read(root / "records/g/r001/receipt.json")
                self.assertEqual(got["status"], "answered")
                self.assertIn(warning, " ".join(got["warnings"]))
        # A served-model mismatch is an unreliable record, and still fails.
        root, _ = self.prepare(brief={"text": "[[stub:mismatch]] Review."})
        round_.run(root)
        got = read(root / "records/g/r001/receipt.json")
        self.assertEqual(got["status"], "failed")
        self.assertIn("served 'gemini-4-neon-high'", got["error"])
        harness = harnesses.get("agy")
        record = self.box.root / "audit-record"
        write(record / "launch.json", {"cwd": str(self.box.project)})
        seat = {"tools": "write", "context": "blind"}
        for tool in ("call_mcp_tool", "read_resource"):
            with self.subTest(tool=tool):
                self.assertEqual(harness._audit(seat, record, [{"name": tool, "parameters": {}}],
                                                "s1"),
                                 [f"used MCP tools it was not given: {tool}"])
        # Delegation would credit a sub-agent's work to a model the receipt
        # cannot name, so it alone fails the turn.
        for tool in ("run_workflow", "swarm"):
            with self.subTest(tool=tool), self.assertRaisesRegex(RuntimeError, "delegation"):
                harness._audit(seat, record, [{"name": tool, "parameters": {}}], "s1")
        warnings = harness._audit(seat, record, [
            {"name": "find_by_name", "parameters": {"SearchDirectory": "/etc"}}], "s1")
        self.assertEqual(warnings, ["reached outside its scope (the workspace, the repository "
                                    "and its own session directory): /etc"])
        root, _ = self.prepare(brief={"text": "[[stub:tools]] Review."})
        round_.run(root)
        self.assertEqual(read(root / "records/g/r001/receipt.json")["tools_used"], ["read_file"])
        root, _ = self.prepare(brief={"text": "[[stub:web]] Review."})
        round_.run(root)
        got = read(root / "records/g/r001/receipt.json")
        self.assertEqual((got["status"], behaviour(got)), ("answered", []))
        root, _ = self.prepare(brief={"text": "[[stub:image]] Draw."})
        round_.run(root)
        got = read(root / "records/g/r001/receipt.json")
        self.assertEqual(got["status"], "answered")
        self.assertIn("generated images without the images ability", " ".join(got["warnings"]))
        root, _ = self.prepare(brief={"text": "[[stub:image]] Draw."}, images=True)
        round_.run(root)
        got = read(root / "records/g/r001/receipt.json")
        self.assertEqual((got["status"], behaviour(got)), ("answered", []))

    def test_the_seats_own_session_directory_is_in_scope(self):
        # agy spills long tool output to `brain/<sid>/.system_generated/
        # steps/N/output.txt` and reads it back, and `generate_image` writes
        # there too. Another conversation's directory is still outside.
        harness = harnesses.get("agy")
        record = self.box.root / "brain-record"
        write(record / "launch.json", {
            "cwd": str(self.box.project),
            "isolation": {"tier": "enforced", "chdir": str(self.box.project),
                          "harness_home": "/home/fictitious/.gemini"},
        })
        brain = "/home/fictitious/.gemini/antigravity-cli/brain"
        seat = {"tools": "write", "context": "blind"}
        for value in (f"{brain}/s1/.system_generated/steps/9/output.txt", f"{brain}/s1/out.png"):
            with self.subTest(value=value):
                self.assertEqual(harness._audit(seat, record, [
                    {"name": "view_file", "parameters": {"AbsolutePath": value}}], "s1"), [])
        self.assertIn(f"{brain}/s2/out.png", " ".join(harness._audit(seat, record, [
            {"name": "view_file", "parameters": {"AbsolutePath": f"{brain}/s2/out.png"}}], "s1")))

    def test_quota_and_compaction_are_classified(self):
        root, _ = self.prepare(brief={"text": "[[stub:quota-refused]] Review."})
        played, why = round_.run(root)
        self.assertEqual(why, "held on g")
        got = read(root / "records/g/r001/receipt.json")
        self.assertEqual((got["status"], got["quota_stop"]), ("quota", "refused"))
        root, _ = self.prepare(brief={"text": "[[stub:compaction]] Review."})
        round_.run(root)
        got = read(root / "records/g/r001/receipt.json")
        self.assertTrue(got["compaction_observed"])
        self.assertIn("compaction observed", " ".join(got["warnings"]))

    def test_path_audit_applies_in_the_seats_namespace_on_every_tier(self):
        record = self.box.root / "record"
        work = self.box.root / "work"
        virtual = Path("/home/fictitious-reviewer/workspace")
        harness = harnesses.get("agy")
        seat = {"tools": "write", "context": "blind"}
        for tier in ("none", "enforced"):
            cwd = virtual if tier == "enforced" else work
            write(record / "launch.json", {
                "cwd": str(work), "isolation": {
                    "tier": tier, "chdir": str(cwd),
                    "repository_read_only": str(self.box.project),
                },
            })
            for value in ("materials/diff.patch", "materials/../START.md",
                          str(cwd / "outbox/report.md"), str(self.box.project / "app.py")):
                with self.subTest(tier=tier, allowed=value):
                    self.assertEqual(harness._audit(seat, record, [
                        {"name": "read_file", "parameters": {"file_path": value}}], "s1"), [])
            for value in ("/etc/fictitious-outside", "../outside", "~/private",
                          str(cwd / "../outside"), str(cwd) + "-sibling/file"):
                with self.subTest(tier=tier, outside=value):
                    warnings = harness._audit(seat, record, [
                        {"name": "read_file", "parameters": {"file_path": value}}], "s1")
                    self.assertEqual(len(warnings), 1)
                    self.assertTrue(warnings[0].endswith(": " + value), warnings)

    def test_a_relative_path_escape_is_a_warning_on_the_answer(self):
        root, _ = self.prepare(brief={"text": "[[stub:relative-path-violation]] Review."})
        round_.run(root)
        got = read(root / "records/g/r001/receipt.json")
        self.assertEqual(got["status"], "answered")
        self.assertIn("reached outside its scope", " ".join(got["warnings"]))
        self.assertTrue(" ".join(got["warnings"]).endswith(": ../outside"))

    def test_enforced_jail_argv_binds_the_gemini_home_and_credentials(self):
        box = Sandbox(self, fake_bwrap=True)
        (box.home / ".gemini").mkdir(exist_ok=True)
        (box.home / ".gemini/oauth_creds.json").write_text("{}")
        work = box.root / "work"
        work.mkdir()
        tier = isolation.get("enforced")
        with patch.object(bwrap.sys, "platform", "linux"):
            launched = tier.wrap(["agy"], harness=harnesses.get("agy"), seat_home=box.root / "seat",
                                 workspace=work, project_root=box.project, repo_ro=False)
        argv = launched.argv
        private = argv.index(str(box.root / "seat/agy"))
        self.assertEqual(argv[private + 1], f"{box.home}/.gemini")
        creds = argv.index(str(box.home / ".gemini/oauth_creds.json"))
        self.assertEqual(argv[creds - 1], "--ro-bind")
        self.assertNotIn("CLAUDE_CONFIG_DIR", launched.env)
        # The keyring arrives through a filtered proxy, never the raw bus.
        runtime = f"/run/user/{os.getuid()}"
        sync = argv.index("--sync-fd")
        self.assertEqual(launched.pass_fds, (int(argv[sync + 1]),))
        socket = Path(argv[argv.index(f"{runtime}/bus") - 1])
        self.assertTrue(str(socket).startswith(str(box.root / "run")), socket)
        self.assertTrue(socket.exists(), "the proxy listens before the jail starts")
        self.assertEqual(launched.env["DBUS_SESSION_BUS_ADDRESS"], f"unix:path={runtime}/bus")
        self.assertEqual(launched.attestation["session_bus"],
                         {"names": ["org.freedesktop.secrets"], "proxy": "xdg-dbus-proxy",
                          "filtered": True})
        tier.finish(harnesses.get("agy"), box.root / "seat")
        self.assertFalse(socket.parent.exists(), "finish reaps the proxy and its socket directory")
        self.assertEqual(launched.pass_fds, (), "finish released the pipe a launch never took")

    def test_enforced_jail_binds_the_token_file_agy_falls_back_to(self):
        """With the keyring unreadable, agy reads its login from a file the
        jail did not bind, and every jailed turn failed as signed out."""
        box = Sandbox(self, fake_bwrap=True)
        token = box.home / ".gemini/antigravity-cli/antigravity-oauth-token"
        token.parent.mkdir(parents=True)
        token.write_text('{"token": "fictitious"}')
        work = box.root / "work"
        work.mkdir()
        tier = isolation.get("enforced")
        with patch.object(bwrap.sys, "platform", "linux"):
            launched = tier.wrap(["agy"], harness=harnesses.get("agy"), seat_home=box.root / "seat",
                                 workspace=work, project_root=box.project, repo_ro=False)
        argv = launched.argv
        at = argv.index(str(token))
        self.assertEqual(argv[at - 1], "--ro-bind")
        self.assertEqual(argv[at + 1], str(token), "bound at its own path inside ~/.gemini")
        self.assertGreater(at, argv.index(str(box.root / "seat/agy")),
                           "bound after the private home it sits in")
        stub = box.root / "seat/agy/antigravity-cli/antigravity-oauth-token"
        stub.parent.mkdir(parents=True)
        stub.write_text("")
        tier.finish(harnesses.get("agy"), box.root / "seat")
        self.assertFalse(stub.exists(), "the empty mount point is not left as a login")

    def test_a_signed_out_seat_is_refused_before_its_turn(self):
        os.environ["CONVENE_STUB_AGY_SIGNED_OUT"] = "1"
        self.addCleanup(os.environ.pop, "CONVENE_STUB_AGY_SIGNED_OUT", None)
        root, _ = self.prepare(seats=[{"id": "g", "persona": "quinn-t-shun", "harness": "agy",
                                       "model": "gemini-4-hydrogen", "effort": "low",
                                       "tools": "write", "env": ["CONVENE_STUB_AGY_SIGNED_OUT"]}])
        played, _ = round_.run(root)
        outcome = played[0][1]["g"]
        self.assertTrue(outcome.startswith("stopped: agy is not signed in where this seat runs"),
                        outcome)
        self.assertIn("no model was called", outcome)
        self.assertIn("Please sign in to view account usage", outcome)
        self.assertFalse((self.box.home / ".gemini/stub-calls.jsonl").exists(),
                         "the turn never started")

    def test_a_signed_in_seat_records_the_check(self):
        root, _ = self.prepare()
        round_.run(root)
        got = read(root / "records/g/r001/receipt.json")
        self.assertEqual(got["status"], "answered", got.get("error"))
        self.assertEqual(got["login"], "confirmed in the seat (`agy usage` read the account)")

    def test_a_refused_turn_reports_agys_own_error(self):
        """No login: one ERROR result and no conversation id, which used to
        read as "no unique completed result"."""
        record = self.box.root / "record"
        record.mkdir()
        write(record / "launch.json", {})
        (record / "events.jsonl").write_text(
            '{"event":"result","result":{"conversation_id":"","status":"ERROR","response":"",'
            '"error":"authentication failed or timed out"}}\n')
        seat = {"id": "g", "model": "gemini-4-neon-high", "effort": "high", "tools": "write"}
        with self.assertRaisesRegex(RuntimeError, r"ERROR.*authentication failed or timed out; "
                                    r"agy was not signed in.*run `agy` once"):
            harnesses.get("agy").receipt(seat, record, self.box.home / ".gemini")

    def test_enforced_jail_needs_the_bus_proxy_for_agy(self):
        agy = harnesses.get("agy")
        real = shutil.which
        def which(name, *args, **kwargs):
            return None if name == "xdg-dbus-proxy" else real(name, *args, **kwargs)
        with patch.object(bwrap.sys, "platform", "linux"), \
             patch.object(bwrap.shutil, "which", side_effect=which):
            with self.assertRaisesRegex(ValueError, "xdg-dbus-proxy"):
                isolation.resolve("enforced", agy)
            self.assertEqual(isolation.resolve("strongest", agy), "none")
            self.assertEqual(isolation.resolve("enforced", harnesses.get("claude")), "enforced")

class AntigravityKeyringAndWindowTests(unittest.TestCase):
    def test_a_keyring_login_with_no_credential_files_still_runs(self):
        """A current agy keeps its login in the keyring and writes none of the
        old Gemini CLI files; their absence must not refuse the seat."""
        import tempfile
        agy = harnesses.get("agy")
        with tempfile.TemporaryDirectory() as home:
            self.assertEqual(agy.credential_env(Path(home)), {})
            self.assertEqual(agy.credential_files(Path(home)), [])

    def test_the_seat_environment_raises_the_compaction_threshold(self):
        env = harnesses.get("agy").private_env(Path("/nowhere"))
        self.assertEqual(env, {"AGY_CLI_AUTO_COMPACT_OVERRIDE": "100%"})

    def test_a_checkpoint_is_a_compaction(self):
        from convene import observe
        rows = [{"type": "PLANNER_RESPONSE"}, {"type": "CHECKPOINT"},
                {"event": "step_update"}]
        self.assertEqual([m["tags"] for m in observe.compaction_markers(rows)],
                         [["CHECKPOINT"]])


if __name__ == "__main__":
    unittest.main()


class FollowTests(unittest.TestCase):
    def setUp(self):
        self.box = Sandbox(self)

    def test_render_each_harness(self):
        from convene import follow
        claude = [{"type": "assistant", "message": {"content": [
                       {"type": "tool_use", "name": "Read", "input": {"file_path": "materials/diff.patch"}},
                       {"type": "text", "text": "Found one."}]}},
                  {"type": "result", "is_error": False, "result": "Found one."}]
        lines = [t for row in claude for t in follow.render("claude", row)]
        self.assertEqual(lines, ["> Read materials/diff.patch", "  Found one.", "-- done: Found one."])
        codex = [{"type": "item.completed", "item": {"type": "command_execution", "command": "git log"}},
                 {"type": "item.completed", "item": {"type": "reasoning", "text": "hmm"}},
                 {"type": "item.completed", "item": {"type": "agent_message", "text": "Done."}},
                 {"type": "turn.completed"}]
        self.assertEqual([t for row in codex for t in follow.render("codex", row)],
                         ["> $ git log", "  Done.", "-- done"])
        self.assertIn("  ~ hmm", [t for row in codex for t in follow.render("codex", row, thinking=True)])
        agy = [{"step_update": {"step_type": "tool", "state": "ACTIVE", "tool_name": "read_file",
                                "tool_info": {"parameters": {"file_path": "/x"}}}},
               {"event": "result", "result": {"status": "SUCCESS", "response": "Ok."}}]
        self.assertEqual([t for row in agy for t in follow.render("agy", row)],
                         ["> read_file /x", "  Ok.", "-- done"])

    def test_follow_reads_a_finished_turn_and_its_stderr(self):
        import io
        from convene import follow
        root, _ = plan.prepare(self.box.plan(seats=[{"id": "s", "persona": "quinn-t-shun"}],
                                             brief={"text": "[[stub:tools]] Review."}),
                               project_root=self.box.project, range_spec="HEAD~1..HEAD")
        round_.run(root)
        out = io.StringIO()
        record = follow.follow(root, "s", "claude", out=out, poll=0)
        self.assertEqual(record.name, "r001")
        text = out.getvalue()
        self.assertIn("> Read materials/diff.patch", text)
        self.assertIn("-- done", text)
        with self.assertRaisesRegex(ValueError, "no turn yet"):
            follow.latest_record(root, "nobody")

    def test_explicit_missing_round_fails_without_waiting(self):
        import contextlib
        import io
        from convene import follow
        from convene.cli import main
        root, _ = plan.prepare(self.box.plan(), project_root=self.box.project,
                               range_spec="HEAD~1..HEAD")
        round_.run(root)
        for number in (0, 2, 99):
            error = io.StringIO()
            with self.subTest(round=number), contextlib.redirect_stderr(error), \
                 patch.object(follow.time, "sleep", side_effect=AssertionError("unexpected wait")):
                result = main(["follow", str(root), "skeptic", "--round", str(number)])
            self.assertEqual(result, 1)
            self.assertIn(f"r{number:03d}", error.getvalue())
            self.assertIn("convene status", error.getvalue())
