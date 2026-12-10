"""End-to-end runs of the convene engine against stub harnesses."""

import json
import os
import sys
import unittest
from pathlib import Path

from convene_support import Sandbox, environment_of

from convene import board, export, harnesses, plan, round as round_, runs
from convene.cli import main
from convene.harnesses import codex as codex_harness
from convene.storage import read


class RunTests(unittest.TestCase):
    def setUp(self):
        self.box = Sandbox(self)

    def prepare(self, **fields):
        fields.setdefault("seats", [{"id": "skeptic", "persona": "quinn-t-shun"},
                                    {"id": "maintainer", "persona": "connie-tinuity",
                                     "harness": "codex", "model": "gpt-5.5", "effort": "medium"}])
        root, frozen = plan.prepare(self.box.plan(**fields), project_root=self.box.project,
                                    range_spec="HEAD~1..HEAD")
        return root, frozen

    def receipt(self, root, seat, n=1):
        return read(root / "records" / seat / f"r{n:03d}" / "receipt.json")

    def test_two_harness_panel_runs_promotes_and_exports(self):
        root, frozen = self.prepare()
        played, why = round_.run(root)
        self.assertEqual(why, "done")
        self.assertEqual(played[0][1]["_board"]["posted"], ["maintainer", "skeptic"])
        claude, codex = self.receipt(root, "skeptic"), self.receipt(root, "maintainer")
        self.assertEqual(claude["status"], "answered")
        self.assertEqual(claude["model"], "claude-opus-5-20260601")
        self.assertEqual(claude["requested_model"], "opus")
        self.assertEqual(claude["isolation"]["tier"], "private-home")
        self.assertTrue(claude["isolation"]["advisory"])
        self.assertIn("isolation is advisory", " ".join(claude["warnings"]))
        self.assertTrue(claude["inputs_intact"])
        self.assertEqual(codex["status"], "answered")
        self.assertEqual(codex["model"], "gpt-5.5")
        self.assertEqual(codex["effort_evidence"], "native turn context")
        text = board.text(root, frozen)
        self.assertIn("(skeptic, claude/claude-opus-5-20260601)", text, "the version that answered")
        self.assertIn("(maintainer, codex/gpt-5.5)", text)
        self.assertNotIn("claude/opus", board.text(root, frozen, attribute=False))
        self.assertIn("Stub finding", text)
        target = self.box.root / "export"
        export.export(root, target)
        self.assertTrue((target / "board.md").is_file())
        summary = read(target / "summary.json")
        self.assertEqual(summary["receipts"]["skeptic"]["r001"]["tier"], "private-home")
        self.assertIsNone(summary["usage"][1]["cost_usd"], "codex reports no price; never zero")
        self.assertAlmostEqual(summary["usage"][0]["cost_usd"], 0.0123)
        # The credit names the version that answered, never the family asked for.
        credit = ["Assisted-by: Claude Code (claude-opus-5-20260601)", "Assisted-by: Codex (gpt-5.5)"]
        self.assertEqual(summary["credits"], {"assisted_by": credit, "unnamed": []})
        readme = (target / "README.md").read_text()
        for line in credit:
            self.assertIn(line, readme)
        self.assertNotIn("Co-Authored-By", readme)
        self.assertFalse((target / "records/skeptic/r001/events.jsonl").exists())
        # A second run finds nothing to do and relaunches nobody.
        played, why = round_.run(root)
        self.assertEqual((played, why), ([], "done"))
        self.assertEqual(len(self.box.calls("skeptic", "claude")), 1)

    def test_credits_one_line_per_answering_model_and_never_guess_one(self):
        plan_ = {"seats": [{"id": "a", "harness": "claude"}, {"id": "b", "harness": "claude"},
                           {"id": "c", "harness": "codex"}, {"id": "d", "harness": "agy"},
                           {"id": "e", "harness": "codex"}, {"id": "f", "harness": "agy"}]}
        receipts = {
            # Two seats on one model are one credit, and a context-window
            # suffix is not part of the model's name.
            "a": {"r001": {"status": "answered", "model": "claude-fable-5-2[1m]"}},
            "b": {"r001": {"status": "answered", "model": "claude-fable-5-2"}},
            # A quota-cut turn named its model but contributed nothing alone.
            "c": {"r001": {"status": "quota", "model": "gpt-6.1-sol"}},
            # An answer whose stream named no model is never given one.
            "d": {"r001": {"status": "answered", "model": None}},
            "e": {"r001": {"status": "quota", "model": "gpt-6.1-terra"},
                  "r002": {"status": "answered", "model": "gpt-6.1-terra"}},
            # An Antigravity slug carries the turn's effort, which is not the model.
            "f": {"r001": {"status": "answered", "model": "gemini-4-argon-medium"},
                  "r002": {"status": "answered", "model": "gemini-4-neon-xhigh"}},
        }
        lines, unnamed = export.credits(plan_, receipts)
        self.assertEqual(lines, ["Assisted-by: Antigravity (gemini-4-argon)",
                                 "Assisted-by: Antigravity (gemini-4-neon)",
                                 "Assisted-by: Claude Code (claude-fable-5-2)",
                                 "Assisted-by: Codex (gpt-6.1-terra)"])
        self.assertEqual(unnamed, ["d"])
        text = "\n".join(export.credit_lines({"assisted_by": lines, "unnamed": unnamed}))
        self.assertIn("credit by hand from the harness: d.", text)
        self.assertIn("session that ran the run", text)

    def test_private_home_seat_sees_only_its_own_home_and_the_access_token(self):
        root, _ = self.prepare(seats=[{"id": "skeptic", "persona": "quinn-t-shun"}],
                               brief={"text": "[[stub:canary]] Review."})
        round_.run(root)
        call = self.box.calls("skeptic", "claude")[0]
        self.assertEqual(call["env"]["HOME"], str(environment_of(root) / "homes/skeptic"))
        self.assertEqual(call["env"]["CLAUDE_CONFIG_DIR"], str(environment_of(root) / "homes/skeptic/claude"))
        self.assertEqual(call["env"]["CLAUDE_CODE_OAUTH_TOKEN"], "sk-ant-oat-fake-access")
        self.assertIsNone(call["env"]["SECRET_FROM_OPERATOR"], "the environment is an allow-list")
        self.assertEqual(call["cwd"], str(environment_of(root) / "work/skeptic"))
        answer = (root / "records/skeptic/r001/answer.md").read_text()
        self.assertIn("READ=ok", answer, "repo-ro is advisory here: the tree is readable")
        self.assertIn("TOKEN=yes SECRET=no", answer)
        launch = read(root / "records/skeptic/r001/launch.json")
        self.assertIn("CLAUDE_CODE_OAUTH_TOKEN", launch["environment"])
        self.assertNotIn("sk-ant", json.dumps(launch), "values never enter the record")
        self.assertTrue((environment_of(root) / "homes/skeptic/claude/.claude.json").exists())
        self.assertFalse((environment_of(root) / "homes/skeptic/claude/.credentials.json").exists(),
                         "the refresh token never enters a seat")
        argv = launch["argv"]
        self.assertIn("--setting-sources", argv)
        self.assertEqual(argv[argv.index("--setting-sources") + 1], "")
        self.assertEqual(argv[argv.index("--tools") + 1], "Read,Glob,Grep,WebSearch,WebFetch")
        self.assertIn("--strict-mcp-config", argv)
        self.assertIn("--autocompact", argv)

    def test_codex_login_is_staged_for_the_turn_and_removed_after(self):
        root, _ = self.prepare(seats=[{"id": "m", "persona": "sec-urity", "harness": "codex",
                                       "model": "gpt-5.5", "effort": "low"}])
        round_.run(root)
        call = self.box.calls("m", "codex")[0]
        self.assertTrue(call["had_auth"])
        self.assertFalse((environment_of(root) / "homes/m/codex/auth.json").exists())
        self.assertTrue(list((environment_of(root) / "homes/m/codex/sessions").rglob("*.jsonl")))
        argv = call["argv"]
        self.assertEqual(argv[argv.index("-s") + 1], "read-only")
        self.assertIn("--ignore-user-config", argv)
        self.assertIn('web_search="live"', argv)
        self.assertIn("model_context_window=272000", argv)

    def test_served_model_mismatch_fails_the_seat_loudly(self):
        root, _ = self.prepare(brief={"text": "[[stub:mismatch]] Review."})
        played, why = round_.run(root)
        self.assertEqual(why, "done")
        claude, codex = self.receipt(root, "skeptic"), self.receipt(root, "maintainer")
        self.assertEqual(claude["status"], "failed")
        self.assertIn("served claude-sonnet-4-20250514, requested opus", claude["error"])
        self.assertEqual(codex["status"], "failed")
        self.assertIn("gpt-4.1-mini", codex["error"])
        self.assertEqual(played[0][1]["_board"]["absent"], ["skeptic", "maintainer"])
        self.assertIn("No post this round from", board.text(root, runs.load(root)[1]))

    def test_every_claude_alias_passes_its_served_model_receipt(self):
        """`fable` once failed here: only opus, sonnet and haiku were families."""
        root, _ = self.prepare(seats=[{"id": "skeptic", "persona": "quinn-t-shun",
                                       "model": "fable"}])
        played, why = round_.run(root)
        got = self.receipt(root, "skeptic")
        self.assertEqual(got["status"], "answered", got.get("error"))
        self.assertEqual(got["requested_model"], "fable")
        self.assertTrue(got["model"].startswith("claude-fable-"))

    def test_quota_refused_holds_the_round_and_keeps_no_session(self):
        root, _ = self.prepare(brief={"text": "[[stub:quota-refused]] Review."})
        played, why = round_.run(root)
        self.assertEqual(why, "held on maintainer, skeptic")
        self.assertEqual(board.published_rounds(root), [])
        for seat in ("skeptic", "maintainer"):
            got = self.receipt(root, seat)
            self.assertEqual(got["status"], "quota")
            self.assertEqual(got["quota_stop"], "refused")
            self.assertIsNone(read(root / "records" / seat / "state.json")["session_id"])
        self.assertEqual(self.receipt(root, "skeptic")["quota_scope"], "five_hour")
        data = round_.status(root)
        self.assertEqual(data["held"][0]["waiting_on"], ["maintainer", "skeptic"])
        text = round_.render_status(data)
        self.assertIn("HELD: round 1 waiting on maintainer, skeptic", text)
        self.assertIn(f"next: convene continue {root.name} maintainer (and 1 more)", text)
        self.assertIn(f"then convene promote {root.name} 1", text)

    def test_quota_interrupted_keeps_the_session_for_a_continuation(self):
        root, _ = self.prepare(brief={"text": "[[stub:quota-interrupted]] Review."})
        round_.run(root)
        for seat in ("skeptic", "maintainer"):
            self.assertEqual(self.receipt(root, seat)["quota_stop"], "interrupted")
            self.assertIsNotNone(read(root / "records" / seat / "state.json")["session_id"])

    def test_a_codex_limit_named_only_in_words_holds_the_round_and_resumes(self):
        """Codex 0.172.0 reports its usage limit as a message with no code.

        Read by its code alone, two seats cut off mid-work were filed as
        failed with "Codex receipt is incomplete or ambiguous", the round
        was published without them, and `continue` refused their sessions.
        """
        root, _ = self.prepare(seats=[{"id": "m", "persona": "sec-urity", "harness": "codex",
                                       "model": "gpt-5.5", "effort": "low"}],
                               brief={"text": "[[stub:quota-words]] Review."})
        played, why = round_.run(root)
        self.assertEqual(why, "held on m")
        self.assertEqual(board.published_rounds(root), [])
        got = self.receipt(root, "m")
        self.assertEqual(got["status"], "quota")
        self.assertEqual(got["quota_stop"], "interrupted")
        self.assertEqual(got["quota_scope"], "quota")
        # The provider's words are the only place this limit names its reset.
        self.assertIn("try again at 4:05 PM", got["error"])
        session = read(root / "records" / "m" / "state.json")["session_id"]
        self.assertIsNotNone(session)
        text = round_.render_status(round_.status(root))
        self.assertIn("HELD: round 1 waiting on m", text)
        self.assertIn("try again at 4:05 PM", text)
        self.assertEqual(round_.continue_seat(root, 1, "m"), "answered")
        self.assertEqual(self.receipt(root, "m")["session_id"], session)

    def test_a_codex_failure_in_other_words_stays_a_failure(self):
        root, _ = self.prepare(seats=[{"id": "m", "persona": "sec-urity", "harness": "codex",
                                       "model": "gpt-5.5", "effort": "low"}],
                               brief={"text": "[[stub:failed-words]] Review."})
        round_.run(root)
        got = self.receipt(root, "m")
        self.assertEqual(got["status"], "failed")
        self.assertIsNone(got["quota_stop"])
        self.assertEqual(got["error"], "Codex receipt is incomplete or ambiguous")

    def test_a_turn_cut_by_a_quota_still_pins_its_session(self):
        """The cut turn's reasoning is already in the session, on one Opus.

        A pin recorded only from answered turns left the continuation to
        resume on `opus`, which by then may mean a newer model.
        """
        root, _ = self.prepare(seats=[{"id": "skeptic", "persona": "quinn-t-shun"}],
                               brief={"text": "[[stub:quota-interrupted]] Review."})
        round_.run(root)
        self.assertEqual(self.receipt(root, "skeptic")["quota_stop"], "interrupted")
        state = read(root / "records" / "skeptic" / "state.json")
        self.assertEqual(state["model_served"], "claude-opus-5-20260601")
        # A newer Opus ships while the seat waits out its quota window.
        next(environment_of(root).glob("homes/skeptic/**/stub-calls.jsonl")).with_name("stub-new-opus").touch()
        self.assertEqual(round_.continue_seat(root, 1, "skeptic"), "answered")
        got = self.receipt(root, "skeptic")
        self.assertEqual(got["model"], "claude-opus-5-20260601")
        self.assertEqual(got["model_pinned"], "claude-opus-5-20260601")

    def test_launch_refuses_a_fork_it_cannot_pin(self):
        root, frozen = self.prepare(seats=[{"id": "skeptic", "persona": "quinn-t-shun"}])
        with self.assertRaisesRegex(ValueError, "must pin to its parent"):
            round_.launch(root, frozen, frozen["seats"][0], 1, "x", "fork", "s-1")

    def test_compaction_is_a_warning_not_a_failure(self):
        root, _ = self.prepare(brief={"text": "[[stub:compaction]] Review."})
        round_.run(root)
        for seat in ("skeptic", "maintainer"):
            got = self.receipt(root, seat)
            self.assertEqual(got["status"], "answered")
            self.assertTrue(got["compaction_observed"])
            self.assertIn("compaction observed", " ".join(got["warnings"]))

    def test_killed_seat_is_a_failure_with_the_stream_kept(self):
        root, _ = self.prepare(seats=[{"id": "skeptic", "persona": "quinn-t-shun"}],
                               brief={"text": "[[stub:killed]] Review."})
        round_.run(root)
        got = self.receipt(root, "skeptic")
        self.assertEqual(got["status"], "failed")
        self.assertEqual(got["exit_code"], 137)
        self.assertTrue((root / "records/skeptic/r001/events.jsonl").stat().st_size)

    def test_closed_tools_are_warnings_on_a_delivered_answer(self):
        for scenario, warning in (("mcp", "used MCP tools it was not given: mcp__"),
                                  ("web", "after web was closed: Web")):
            with self.subTest(scenario=scenario):
                root, _ = self.prepare(seats=[{"id": "skeptic", "persona": "quinn-t-shun",
                                               "web": False}],
                                       brief={"text": f"[[stub:{scenario}]] Review."})
                round_.run(root)
                got = self.receipt(root, "skeptic")
                self.assertEqual(got["status"], "answered")
                self.assertIn(warning, " ".join(got["warnings"]))
        root, _ = self.prepare(seats=[{"id": "skeptic", "persona": "quinn-t-shun"},
                                      {"id": "m", "persona": "sec-urity", "harness": "codex",
                                       "model": "gpt-5.5", "effort": "low"}],
                               brief={"text": "[[stub:tools]] Review."})
        round_.run(root)
        self.assertEqual(self.receipt(root, "skeptic")["tool_calls"], 1)
        self.assertEqual(self.receipt(root, "skeptic")["tools_used"], ["Read"])
        self.assertEqual(self.receipt(root, "m")["tools_used"], ["command_execution"])

    def test_tampered_materials_stop_the_turn(self):
        root, _ = self.prepare(seats=[{"id": "skeptic", "persona": "quinn-t-shun"}])
        (environment_of(root) / "work/skeptic/materials/diff.patch").write_text("edited\n")
        played, _ = round_.run(root)
        self.assertIn("stopped: seat materials changed", played[0][1]["skeptic"])
        self.assertEqual(self.box.calls("skeptic", "claude"), [])

    def test_tier_none_runs_in_the_operators_home(self):
        real = self.box.home / "real-claude"
        os.environ["CLAUDE_CONFIG_DIR"] = str(real)
        self.box.write_claude_credentials()
        self.box.tier("none")
        root, _ = self.prepare(seats=[{"id": "skeptic", "persona": "quinn-t-shun"}],
                               brief={"text": "[[stub:canary]] Review."})
        round_.run(root)
        got = self.receipt(root, "skeptic")
        self.assertEqual(got["status"], "answered")
        self.assertEqual(got["isolation"]["tier"], "none")
        self.assertIn("no isolation", " ".join(got["warnings"]))
        self.assertTrue(list((real / "projects").rglob("*.jsonl")))
        self.assertIn(f"HOME={self.box.home} ", (root / "records/skeptic/r001/answer.md").read_text())

    def test_expiring_claude_token_is_refused_before_launch(self):
        self.box.write_claude_credentials(expires_in=60)
        root, _ = self.prepare(seats=[{"id": "skeptic", "persona": "quinn-t-shun"}])
        played, _ = round_.run(root)
        self.assertIn("expiring", played[0][1]["skeptic"])

    def test_cli_round_trip(self):
        import contextlib
        import io
        plan_path = self.box.plan()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = main(["--project", str(self.box.project), "prepare", str(plan_path),
                         "--range", "HEAD~1..HEAD", "--name", "trial"])
        self.assertEqual(code, 0, out.getvalue())
        self.assertIn("isolation=private-home", out.getvalue())
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main(["--project", str(self.box.project), "run", "trial"]), 0)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(main(["--project", str(self.box.project), "status"]), 0)
            self.assertEqual(main(["--project", str(self.box.project), "board", "trial"]), 0)
            self.assertEqual(main(["--project", str(self.box.project), "runs"]), 0)
            self.assertEqual(main(["--project", str(self.box.project), "usage"]), 0)
            self.assertEqual(main(["--project", str(self.box.project), "personas"]), 0)
        text = out.getvalue()
        self.assertIn("served claude-opus-5-20260601", text)
        self.assertIn("(skeptic, claude/claude-opus-5-20260601)", text, "the version that answered")
        self.assertIn("trial", text)
        self.assertIn("quinn-t-shun@1", text)
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(main(["--project", str(self.box.project), "status", "nope"]), 1)
        self.assertIn("no run at", err.getvalue())


