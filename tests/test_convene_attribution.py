"""Who knows whom: a fanout alone is read sealed, everything else attributed.

A panel, a room and an ask are read with each post named by its seat and
model, because who said what is part of the answer. A fanout's attempts are
lettered and judged before anyone may learn whose they are, and a letter
that names its author anyway is reported. Claude seats never add Claude
Code's own commit attribution, which would make a model a co-author.
"""

import json
import threading
import time
import unittest
from unittest.mock import patch

from convene_support import Sandbox

import contextlib
import io

from convene import plan, round as round_, seal
from convene.cli import main
from convene.storage import lock, read, trail


class AttributionTests(unittest.TestCase):
    def setUp(self):
        self.box = Sandbox(self)

    def test_a_room_with_a_blind_seat_is_read_attributed(self):
        root, frozen = plan.prepare(self.box.plan(
            kind="room", rounds=1, scope="none",
            seats=[{"id": "a", "persona": "archie-tecture"},
                   {"id": "solo", "persona": "sec-urity", "visibility": "blind"}]),
            project_root=self.box.project)
        round_.run(root)
        self.assertFalse(seal.blind(frozen), "only a fanout is read sealed")
        data = round_.status(root)
        self.assertEqual(data["withheld"], [])
        self.assertIsNone(data["unfinished"])
        with self.assertRaisesRegex(ValueError, "read attributed; only a fanout is read sealed"):
            seal.seal(root)
        prompt = (root / "records/solo/r001/prompt.md").read_text()
        self.assertIn("you will not see what the others write", prompt)

    def test_a_fanout_letter_that_names_its_model_is_reported(self):
        root, frozen = plan.prepare(self.box.plan(
            kind="fanout",
            seats=[{"id": "one", "persona": "connie-tinuity"},
                   {"id": "two", "persona": "archie-tecture", "harness": "codex",
                    "model": "gpt-5.5", "effort": "low"}],
            brief={"text": "[[stub:name-model]] Implement it."}), project_root=self.box.project)
        round_.run(root)
        result = seal.seal(root, seed=1)
        key = read(seal.sealed_dir(root, 1) / "identity-key.json")
        claude = next(letter for letter, seat in key.items() if seat == "one")
        line = next(w for w in result["warnings"] if w.startswith(f"letter {claude} names "))
        self.assertIn("claude-opus-5-20260601", line, "the served version, read from the receipt")
        self.assertIn("Claude Code", line)
        self.assertIn("post.md", line)
        self.assertTrue(line.endswith(", which may identify its author"))
        named = read(seal.sealed_dir(root, 1) / "seal.json")["named"]
        self.assertIn("claude-opus-5-20260601", named[claude]["post.md"])
        self.assertNotIn("changes.patch", named[claude], "code may name models for its own reasons")
        self.assertFalse({"one", "two"} & set(named), "warnings name letters, never seats")
        text = round_.render_status(round_.status(root))
        self.assertIn(f"! round 1: letter {claude} names", text)

    def test_the_naming_check_finds_names_and_ignores_ordinary_words(self):
        root, frozen = plan.prepare(self.box.plan(
            kind="fanout",
            seats=[{"id": "one", "persona": "connie-tinuity", "harness": "agy",
                    "model": "neon", "context": "full"},
                   {"id": "two", "persona": "archie-tecture", "harness": "codex",
                    "model": "gpt-5.5", "effort": "low"}],
            brief={"text": "Implement it."}), project_root=self.box.project)
        terms = seal.identity_terms(root, frozen)
        for text, expected in (("I am connie-tinuity.", {"connie-tinuity"}),
                               ("I ran agy to check it.", {"agy"}),
                               ("Signed, Connie\n  Tinuity", {"Connie Tinuity"}),
                               ("Served as gpt-5.5 today.", {"gpt-5.5", "GPT"}),
                               # Maker names are leads, matched even as a verb.
                               ("My maker is Google.", {"Google"}),
                               ("Google the error code first.", {"Google"}),
                               ("Use a neon purple accent.", set())):
            with self.subTest(text=text):
                self.assertEqual(set(seal.names_in(text, terms)), expected)

    def test_a_deliverable_may_not_be_named_post_md(self):
        with self.assertRaisesRegex(ValueError, "post.md is the post itself"):
            plan.prepare(self.box.plan(
                kind="room", rounds=1, tools="write",
                seats=[{"id": "a", "persona": "archie-tecture"}],
                phases=[{"name": "draft", "rounds": 1, "deliverable": "post.md"}]),
                project_root=self.box.project)

    def fanout(self, brief="Implement it.", **fields):
        fields.setdefault("seats", [{"id": "one", "persona": "connie-tinuity"},
                                    {"id": "two", "persona": "archie-tecture"}])
        return plan.prepare(self.box.plan(kind="fanout", brief={"text": brief}, **fields),
                            project_root=self.box.project)

    def cli(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = main(["--project", str(self.box.project), *args])
        return code, out.getvalue()

    def test_a_fanout_attempt_may_not_override_its_fixed_settings(self):
        for key, value in (("visibility", "board"), ("scope", "repo"), ("tools", "read")):
            with self.subTest(key=key):
                seats = [{"id": "one", "persona": "connie-tinuity", key: value},
                         {"id": "two", "persona": "archie-tecture"}]
                # A read-only clone seat is refused one check earlier, by name too.
                why = ("a clone seat needs tools" if key == "tools"
                       else f"a fanout's attempts keep {key}")
                with self.assertRaisesRegex(ValueError, f"seat 'one': {why}"):
                    self.fanout(seats=seats, name=f"{key}.toml")

    def test_following_an_attempt_before_unseal_needs_reveal(self):
        root, frozen = self.fanout()
        round_.run(root)
        code, text = self.cli("follow", frozen["name"], "one", "--round", "1")
        self.assertEqual(code, 1, text)
        self.assertIn("pass --reveal to follow anyway", text)
        self.assertFalse(seal.revealed(root))
        code, text = self.cli("follow", frozen["name"], "one", "--round", "1", "--reveal")
        self.assertEqual(code, 0, text)
        self.assertEqual([r["seat"] for r in seal.revealed(root)], ["one"])
        status = round_.render_status(round_.status(root))
        self.assertIn("! round 1 was looked at before unseal (`follow` on one)", status)

    def test_status_json_hides_seat_rows_until_unseal_or_reveal(self):
        root, frozen = self.fanout()
        round_.run(root)
        self.assertTrue(all("seat" not in r for r in round_.status(root)["last_events"]))
        code, text = self.cli("status", frozen["name"], "--json", "--reveal")
        self.assertEqual(code, 0, text)
        self.assertTrue(any("seat" in r for r in json.loads(text)["last_events"]))
        self.assertEqual(seal.revealed(root)[0]["by"], "status --json")

    def test_a_fanout_where_every_attempt_failed_is_not_stuck(self):
        root, frozen = self.fanout(
            "[[stub:killed]] Implement it.",
            seats=[{"id": "one", "persona": "connie-tinuity"},
                   {"id": "two", "persona": "archie-tecture"},
                   {"id": "judge", "persona": "quinn-t-shun"}],
            judgment={"by": "judge"})
        round_.run(root)
        data = round_.status(root)
        self.assertEqual(data["withheld"], [], "no attempt posted, so nothing awaits judgment")
        self.assertIsNone(data["unfinished"])
        self.assertIn("round 1: no attempt posted, so there is nothing to judge",
                      round_.render_status(data))
        self.assertTrue(any(r.get("event") == "nothing-to-judge" for r in trail(root)))
        self.assertFalse((root / "records/judge/r002/receipt.json").exists(),
                         "the judge rests rather than ruling on nothing")

    def test_attributed_headers_name_the_served_model_and_leave_posts_alone(self):
        from convene import board
        text = ("## Archie Tecture  (a)\n\nAs (a) said, and see (b).\n"
                "## Sec Urity  (b)  [no web]\n")
        frozen = {"seats": [{"id": "a", "harness": "claude", "model": "opus"},
                            {"id": "b", "harness": "codex", "model": "gpt-5.5"}]}
        out = board.attributed(text, frozen, {"a": "claude-opus-5-5"})
        self.assertIn("## Archie Tecture  (a, claude/claude-opus-5-5)\n", out)
        self.assertIn("## Sec Urity  (b, codex/gpt-5.5)  [no web]", out)
        self.assertIn("As (a) said, and see (b).", out, "a post's own words are kept")

    def test_continue_waits_for_nothing_else_holding_the_run(self):
        """A continue raced a second continue, a promote filing the seat as
        absent mid-retry, and a run launching the same turn again; all of
        them hold the run lock, so the continue takes it too."""
        root, _ = plan.prepare(self.box.plan(kind="room", rounds=1, scope="none"),
                               project_root=self.box.project)
        with lock(root / "run.lock"):
            with self.assertRaisesRegex(RuntimeError, "is busy: a round, a promote or another "
                                                      "continue holds it"):
                round_.continue_seat(root, 1, "skeptic")

    def test_status_json_of_a_fanout_never_names_seats_without_reveal(self):
        """Rows land before a round is published, when nothing is withheld yet,
        so the filter is the run's kind, not the moment's state."""
        root, frozen = self.fanout()
        round_.run(root)
        seal.seal(root, seed=1)
        (seal.sealed_dir(root, 1) / "judgment.md").write_text("A wins.\n")
        seal.unseal(root)
        self.assertTrue(all("seat" not in r for r in round_.status(root)["last_events"]))

    def test_follow_gates_the_turn_it_shows_and_records_only_that(self):
        root, frozen = self.fanout(synthesis={"by": "synth"},
                                   seats=[{"id": "one", "persona": "connie-tinuity"},
                                          {"id": "two", "persona": "archie-tecture"},
                                          {"id": "synth", "persona": "quinn-t-shun"}])
        round_.run(root)
        code, text = self.cli("follow", frozen["name"], "one", "--round", "9", "--reveal")
        self.assertEqual(code, 1, text)
        self.assertIn("no turn record", text)
        self.assertFalse(seal.revealed(root), "a turn that does not exist reveals nothing")
        code, text = self.cli("follow", frozen["name"], "synth")
        self.assertEqual(code, 1, text)
        self.assertIn("following synth in round 2", text, "a synthesis quotes attempts by seat")
        code, text = self.cli("follow", frozen["name"], "one", "--round", "1", "--reveal")
        self.assertEqual(code, 0, text)
        self.assertEqual(seal.revealed(root)[-1]["rounds"], [1])

    def test_a_later_empty_round_does_not_hide_an_earlier_one(self):
        root, frozen = self.fanout(rounds=2)
        round_.run(root)
        for seat in ("one", "two"):
            (root / "board/posts" / seat / "r002.md").unlink()
        self.assertEqual(seal.pending(root, frozen), [1])
        self.assertEqual(seal.seal(root, seed=1)["round"], 1,
                         "seal picks the round status sends it to")

    def test_a_held_judge_keeps_its_letters(self):
        root, frozen = self.fanout(
            seats=[{"id": "one", "persona": "connie-tinuity"},
                   {"id": "two", "persona": "archie-tecture"},
                   {"id": "judge", "persona": "quinn-t-shun"}],
            judgment={"by": "judge"})
        round_.run(root)
        # As if the judge's round had been held on a quota and not published.
        import shutil
        shutil.rmtree(root / "board/rounds/r002")
        (seal.sealed_dir(root, 1) / "judgment.md").unlink()
        with self.assertRaisesRegex(ValueError, "is reading round 1's letters in round 2"):
            seal.seal(root, 1, force=True)
        # A verdict staged against an older shuffle is never filed as the judge's.
        staged = seal.sealed_dir(root, 1) / "judge-staged.json"
        staged.write_text(json.dumps({"seat": "judge", "round": 2, "seal_id": "older"}))
        self.assertIsNone(seal.file_judgment(root, frozen, 2))
        self.assertEqual(trail(root)[-1]["reason"],
                         "the letters were resealed after the judge read them")

    def test_operator_headers_are_written_not_matched(self):
        root, frozen = plan.prepare(self.box.plan(
            kind="room", rounds=1, scope="none", seats=[{"id": "a", "persona": "archie-tecture"}],
            brief={"text": "[[stub:fake-header]] Discuss it."}), project_root=self.box.project)
        round_.run(root)
        from convene import board
        text = board.text(root, frozen)
        self.assertIn("## Archie Tecture  (a, claude/claude-opus-5-20260601)", text)
        self.assertIn("```\n## Example  (a)\n```", text, "a quoted header keeps its words")
        self.assertNotIn("opus", (root / "board/rounds/r001/digest.md").read_text(),
                         "the seats' copy names no model")

    def test_an_old_post_md_deliverable_never_overwrites_the_post(self):
        root, frozen = self.fanout()
        round_.run(root)
        (root / "board/made/one/r001/post.md").write_text("a deliverable named post.md\n")
        seal.seal(root, seed=1)
        letter = next(k for k, v in read(seal.sealed_dir(root, 1) / "identity-key.json").items()
                      if v == "one")
        folder = seal.sealed_dir(root, 1) / letter
        self.assertNotEqual((folder / "post.md").read_text(), "a deliverable named post.md\n")
        self.assertEqual((folder / "deliverable-post.md").read_text(),
                         "a deliverable named post.md\n")

    def test_a_round_in_play_hides_its_numbers_until_unseal(self):
        """Receipts land before a round is published, when nothing is pending."""
        import shutil
        root, frozen = self.fanout()
        round_.run(root)
        shutil.rmtree(root / "board/rounds/r001")   # as if its last seat were still running
        self.assertEqual(seal.playing(root, frozen), [1])
        turns = round_.status(root)["seats"]["one"]["receipts"][1]
        self.assertEqual((turns["seconds"], turns["tool_calls"]), ("withheld", "withheld"))
        for what in ("usage", "export"):
            with self.subTest(what=what):
                code, text = self.cli(what, frozen["name"], *(["DIR"] if what == "export" else []))
                self.assertEqual(code, 1, text)
                self.assertIn("while attempt round 1 plays", text)

    def test_an_unsealed_round_is_never_resealed(self):
        root, frozen = self.fanout()
        round_.run(root)
        seal.seal(root, seed=1)
        (seal.sealed_dir(root, 1) / "judgment.md").write_text("A wins.\n")
        seal.unseal(root)
        with self.assertRaisesRegex(ValueError, "round 1 is unsealed: its key has been printed"):
            seal.seal(root, 1, force=True)
        self.assertTrue(seal.is_unsealed(root, 1))

    def test_a_published_round_is_never_continued(self):
        root, _ = plan.prepare(self.box.plan(
            kind="room", rounds=1, scope="none", seats=[{"id": "a", "persona": "archie-tecture"}],
            brief={"text": "[[stub:quota-refused-once]] Discuss."}), project_root=self.box.project)
        self.assertEqual(round_.run(root)[1], "held on a")
        round_.promote_absent(root, 1)
        with self.assertRaisesRegex(RuntimeError, "round 1 is published without a"):
            round_.continue_seat(root, 1, "a")

    def test_usage_names_the_served_version(self):
        root, frozen = plan.prepare(self.box.plan(kind="room", rounds=1, scope="none"),
                                    project_root=self.box.project)
        round_.run(root)
        row = round_.usage(root)[0]
        self.assertEqual((row["model"], row["requested_model"]),
                         ("claude-opus-5-20260601", "opus"))

    def test_an_export_carries_how_each_sealed_round_may_be_read(self):
        root, frozen = self.fanout(synthesis={"by": "synth"},
                                   seats=[{"id": "one", "persona": "connie-tinuity"},
                                          {"id": "two", "persona": "archie-tecture"},
                                          {"id": "synth", "persona": "quinn-t-shun"}])
        round_.run(root)
        self.cli("follow", frozen["name"], "one", "--round", "1", "--reveal")
        seal.seal(root, 1, seed=1)
        (seal.sealed_dir(root, 1) / "judgment.md").write_text("A wins.\n")
        seal.unseal(root, 1)
        self.assertIn("not read blind",
                      " ".join(read(seal.sealed_dir(root, 1) / "unsealed.json")["warnings"]))
        from convene import export
        out = export.export(root, self.box.root / "out")
        readme = (out / "README.md").read_text()
        self.assertIn("## Sealed reading", readme)
        self.assertIn("round 1 was looked at before unseal (`follow` on one)", readme)
        self.assertIn("The synthesis is synth's post", readme)
        self.assertNotIn("synthesis.md", readme)

    def test_status_survives_a_reseal_in_progress(self):
        root, frozen = self.fanout()
        round_.run(root)
        self.assertEqual(seal.naming_leads(root, 1), {}, "no seal.json yet, or one being replaced")

    def test_every_claude_seat_runs_without_commit_attribution(self):
        for context in ("blind", "project", "full"):
            with self.subTest(context=context):
                if context == "full":
                    # The private-home tier has no overlay and refuses `full`.
                    self.box.tier("none")
                root, _ = plan.prepare(self.box.plan(
                    kind="room", rounds=1, scope="repo", context=context,
                    name=f"{context}.toml", seats=[{"id": "a", "persona": "archie-tecture"}]),
                    project_root=self.box.project)
                round_.run(root)
                argv = read(root / "records/a/r001/launch.json")["argv"]
                pinned = json.loads(argv[argv.index("--settings") + 1])
                self.assertEqual(pinned["attribution"], {"commit": "", "pr": ""})

    def test_jobs_caps_the_whole_round(self):
        seats = [{"id": "a", "persona": "archie-tecture"},
                 {"id": "b", "persona": "quinn-t-shun"},
                 {"id": "c", "persona": "sec-urity", "harness": "codex", "model": "gpt-5.5",
                  "effort": "low"}]
        for jobs, expected in ((1, 1), (None, 3)):
            with self.subTest(jobs=jobs):
                fields = {"kind": "room", "rounds": 1, "scope": "none",
                          "seats": [dict(s) for s in seats],
                          "name": f"jobs-{jobs}.toml"}
                if jobs:
                    fields["jobs"] = jobs
                root, _ = plan.prepare(self.box.plan(**fields), project_root=self.box.project)
                lock, running, peak = threading.Lock(), [0], [0]

                def seat_turn(root_, plan_, seat, n, timeout=None):
                    with lock:
                        running[0] += 1
                        peak[0] = max(peak[0], running[0])
                    time.sleep(0.2)
                    with lock:
                        running[0] -= 1
                    return "stopped: measured"

                with patch("convene.round.run_seat", seat_turn):
                    round_.run_round(root, 1)
                self.assertEqual(peak[0], expected)


if __name__ == "__main__":
    unittest.main()
