"""`convene ask`: one seat, one question, follow-ups on the same session."""

import contextlib
import io
import os
import shutil
import sys
import unittest
from unittest.mock import patch

from convene_support import Sandbox

from convene import ask, board, plan, round as round_
from convene.cli import main
from convene.storage import read


class AskTests(unittest.TestCase):
    def setUp(self):
        self.box = Sandbox(self)
        os.environ.pop("XDG_CONFIG_HOME", None)

    def cli(self, *args, cwd=None, stdin=None):
        """Run the CLI; a new ask that names no context gets `blind`.

        `--context` is required, which a test of its own checks; the rest
        are about other things and would only repeat it.
        """
        out = io.StringIO()
        args = list(args)
        if args[:1] == ["ask"] and "--to" not in args and "--context" not in args:
            args[1:1] = ["--context", "blind"]
        argv = ["--project", str(cwd or self.box.project), *args]
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out), \
                patch("sys.stdin", io.StringIO(stdin or "")):
            code = main(argv)
        return code, out.getvalue()

    def prompt(self, root, seat, n):
        return (root / "records" / seat / f"r{n:03d}" / "prompt.md").read_text()

    def only_run(self):
        from convene import runs
        found = runs.listing(self.box.project)
        self.assertEqual(len(found), 1)
        return found[0]

    def test_an_ask_answers_like_a_subagent_and_names_the_follow_up(self):
        code, text = self.cli("ask", "codex/sol", "--tools", "read", "Is add() right?",
                              "--name", "q1")
        self.assertEqual(code, 0, text)
        root = self.only_run()
        frozen = read(root / "plan.json")
        self.assertEqual(frozen["kind"], "ask")
        seat = frozen["seats"][0]
        self.assertEqual((seat["id"], seat["harness"], seat["model"], seat["model_requested"]),
                         ("codex", "codex", "gpt-5.6-sol", "sol"))
        self.assertEqual(seat["persona"]["profile"]["id"], "consultant")
        self.assertEqual(seat["scope"], "repo", "a checkout is shown read-only")
        first = self.prompt(root, "codex", 1)
        self.assertIn("is asking for your independent answer", first)
        self.assertIn("# Question\n\nIs add() right?", first)
        self.assertNotIn("one of 1 people", first)
        self.assertNotIn("about 400 words", first)
        self.assertTrue(first.rstrip().endswith("Answer now."))
        self.assertLess(text.index("Codex stub finding."), text.index("--- answered"),
                        "the answer comes before its receipt")
        self.assertIn("! isolation is advisory (private-home)", text, "warnings are repeated")
        self.assertIn("--- answered, round 1 of q1: codex/gpt-5.6-sol (from sol), Consultant", text)
        self.assertIn('next: convene ask --to q1 "FOLLOW-UP"', text)
        self.assertEqual(round_.status(root)["unfinished"], None, "an answered ask is finished")

    def test_a_file_may_be_a_directory(self):
        """`--file DIR` stages the folder's files under its own name."""
        shots = self.box.root / "shots"
        (shots / "mobile").mkdir(parents=True)
        (shots / "home.png").write_bytes(b"png")
        (shots / "mobile/home.png").write_bytes(b"png")
        code, text = self.cli("ask", "codex", "--file", str(shots), "Review the shots.",
                              "--name", "q-dir")
        self.assertEqual(code, 0, text)
        start = self.prompt(self.only_run(), "codex", 1)
        self.assertIn("materials/shots/home.png", start)
        self.assertIn("materials/shots/mobile/home.png", start)

    def test_image_materials_are_marked_and_attached_to_a_codex_seat(self):
        """A seat told only a screenshot's name reviewed the name."""
        shots = self.box.root / "shots"
        shots.mkdir()
        for name in ("home.png", "menu.JPG", "notes.md"):
            (shots / name).write_bytes(b"x")
        code, text = self.cli("ask", "codex", "--file", str(shots), "Review the layouts.",
                              "--name", "q-images")
        self.assertEqual(code, 0, text)
        root = self.only_run()
        start = self.prompt(root, "codex", 1)
        self.assertIn("- materials/shots/home.png (image)\n", start)
        self.assertIn("- materials/shots/menu.JPG (image)\n", start)
        self.assertIn("- materials/shots/notes.md\n", start)
        self.assertIn("attached to this message", start)
        work = read(root / "plan.json")["environment"] + "/work/codex"
        argv = self.box.calls("codex", "codex")[0]["argv"]
        self.assertEqual([a for a in argv if a.startswith("--image")],
                         [f"--image={work}/materials/shots/home.png",
                          f"--image={work}/materials/shots/menu.JPG"])
        self.assertLess(argv.index(f"--image={work}/materials/shots/home.png"),
                        argv.index("--json"))
        self.assertEqual(self.cli("ask", "--to", "q-images", "And the footer?")[0], 0)
        resumed = self.box.calls("codex", "codex")[1]["argv"]
        self.assertFalse([a for a in resumed if a.startswith("--image")],
                         "a resumed session already holds its images")

    def test_an_image_codex_would_split_at_a_comma_is_refused(self):
        sample = self.box.root / "before,after.png"
        sample.write_bytes(b"x")
        code, text = self.cli("ask", "codex", "--file", str(sample), "Compare.", "--name", "q-comma")
        self.assertEqual(code, 1)
        self.assertIn("splits an image path at a comma", text)
        self.assertEqual(self.box.calls("q-comma", "codex"), [])
        self.assertEqual(self.cli("ask", "claude", "--file", str(sample), "Compare.",
                                  "--name", "q-comma-claude")[0], 0, "only Codex splits")

    def test_claude_and_agy_seats_are_told_which_tool_shows_an_image(self):
        sample = self.box.root / "layout.webp"
        sample.write_bytes(b"x")
        self.assertEqual(self.cli("ask", "claude", "--file", str(sample), "Look.",
                                  "--name", "q-claude-image")[0], 0)
        start = self.prompt(self.only_run(), "claude", 1)
        self.assertIn("- materials/layout.webp (image)", start)
        self.assertIn("Open each one with your Read tool", start)
        from convene import harnesses
        self.assertIn("view_file", harnesses.get("agy").image_text())
        plain = self.box.root / "notes.md"
        plain.write_text("x\n")
        self.assertEqual(self.cli("ask", "claude", "--file", str(plain), "Read.",
                                  "--name", "q-no-image", "--no-repo")[0], 0)
        from convene import runs
        root = runs.resolve("q-no-image", self.box.project)
        self.assertNotIn("(image)", self.prompt(root, "claude", 1))
        self.assertNotIn("pictures", self.prompt(root, "claude", 1))

    def test_a_run_is_found_by_name_from_any_directory(self):
        """`run`, `status` and `--to` name a run; where the shell is should not matter."""
        self.assertEqual(self.cli("ask", "codex", "First?", "--name", "q-far")[0], 0)
        far = self.box.root / "far"
        far.mkdir()
        code, text = self.cli("status", "q-far", cwd=far)
        self.assertEqual(code, 0, text)
        self.assertIn("q-far", text)
        code, text = self.cli("ask", "--to", "q-far", "Second?", cwd=far)
        self.assertEqual(code, 0, text)
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = main(["board", "q-far", "--project", str(self.box.project)])
        self.assertEqual(code, 0, out.getvalue())

    def test_a_follow_up_resumes_the_same_session_with_the_message_alone(self):
        self.assertEqual(self.cli("ask", "codex", "First question?", "--name", "q2")[0], 0)
        root = self.only_run()
        code, text = self.cli("ask", "--to", "q2", "And the second?")
        self.assertEqual(code, 0, text)
        self.assertEqual(board.published_rounds(root), [1, 2])
        calls = self.box.calls("codex", "codex")
        self.assertEqual(len(calls), 2)
        session = read(root / "records/codex/r001/receipt.json")["session_id"]
        self.assertIn(session, calls[1]["argv"], "the follow-up resumes round one's session")
        self.assertEqual(self.prompt(root, "codex", 2),
                         "A follow-up from the same asker:\n\nAnd the second?\n")
        self.assertIn("--- answered, round 2 of q2", text)
        code, text = self.cli("ask", "--to", "q2", "--persona", "sec-urity", "Third?")
        self.assertEqual(code, 1)
        self.assertIn("a follow-up keeps it", text)
        code, text = self.cli("ask", "--to", "q2", "--context", "full", "Third?")
        self.assertEqual(code, 1)
        self.assertIn("context, web, images, repository, clone, files, trust and directories "
                      "are fixed", text)

    def test_a_new_ask_names_its_context_and_the_receipt_shows_it(self):
        code, text = self.cli("ask", "codex/sol", "--context", "project", "Is add() right?",
                              "--name", "q-ctx")
        self.assertEqual(code, 0, text)
        self.assertIn("context project", text)
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = main(["--project", str(self.box.project), "ask", "codex/sol",
                             "Is add() right?"])
        self.assertEqual(code, 1)
        self.assertRegex(out.getvalue(), r"--context is required(?s:.*)blind: (?s:.*)full: ")

    @unittest.skipUnless(sys.platform.startswith("linux") and shutil.which("/usr/bin/bwrap"),
                         "needs the real bubblewrap")
    def test_paths_are_hidden_from_a_jailed_ask(self):
        self.box.tier("enforced")
        (self.box.project / ".git/info/exclude").write_text("*.log\n")
        (self.box.project / "run.log").write_text("x\n")
        (self.box.project / "sub").mkdir()
        (self.box.project / "sub/notes.md").write_text("x\n")
        self.addCleanup(os.chdir, os.getcwd())
        # A path is taken from the caller's directory, or from the project's
        # root when the caller stands elsewhere.
        for where, path, extra in ((self.box.project / "sub", "notes.md", []),
                                   (self.box.root, "sub/notes.md", ["--ignored"])):
            os.chdir(where)
            code, text = self.cli("ask", "claude/opus", "Is add() right?", "--hide", path, *extra)
            self.assertEqual(code, 0, text)
            self.assertIn("gave: the repository without sub/notes.md"
                          + ("" if extra else ", 1 git-ignored path") + "\n", text)
        code, text = self.cli("ask", "--to", text.split("round 1 of ")[1].split(":")[0],
                              "--no-ignored", "And now?")
        self.assertEqual(code, 1)
        self.assertIn("hidden paths", text)

    def test_a_question_on_stdin_and_a_withheld_repository(self):
        code, text = self.cli("ask", "claude/opus", "--no-repo", "-", "--name", "q3",
                              stdin="A long question\nover two lines.\n")
        self.assertEqual(code, 0, text)
        root = self.only_run()
        frozen = read(root / "plan.json")
        self.assertEqual(frozen["seats"][0]["scope"], "none")
        self.assertEqual(frozen["title"], "A long question")
        self.assertNotIn("The repository is at", self.prompt(root, "claude", 1))

    def test_outside_a_checkout_the_seat_gets_no_repository(self):
        loose = self.box.root / "loose"
        loose.mkdir()
        root = ask.start("What is this?", "claude", context="blind", project=loose, name="q4")
        self.assertEqual(read(root / "plan.json")["seats"][0]["scope"], "none")

    def test_the_home_directory_is_never_bound_read_only(self):
        with self.assertRaisesRegex(ValueError, "holds your home directory"):
            ask.start("What is here?", "claude", context="blind", project=self.box.home, scope="repo")
        with self.assertRaisesRegex(ValueError, "holds your home directory"):
            ask.start("What is here?", "claude", context="blind", project=self.box.root, scope="repo")

    def test_a_quota_stop_holds_the_turn_and_refuses_a_second_message(self):
        code, text = self.cli("ask", "claude", "[[stub:quota-refused-once]] Why?", "--name", "q5")
        self.assertEqual(code, 3, text)
        self.assertIn("HELD on a provider quota", text)
        self.assertIn("next: convene continue q5 claude", text)
        code, text = self.cli("ask", "--to", "q5", "Still there?")
        self.assertEqual(code, 1)
        self.assertIn("has not answered its last message yet", text)
        self.assertEqual(self.cli("continue", "q5", "claude")[0], 0)
        self.assertEqual(self.cli("promote", "q5", "1")[0], 0)
        code, text = self.cli("ask", "--to", "q5", "Still there?")
        self.assertEqual(code, 0, text)

    def test_seat_names_are_checked_before_anything_is_prepared(self):
        for spec, why in (("gpt/sol", "HARNESS one of"), ("codex/", "no model after the slash")):
            with self.subTest(spec=spec):
                code, text = self.cli("ask", spec, "Q?")
                self.assertEqual(code, 1)
                self.assertIn(why, text)
        code, text = self.cli("ask", "codex")
        self.assertEqual(code, 1)
        self.assertIn("name the seat and the question", text)
        from convene import runs
        self.assertEqual(runs.listing(self.box.project), [])

    def test_a_plan_cannot_stretch_an_ask_into_a_room(self):
        for fields, why in (({"rounds": 2}, "starts with one round"),
                            ({"seats": [{"id": "a", "persona": "consultant"},
                                        {"id": "b", "persona": "consultant"}]}, "exactly one seat")):
            with self.subTest(fields=fields):
                fields = {"kind": "ask", "seats": [{"id": "a", "persona": "consultant"}], **fields}
                with self.assertRaisesRegex(ValueError, why):
                    plan.prepare(self.box.plan(**fields), project_root=self.box.project)

    def test_a_follow_up_to_a_room_is_refused_by_name(self):
        room = self.box.plan(kind="room", scope="none",
                             seats=[{"id": "a", "persona": "archie-tecture"}])
        root, _ = plan.prepare(room, project_root=self.box.project, name="room1")
        round_.run_round(root, 1)
        with self.assertRaisesRegex(ValueError, "is a room, not an ask"):
            ask.follow_up(root, "Hello?")

    def test_an_agy_ask_widens_default_tools_and_refuses_an_explicit_narrow_set(self):
        # agy has a private home only in the jail, so without one it runs
        # unjailed, which only a full context describes truthfully.
        self.box.tier("none")
        (self.box.home / ".gemini").mkdir(exist_ok=True)
        (self.box.home / ".gemini/oauth_creds.json").write_text("{}")
        code, text = self.cli("ask", "agy/hydrogen", "--context", "full", "--effort", "low", "Is add() right?",
                              "--name", "q-agy")
        self.assertEqual(code, 0, text)
        self.assertIn("agy/gemini-4-hydrogen-low (from hydrogen)", text)
        self.assertIn("gave: session bus for org.freedesktop.secrets; tools write for read "
                      "(agy enforces no narrower tool set", text)
        code, text = self.cli("ask", "agy/hydrogen", "--context", "full", "--tools", "none", "Is add() right?",
                              "--name", "q-agy-none")
        self.assertEqual(code, 1)
        self.assertIn("cannot confine a seat to tools = \"none\"", text)

    def test_ask_stages_input_files_and_delivers_binary_images_across_rounds(self):
        # agy has a private home only in the jail, so without one it runs
        # unjailed, which only a full context describes truthfully.
        self.box.tier("none")
        (self.box.home / ".gemini").mkdir(exist_ok=True)
        (self.box.home / ".gemini/oauth_creds.json").write_text("{}")
        sample = self.box.root / "input.png"
        sample.write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDRinput")
        out1 = self.box.root / "out/diagram.png"
        out2 = self.box.root / "out/diagram-v2.png"
        code, text = self.cli("ask", "agy/hydrogen", "--context", "full", "--no-repo", "--images",
                              "--file", str(sample), "--out", str(out1),
                              "[[stub:image]] Draw a diagram.", "--name", "q-img")
        self.assertEqual(code, 0, text)
        self.assertTrue(out1.is_file())
        self.assertTrue(out1.read_bytes().startswith(b"\x89PNG"))
        self.assertIn(f"saved: {out1.resolve()}", text)
        self.assertIn("\ngave: images; session bus for org.freedesktop.secrets\n", text)
        root = self.only_run()
        self.assertIn("materials/input.png", self.prompt(root, "agy", 1))
        digest_md = (root / "board/rounds/r001/digest.md").read_text(encoding="utf-8")
        self.assertIn("Binary file (image/png", digest_md)
        self.assertNotIn("IHDRfake", digest_md)
        # Follow-up can request a new output file on the same session.
        code, text = self.cli("ask", "--to", "q-img", "--out", str(out2),
                              "[[stub:image]] Make it larger.")
        self.assertEqual(code, 0, text)
        self.assertTrue(out2.read_bytes().startswith(b"\x89PNG"))
        # Existing --out is refused before spending tokens.
        code, text = self.cli("ask", "--to", "q-img", "--out", str(out2), "Again.")
        self.assertEqual(code, 1)
        self.assertIn("output path already exists", text)
        # Missing deliverable exits non-zero and flags NOT MADE.
        out3 = self.box.root / "out/missing.png"
        code, text = self.cli("ask", "--to", "q-img", "--out", str(out3),
                              "[[stub:no-file]] Forget to write it.")
        self.assertEqual(code, 1, text)
        self.assertFalse(out3.exists())
        self.assertIn("missing.png NOT MADE", text)

    def test_out_is_delivered_when_a_held_round_is_promoted(self):
        out = self.box.root / "out/plan.md"
        code, text = self.cli("ask", "codex/sol", "--name", "q-held", "--out", str(out),
                              "[[stub:quota-refused-once]] Write the plan.")
        self.assertEqual(code, 3, text)
        self.assertEqual(self.cli("continue", "q-held", "codex")[0], 0)
        self.assertFalse(out.exists())
        code, text = self.cli("promote", "q-held", "1")
        self.assertEqual(code, 0, text)
        self.assertIn(f"saved: {out}", text)
        self.assertEqual(out.read_text(), "Deliverable plan.md from codex.\n")
        # A path taken while the round was held is not overwritten.
        taken = self.box.root / "out/taken.md"
        self.assertEqual(self.cli("ask", "codex/sol", "--name", "q-taken", "--out", str(taken),
                                  "[[stub:quota-refused-once]] Write it.")[0], 3)
        self.assertEqual(self.cli("continue", "q-taken", "codex")[0], 0)
        taken.write_text("mine\n")
        code, text = self.cli("promote", "q-taken", "1")
        self.assertEqual(code, 1, text)
        self.assertRegex(text, r"NOT SAVED: that path now exists; the file is at \S+taken\.md")
        self.assertEqual(taken.read_text(), "mine\n")

    def test_images_open_on_codex_and_are_refused_on_claude_without_mcp(self):
        out = self.box.root / "codex.png"
        code, text = self.cli("ask", "codex/sol", "--images", "--out", str(out),
                              "[[stub:image]] Draw a box.", "--name", "q-codex-img")
        self.assertEqual(code, 0, text)
        self.assertTrue(out.read_bytes().startswith(b"\x89PNG"))
        argv = self.box.calls("codex", "codex")[0]["argv"]
        self.assertNotIn("features.image_generation=false", argv)
        code, text = self.cli("ask", "claude/opus", "--images", "Draw a box.")
        self.assertEqual(code, 1)
        self.assertIn("no built-in image generator", text)
        code, text = self.cli("ask", "codex/sol", "--grant", "images", "Draw a box.")
        self.assertEqual(code, 1)
        self.assertIn("--grant is gone", text)

    def test_web_is_open_by_default_and_no_web_closes_it(self):
        code, text = self.cli("ask", "codex/sol", "Is add() right?", "--name", "q-web")
        self.assertEqual(code, 0, text)
        argv = self.box.calls("codex", "codex")[0]["argv"]
        self.assertIn('web_search="live"', argv)
        from convene import runs
        root = runs.resolve("q-web", self.box.project)
        self.assertNotIn("Use no web", self.prompt(root, "codex", 1))
        self.assertNotIn("gave:", text, "an open web is the default, not something given")
        code, text = self.cli("ask", "claude/opus", "--no-web", "Is add() right?",
                              "--name", "q-offline")
        self.assertEqual(code, 0, text)
        argv = self.box.calls("claude", "claude")[0]["argv"]
        self.assertEqual(argv[argv.index("--tools") + 1], "Read,Glob,Grep")
        self.assertIn("\ngave: web closed\n", text)
        code, text = self.cli("ask", "--to", "q-offline", "--no-web", "And on zero?")
        self.assertEqual(code, 1)
        self.assertIn("fixed when it starts", text)


if __name__ == "__main__":
    unittest.main()