if __name__ == "__main__":
    unittest.main()


class GrantTests(unittest.TestCase):
    """Doors are closed by default and open only on purpose, visibly."""

    def setUp(self):
        self.box = Sandbox(self)

    def prepare(self, seats, **fields):
        root, frozen = plan.prepare(self.box.plan(seats=seats, **fields),
                                    project_root=self.box.project, range_spec="HEAD~1..HEAD",
                                    overrides=fields.pop("_overrides", None))
        return root, frozen

    def argv(self, seat, harness):
        return self.box.calls(seat, harness)[0]["argv"]

    def launched(self, root, seat):
        """The harness argv a seat's first turn ran, from its launch record.

        Unlike the stub's call log, this is found under every tier, the
        `none` tier included, where the seat writes to the operator's home.
        """
        return read(root / f"records/{seat}/r001/launch.json")["argv"]

    def test_the_defaults_open_the_web_and_close_the_rest(self):
        root, _ = self.prepare([{"id": "c", "persona": "quinn-t-shun"},
                                {"id": "x", "persona": "sec-urity", "harness": "codex",
                                 "model": "gpt-5.5", "effort": "low"}])
        round_.run(root)
        claude, codex = self.argv("c", "claude"), self.argv("x", "codex")
        self.assertIn("--strict-mcp-config", claude)
        self.assertEqual(claude[claude.index("--setting-sources") + 1], "")
        self.assertIn('"disableAllHooks": true', claude[claude.index("--settings") + 1])
        self.assertIn("WebSearch,WebFetch", claude[claude.index("--tools") + 1])
        for flag in ("--ignore-user-config", "--ignore-rules", "project_doc_max_bytes=0",
                     'web_search="live"', "features.apps=false", "features.plugins=false",
                     "features.remote_plugin=false", "features.image_generation=false"):
            self.assertIn(flag, codex)
        got = read(root / "records/c/r001/receipt.json")
        self.assertEqual(len(got["warnings"]), 1)
        self.assertTrue(got["warnings"][0].startswith("isolation is advisory (private-home)"))
        self.assertEqual(got["access"], {})

    def test_every_codex_seat_closes_what_codex_leaves_open(self):
        """Sub-agents and image generation on every seat, apps and plugins below full.

        Codex's catalog puts most models on multi-agent v2, which ignores
        features.multi_agent=false and offers every seat a tool that spawns a
        sub-agent on another model. The account's connected apps come with
        the login, and so do its plugins, which install into every private
        home. A builder that forgets any of them hands a seat all of them.
        """
        codex = harnesses.get("codex")
        always = ["features.multi_agent_v2.max_concurrent_threads_per_session=1",
                  "features.image_generation=false"]
        for tools in harnesses.TOOL_SETS:
            for mode, session in (("start", None), ("resume", "s-1")):
                for context in harnesses.CONTEXTS:
                    seat = {"id": "x", "model": "gpt-5.5", "effort": "low", "tools": tools,
                            "context": context, "args": []}
                    place = harnesses.Place(str(self.box.root), str(self.box.root))
                    with self.subTest(tools=tools, mode=mode, context=context):
                        argv, _ = codex.command(seat, mode, session, "p", place)
                        for setting in always:
                            self.assertEqual(argv[argv.index(setting) - 1], "-c")
                        for closed in ("features.apps=false", "features.plugins=false",
                                       "features.remote_plugin=false"):
                            self.assertEqual(closed in argv, context != "full",
                                             "a full context keeps the apps and plugins, "
                                             "as Claude's keeps its servers")

    def test_a_tool_free_codex_seat_names_its_tools_off_and_answers(self):
        """Codex ignores `tools.view_image` since 0.156 and says so in an error
        item, which the receipt reads as a failed turn; the viewer stayed on."""
        root, _ = plan.prepare(self.box.plan(kind="room", scope="none", seats=[
            {"id": "x", "persona": "sec-urity", "harness": "codex", "model": "gpt-5.5",
             "effort": "low", "tools": "none"}]), project_root=self.box.project)
        round_.run_round(root, 1)
        got = read(root / "records/x/r001/receipt.json")
        self.assertEqual(got["status"], "answered", got.get("error"))
        argv = self.argv("x", "codex")
        for feature in ("shell_tool", "unified_exec", "view_image", "browser_use",
                        "browser_use_external", "in_app_browser", "computer_use"):
            self.assertIn(f"features.{feature}=false", argv)
        self.assertFalse([a for a in argv if a.startswith("tools.")])

    def test_each_context_opens_what_it_names_on_both_harnesses(self):
        expected = {
            # context: (Claude setting sources, Claude strict MCP, Claude hooks off,
            #           Codex flags present)
            "blind": ("", True, True, {"--ignore-user-config", "--ignore-rules",
                                       "project_doc_max_bytes=0", "features.apps=false"}),
            "project": ("project", True, True, {"--ignore-user-config", "features.apps=false"}),
            "full": (None, False, False, set()),
        }
        codex_flags = {"--ignore-user-config", "--ignore-rules", "project_doc_max_bytes=0",
                       "features.apps=false"}
        self.box.tier("none")
        for context, (sources, strict, hooks_off, present) in expected.items():
            with self.subTest(context=context):
                root, frozen = self.prepare(
                    [{"id": "c", "persona": "quinn-t-shun"},
                     {"id": "x", "persona": "sec-urity", "harness": "codex",
                      "model": "gpt-5.5", "effort": "low"}],
                    context=context, scope="repo")
                round_.run(root)
                claude, codex = self.launched(root, "c"), self.launched(root, "x")
                if sources is None:
                    self.assertNotIn("--setting-sources", claude)
                else:
                    self.assertEqual(claude[claude.index("--setting-sources") + 1], sources)
                self.assertEqual("--strict-mcp-config" in claude, strict)
                self.assertEqual("disableAllHooks" in claude[claude.index("--settings") + 1],
                                 hooks_off)
                self.assertEqual({f for f in codex_flags if f in codex}, present)
                got = read(root / "records/c/r001/receipt.json")
                self.assertEqual(got["context"], context)
                self.assertFalse([w for w in got["warnings"] if "context" in w])

    def test_a_project_seat_starts_in_the_repository_and_is_told_where_its_files_are(self):
        root, _ = self.prepare([{"id": "c", "persona": "quinn-t-shun"},
                                {"id": "x", "persona": "sec-urity", "harness": "codex",
                                 "model": "gpt-5.5", "effort": "low", "tools": "write"}],
                               context="project", scope="repo")
        round_.run(root)
        work = environment_of(root) / "work"
        for seat in ("c", "x"):
            launch = read(root / f"records/{seat}/r001/launch.json")
            self.assertEqual(launch["cwd"], str(self.box.project))
            self.assertEqual(launch["isolation"]["workspace"], str(work / seat))
            prompt = (root / f"records/{seat}/r001/prompt.md").read_text()
            self.assertTrue(prompt.startswith(
                f"You start in the repository, read-only, at {self.box.project}"), prompt[:200])
            self.assertIn(f"Your own directory is {work / seat}", prompt)
        claude = self.argv("c", "claude")
        self.assertEqual(claude[claude.index("--add-dir") + 1], str(work / "c"))
        codex = self.argv("x", "codex")
        self.assertIn(f'sandbox_workspace_write.writable_roots=["{work / "x"}"]', codex)

    def test_a_context_is_required_and_checked_against_the_seat(self):
        for fields, message in (
                ({"context": None}, r"has none; every seat needs a context(?s:.*)blind: "),
                ({"context": "everything"}, "has 'everything'"),
                ({"context": "project", "scope": "none"}, "gives the seat no repository")):
            with self.subTest(fields=fields), self.assertRaisesRegex(ValueError, message):
                self.prepare([{"id": "c", "persona": "quinn-t-shun"}], **fields)
        self.box.tier("none")
        root, frozen = self.prepare([{"id": "c", "persona": "quinn-t-shun", "context": "full"}],
                                    context=None)
        self.assertEqual(frozen["seats"][0]["context"], "full", "a seat may name its own")

    def test_full_needs_the_overlay_the_private_home_tier_cannot_mount(self):
        with self.assertRaisesRegex(ValueError, "needs the enforced tier"):
            self.prepare([{"id": "c", "persona": "quinn-t-shun", "context": "full"}])

    def test_extra_args_and_environment_pass_through(self):
        root, _ = self.prepare([{"id": "c", "persona": "quinn-t-shun",
                                 "args": ["--append-system-prompt", "Be brief."],
                                 "env": ["SECRET_FROM_OPERATOR"]},
                                {"id": "x", "persona": "sec-urity", "harness": "codex",
                                 "model": "gpt-5.5", "effort": "low"}],
                               codex_args=["-c", 'tui.theme="dark"'],
                               brief={"text": "[[stub:canary]] Review."})
        round_.run(root)
        claude, codex = self.launched(root, "c"), self.launched(root, "x")
        self.assertEqual(claude[claude.index("--append-system-prompt") + 1], "Be brief.")
        self.assertIn('tui.theme="dark"', codex)
        self.assertEqual(self.box.calls("c", "claude")[0]["env"]["SECRET_FROM_OPERATOR"],
                         "must-not-leak")
        self.assertIsNone(self.box.calls("x", "codex")[0]["env"]["SECRET_FROM_OPERATOR"])
        access = read(root / "records/c/r001/receipt.json")["access"]
        self.assertEqual(access["args"], ["--append-system-prompt", "Be brief."])
        self.assertEqual(access["env"], ["SECRET_FROM_OPERATOR"])
        self.assertIn("args --append-system-prompt Be brief.; env SECRET_FROM_OPERATOR",
                      round_.access_text(access))
        self.assertIn("SECRET_FROM_OPERATOR", read(root / "records/c/r001/launch.json")["environment"])

    def test_args_cannot_open_what_the_context_keeps_closed(self):
        for seats in (
            [{"id": "c", "persona": "quinn-t-shun", "args": ["--mcp-config", "/x"]}],
            [{"id": "c", "persona": "quinn-t-shun", "args": ["--tools", "Bash"]}],
            [{"id": "x", "persona": "sec-urity", "harness": "codex", "model": "gpt-5.5",
              "effort": "low", "args": ["-c", 'mcp_servers.d.command="d"']}],
            [{"id": "x", "persona": "sec-urity", "harness": "codex", "model": "gpt-5.5",
              "effort": "low", "args": ['-cweb_search="live"']}],
        ):
            with self.subTest(args=seats[0]["args"]), \
                 self.assertRaisesRegex(ValueError, "in args: set"):
                self.prepare(seats)

    def test_args_cannot_reopen_what_every_codex_seat_closes(self):
        """A seat's args come last and the last value of a key wins."""
        for args in (["-c", "features.apps=true"], ["--enable", "apps"],
                     ["--enable", "plugins"], ["-c", "features.remote_plugin=true"],
                     ["--enable=image_generation"], ["--config", "features.view_image=true"],
                     ["-c", "features.multi_agent_v2.max_concurrent_threads_per_session=8"],
                     ["-cfeatures.multi_agent=true"], ["-c", "features={apps=true}"]):
            seats = [{"id": "x", "persona": "sec-urity", "harness": "codex", "model": "gpt-5.5",
                      "effort": "low", "args": args}]
            with self.subTest(args=args), self.assertRaisesRegex(ValueError, "in args: "):
                self.prepare(seats)
        self.box.tier("none")
        seats[0].update(args=["--enable", "apps"], context="full")
        self.assertEqual(self.prepare(seats)[1]["seats"][0]["args"], ["--enable", "apps"])

    def test_a_retired_spelling_is_refused_with_its_replacement(self):
        for fields, message in (({"grants": ["web"]}, "`grants` is gone(?s:.*)web is on"),
                                ({"grants": ["mcp"]}, "context = \"full\""),
                                ({"tools": "research"}, "write tools = \"read\""),
                                ({"web": "yes"}, "web must be true or false"),
                                ({"workspace": "repo-ro"}, "`workspace` is now `scope`"),
                                ({"isolation": "none"}, "not a setting(?s:.*)doctor --live")):
            with self.subTest(fields=fields), self.assertRaisesRegex(ValueError, message):
                self.prepare([{"id": "c", "persona": "quinn-t-shun", **fields}])
        for fields in ({"workspace": "none"}, {"isolation": "enforced"}):
            with self.subTest(plan=fields), self.assertRaisesRegex(ValueError, "now `scope`|not a setting"):
                self.prepare([{"id": "c", "persona": "quinn-t-shun"}], **fields)

    def test_prepare_overrides_win_and_are_recorded(self):
        root, frozen = self.prepare([{"id": "c", "persona": "quinn-t-shun"}],
                                    _overrides={"context": "project", "tools": "write",
                                                "web": False}, scope="repo")
        self.assertEqual(frozen["seats"][0]["context"], "project")
        self.assertEqual(frozen["seats"][0]["tools"], "write")
        self.assertIs(frozen["seats"][0]["web"], False)
        self.assertEqual(frozen["overrides"], {"context": "project", "tools": "write",
                                               "web": False})

    def test_config_files_supply_defaults_in_order(self):
        user = self.box.root / "config/agent-toolbox/convene.toml"
        user.parent.mkdir(parents=True)
        user.write_text('web = false\nmodel = "sonnet"\neffort = "low"\n')
        os.environ["XDG_CONFIG_HOME"] = str(self.box.root / "config")
        self.addCleanup(os.environ.pop, "XDG_CONFIG_HOME", None)
        project = self.box.project / ".convene/config.toml"
        project.parent.mkdir(parents=True)
        project.write_text('model = "haiku"\n')
        root, frozen = self.prepare([{"id": "c", "persona": "quinn-t-shun"},
                                     {"id": "d", "persona": "sec-urity", "model": "opus"}],
                                    model=None, effort=None)
        seats = {s["id"]: s for s in frozen["seats"]}
        self.assertEqual(seats["c"]["model"], "haiku", "project beats user")
        self.assertEqual(seats["d"]["model"], "opus", "seat beats both")
        self.assertEqual(seats["c"]["effort"], "low")
        self.assertIs(seats["c"]["web"], False)
        self.assertEqual(frozen["config_sources"], [str(user), str(project)])
        project.write_text('agy_args = ["--x"]\nper_harness = 1\n')
        _, frozen = self.prepare([{"id": "c", "persona": "quinn-t-shun"}], name="keys.toml")
        self.assertEqual(frozen["per_harness"], 1, "every seat-default key the docs list loads")
        project.write_text('colour = "blue"\n')
        with self.assertRaisesRegex(ValueError, "unknown keys \\['colour'\\]"):
            self.prepare([{"id": "c", "persona": "quinn-t-shun"}])
        for line, message in (('context = "full"\n', "chosen for each run"),
                              ('grants = ["mcp"]\n', "`grants` is gone")):
            project.write_text(line)
            with self.subTest(line=line), self.assertRaisesRegex(ValueError, message):
                self.prepare([{"id": "c", "persona": "quinn-t-shun"}])


class CodexInventoryTests(unittest.TestCase):
    """A Codex seat's MCP servers, by Codex's own count, before its turn.

    Codex has no start-up event naming what it loaded, and the account's
    apps reach a seat through generic tools, so neither the stream nor the
    model can say what a seat holds. Its app server can, under the seat's
    own settings, before a model is called.
    """

    def setUp(self):
        self.box = Sandbox(self)

    def run_seat(self, **seat):
        root, _ = plan.prepare(self.box.plan(kind="room", scope="none", seats=[
            {"id": "x", "persona": "sec-urity", "harness": "codex", "model": "gpt-5.5",
             "effort": "low", **seat}]), project_root=self.box.project)
        return root, round_.run_round(root, 1)

    def passthrough(self, name, value):
        os.environ[name] = value
        self.addCleanup(os.environ.pop, name, None)
        return [name]

    def asked(self):
        return [json.loads(line) for path in self.box.root.rglob("stub-app-server.jsonl")
                for line in path.read_text().splitlines()]

    def test_a_closed_seat_holds_no_server_and_its_receipt_says_so(self):
        root, _ = self.run_seat()
        got = read(root / "records/x/r001/receipt.json")
        self.assertEqual(got["status"], "answered", got.get("error"))
        self.assertEqual(got["mcp_servers"], {})
        (asked,) = self.asked()
        self.assertEqual(asked["argv"][0], "app-server")
        self.assertIn("features.apps=false", asked["argv"])
        for flag in ("exec", "-m", "--ignore-user-config", "--json"):
            self.assertNotIn(flag, asked["argv"], "only settings travel")

    def test_a_granted_seat_records_what_it_holds_as_a_fact(self):
        self.box.tier("none")
        root, _ = self.run_seat(context="full",
                                args=["-c", 'mcp_servers.docs.command="docs"'])
        got = read(root / "records/x/r001/receipt.json")
        self.assertEqual(got["status"], "answered", got.get("error"))
        self.assertEqual(got["mcp_servers"], {"codex_apps": 2, "docs": 0},
                         "one server per page: the reader follows the cursor")
        self.assertIn("MCP servers codex_apps (2 tools), docs (0 tools)",
                      round_.access_text(got["access"]))
        self.assertFalse([w for w in got["warnings"] if "MCP" in w])

    def test_a_seat_holding_a_server_is_refused_before_its_turn(self):
        """A release that ignored features.apps would hand the seat the account's apps."""
        root, results = self.run_seat(env=self.passthrough("CONVENE_STUB_APPS", "1"))
        self.assertRegex(results["x"], r'^stopped: .*under context = "blind": codex_apps \(2 tools\)')
        self.assertIn("no model was called", results["x"])
        self.assertEqual(self.box.calls("x", "codex"), [], "the turn never started")
        self.assertFalse((root / "records/x/r001/events.jsonl").exists())
        self.assertFalse(list((environment_of(root) / "homes/x").rglob("auth.json")), "the login is unstaged")

    def test_an_inventory_that_cannot_be_read_refuses_the_seat(self):
        _, results = self.run_seat(env=self.passthrough("CONVENE_STUB_APP_SERVER", "broken"))
        self.assertRegex(results["x"], r"^stopped: Codex's MCP inventory could not be read "
                                       r"\(codex app-server did not initialize")
        self.assertEqual(self.box.calls("x", "codex"), [])

    def test_the_none_tier_reads_the_operators_home_without_its_config(self):
        """The seat ignores the operator's config.toml; the app server cannot."""
        (self.box.home / ".codex/config.toml").write_text(
            '[mcp_servers.fictional]\ncommand = "true"\n')
        self.box.tier("none")
        root, _ = self.run_seat()
        got = read(root / "records/x/r001/receipt.json")
        self.assertEqual(got["status"], "answered", got.get("error"))
        self.assertEqual(got["mcp_servers"], {})
        self.assertTrue((self.box.home / ".codex/config.toml").exists(), "left where it was")
        # Under full context the seat reads that config, so the server is its own.
        root, _ = self.run_seat(context="full")
        got = read(root / "records/x/r001/receipt.json")
        self.assertEqual(got["status"], "answered", got.get("error"))
        self.assertEqual(got["mcp_servers"].get("fictional"), 0, got["mcp_servers"])

    def test_only_settings_travel_to_the_app_server(self):
        argv = ["codex", "exec", "--ignore-user-config", "-m", "m", "-c", "a=b", "-s",
                "read-only", "--enable", "x", "-cfoo=1", "--config=k=v", "--json", "-"]
        self.assertEqual(codex_harness.settings(argv),
                         ["-c", "a=b", "--enable", "x", "-cfoo=1", "--config=k=v"])

    def test_the_inventory_reader_names_what_it_could_not_read(self):
        env = {"PATH": os.environ["PATH"]}
        silent = [sys.executable, "-c", "import time; time.sleep(30)"]
        servers, why = codex_harness.mcp_inventory(silent, env=env, cwd=self.box.root, timeout=1)
        self.assertIsNone(servers)
        self.assertIn("within 1s", why)
        refusing = [sys.executable, "-c", (
            "import json, sys\n"
            "for line in sys.stdin:\n"
            "    m = json.loads(line)\n"
            "    if 'id' not in m: continue\n"
            "    r = {'result': {}} if m['method'] == 'initialize' else "
            "{'error': {'code': -32601, 'message': 'unknown method'}}\n"
            "    print(json.dumps({'id': m['id'], **r}), flush=True)\n")]
        servers, why = codex_harness.mcp_inventory(refusing, env=env, cwd=self.box.root)
        self.assertIsNone(servers)
        self.assertIn("listed no MCP inventory", why)
        self.assertIn("unknown method", why)
