"""Delegated tasks: a clone seat's commits land as a branch of the operator's
repository, the way a subagent working in a worktree hands back a branch."""

import contextlib
import io
import os
import unittest
from unittest.mock import patch

from convene_support import Sandbox

from convene import landing, plan, round as round_, runs, seal
from convene.cli import main
from convene.storage import read

AUTHOR = "Robin Operator <robin@example.com>"


class LandTests(unittest.TestCase):
    def setUp(self):
        self.box = Sandbox(self)
        os.environ.pop("XDG_CONFIG_HOME", None)
        # The repository's own git config, which wins over a global one for
        # the operator's commits and so for the seat's.
        self.box.git("config", "user.name", "Robin Operator")
        self.box.git("config", "user.email", "robin@example.com")
        self.base = self.box.git("rev-parse", "HEAD").strip()

    def cli(self, *args, cwd=None):
        out = io.StringIO()
        args = list(args)
        if args[:1] == ["ask"] and "--to" not in args and "--context" not in args:
            args[1:1] = ["--context", "blind"]
        argv = ["--project", str(cwd or self.box.project), *args]
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out), \
                patch("sys.stdin", io.StringIO("")):
            code = main(argv)
        return code, out.getvalue()

    def branch(self, name):
        """The branch's commits past the base, as `author|subject`, or None if absent."""
        found = self.box.git("branch", "--list", name).strip()
        if not found:
            return None
        return self.box.git("log", "--format=%an <%ae>|%s", name, f"^{self.base}").splitlines()

    def operator_untouched(self):
        self.assertEqual(self.box.git("rev-parse", "HEAD").strip(), self.base)
        self.assertEqual(self.box.git("symbolic-ref", "--short", "HEAD").strip(), "main")
        self.assertEqual(self.box.git("status", "--porcelain").strip(), "")

    def test_a_clone_ask_lands_its_commits_as_a_branch_authored_by_the_operator(self):
        code, text = self.cli("ask", "codex/sol", "--clone", "[[stub:commit-only]] Add a note.",
                              "--name", "task")
        self.assertEqual(code, 0, text)
        root = runs.resolve("task", self.box.project)
        seat = read(root / "plan.json")["seats"][0]
        self.assertEqual((seat["scope"], seat["tools"]), ("clone", "write"))
        self.assertEqual(self.branch("convene/task"), [f"{AUTHOR}|seat commit"])
        self.assertIn(f"branch: convene/task created", text)
        self.assertIn(f"1 commit(s) on {self.base[:9]}", text)
        self.assertNotIn("uncommitted", text)
        self.assertNotIn("base:", text, "a clean checkout needs no note")
        self.operator_untouched()
        prompt = (root / "records/codex/r001/prompt.md").read_text()
        self.assertIn("is delegating the task that follows to you", prompt)
        self.assertIn("# Task\n\n", prompt)
        self.assertIn("Commit your work as this project's conventions say", prompt)
        self.assertTrue(prompt.rstrip().endswith("what you did."))
        self.assertNotIn("Answer now.", prompt)
        # Codex's workspace-write mounts .git read-only; only the clone's own
        # .git, named as a root, lets the seat commit.
        argv = self.box.calls("codex", "codex")[0]["argv"]
        roots = next(a for a in argv if a.startswith("sandbox_workspace_write.writable_roots="))
        self.assertTrue(roots.endswith('/repo/.git"]'), roots)

    def test_the_prompt_names_the_exact_credit_and_landing_checks_it(self):
        code, text = self.cli("ask", "codex/sol", "--clone", "[[stub:commit-credit]] Add it.",
                              "--name", "right")
        self.assertEqual(code, 0, text)
        prompt = (runs.resolve("right", self.box.project) / "records/codex/r001/prompt.md").read_text()
        self.assertIn("credit yourself as exactly `Codex (gpt-5.6-sol)`", prompt)
        self.assertEqual(self.box.git("log", "-1", "--format=%(trailers:key=Assisted-by,valueonly)",
                                      "convene/right").strip(), "Codex (gpt-5.6-sol)")
        self.assertNotIn("credits", text.split("branch:", 1)[1].split("next:")[0],
                         "a matching credit raises nothing")
        code, text = self.cli("ask", "codex/sol", "--clone",
                              "[[stub:commit-credit-wrong]] Add it.", "--name", "wrong")
        self.assertEqual(code, 0, text)
        sha = self.box.git("rev-parse", "--short", "convene/wrong").strip()
        self.assertIn(f"! codex: commit {sha} credits Codex (gpt-0-guessed), but its receipts "
                      "prove Codex (gpt-5.6-sol); fix the trailer before merging", text)
        self.assertIn("Codex (gpt-0-guessed)", self.box.git("log", "-1", "convene/wrong"),
                      "the seat's commit is reported, never rewritten")
        code, text = self.cli("land", "wrong", "--branch", "again")
        self.assertEqual(code, 0, text)
        self.assertIn(f"! codex: commit {sha} credits Codex (gpt-0-guessed)", text)

    def test_a_family_alias_seat_is_told_to_use_its_versioned_id(self):
        root, _ = plan.prepare(self.box.plan(
            kind="room", scope="clone", tools="write",
            seats=[{"id": "drafter", "persona": "archie-tecture"}],
            brief={"text": "Draft it."}), project_root=self.box.project)
        start = (runs.environment(root, read(root / "plan.json")) / "work/drafter/START.md").read_text()
        self.assertIn("credit yourself as `Claude Code (<model-id>)`, with the exact versioned "
                      "API id your session reports you are served as, never a family alias "
                      "such as `opus`", start)
        self.assertNotIn("never name your model", start, "a room seat is not read blind")

    def test_a_fanout_attempt_keeps_its_identity_out_of_what_is_sealed(self):
        root, frozen = plan.prepare(self.box.plan(
            kind="fanout",
            seats=[{"id": "one", "persona": "connie-tinuity"},
                   {"id": "two", "persona": "archie-tecture", "harness": "codex",
                    "model": "sol"}],
            brief={"text": "Implement it."}), project_root=self.box.project)
        for seat in ("one", "two"):
            with self.subTest(seat=seat):
                start = (runs.environment(root, frozen) / "work" / seat / "START.md").read_text()
                self.assertIn("never name your model, your harness, its maker or your persona",
                              start)
                self.assertIn("goes in your commit messages only", start)

    def test_a_follow_up_moves_the_branch_on(self):
        self.assertEqual(self.cli("ask", "codex", "--clone", "[[stub:commit-only]] Start.",
                                  "--name", "task")[0], 0)
        first = self.box.git("rev-parse", "convene/task").strip()
        code, text = self.cli("ask", "--to", "task", "[[stub:commit-only]] And more.")
        self.assertEqual(code, 0, text)
        self.assertEqual(self.branch("convene/task"), [f"{AUTHOR}|seat commit"] * 2)
        self.assertIn(f"branch: convene/task moved", text)
        self.assertIn(f"(was {first[:9]})", text)
        self.operator_untouched()

    def test_uncommitted_work_is_named_and_kept_in_the_patch(self):
        # agy keeps a blind context only under bubblewrap; `full` starts it
        # in the clone itself rather than in its workspace.
        code, text = self.cli("ask", "agy", "--clone", "--context", "full",
                              "[[stub:commit-repo]] Do it.", "--name", "task")
        self.assertEqual(code, 0, text)
        self.assertIn("! the seat left uncommitted work, which is not on the branch", text)
        root = runs.resolve("task", self.box.project)
        patch_text = (root / "board/made/agy/r001/changes.patch").read_text()
        self.assertIn("COMMITTED.md", patch_text)
        self.assertIn("edited by the stub seat", patch_text)
        self.assertEqual(self.branch("convene/task"), [f"{AUTHOR}|seat commit"])
        self.assertNotIn("edited by the stub seat",
                         self.box.git("show", "convene/task:app.py"))

    def test_a_seat_that_commits_nothing_lands_nothing(self):
        code, text = self.cli("ask", "codex", "--clone", "Look around.", "--name", "task")
        self.assertEqual(code, 0, text)
        self.assertIn("no commits: the seat committed nothing", text)
        self.assertIsNone(self.branch("convene/task"))

    def test_a_branch_the_operator_moved_is_left_alone(self):
        self.assertEqual(self.cli("ask", "codex", "--clone", "[[stub:commit-only]] Start.",
                                  "--name", "task")[0], 0)
        self.box.git("branch", "-f", "convene/task", "main")
        code, text = self.cli("ask", "--to", "task", "[[stub:commit-only]] More.")
        self.assertEqual(code, 1, text)
        self.assertIn("does not hold this run's last landing", text)
        self.assertIn("convene land task --branch NAME", text)
        self.assertEqual(self.box.git("rev-parse", "convene/task").strip(), self.base)
        code, text = self.cli("land", "task", "--branch", "mine")
        self.assertEqual(code, 0, text)
        self.assertIn("codex round 2: branch: mine created", text)
        self.assertEqual(self.branch("mine"), [f"{AUTHOR}|seat commit"] * 2)
        self.operator_untouched()

    def test_a_checked_out_branch_is_never_moved(self):
        self.assertEqual(self.cli("ask", "codex", "--clone", "[[stub:commit-only]] Start.",
                                  "--name", "task")[0], 0)
        self.box.git("checkout", "-q", "convene/task")
        before = self.box.git("rev-parse", "HEAD").strip()
        code, text = self.cli("ask", "--to", "task", "[[stub:commit-only]] More.")
        self.assertEqual(code, 1, text)
        self.assertIn("is checked out in a worktree", text)
        self.assertEqual(self.box.git("rev-parse", "HEAD").strip(), before)
        self.assertEqual(self.box.git("status", "--porcelain").strip(), "")

    def test_without_an_operator_identity_the_generic_one_is_named(self):
        self.box.git("config", "--unset", "user.name")
        code, text = self.cli("ask", "codex", "--clone", "[[stub:commit-only]] Start.",
                              "--name", "task")
        self.assertEqual(code, 0, text)
        self.assertIn("! commits are authored by the generic convene seat identity", text)
        self.assertEqual(self.branch("convene/task"),
                         ["convene seat <seat@convene.invalid>|seat commit"])

    def test_uncommitted_operator_changes_are_named_as_missing_from_the_base(self):
        (self.box.project / "app.py").write_text("def add(a, b):\n    return a + b  # wip\n")
        code, text = self.cli("ask", "codex", "--clone", "[[stub:commit-only]] Start.",
                              "--name", "task")
        self.assertEqual(code, 0, text)
        self.assertIn(f"base: {self.base[:9]}, your last commit; the seat never saw", text)
        self.assertIn("wip", (self.box.project / "app.py").read_text(),
                      "the operator's work in progress is untouched")

    def test_a_clone_ask_is_refused_where_it_cannot_work(self):
        plain = self.box.root / "plain"
        plain.mkdir()
        for args, why in ((("--clone", "--no-repo"), "choose one"),
                          (("--clone", "--tools", "read"), "a clone seat needs tools"),):
            with self.subTest(args=args):
                code, text = self.cli("ask", "codex", *args, "Do it.")
                self.assertEqual(code, 1, text)
                self.assertIn(why, text)
        code, text = self.cli("ask", "codex", "--clone", "Do it.", cwd=plain)
        self.assertEqual(code, 1, text)
        self.assertIn("needs a git repository to clone", text)
        code, text = self.cli("ask", "--to", "nothing", "--clone", "More.")
        self.assertEqual(code, 1, text)
        self.assertIn("repository, clone, files, trust and directories are fixed", text)
        self.assertEqual(runs.listing(self.box.project), [])

    def test_a_room_lands_its_clone_seat_after_each_round(self):
        root, frozen = plan.prepare(self.box.plan(
            kind="room", scope="clone", tools="write",
            seats=[{"id": "drafter", "persona": "archie-tecture"}],
            brief={"text": "[[stub:commit-repo]] Draft it."}), project_root=self.box.project)
        self.assertEqual(frozen["commit_identity"], "operator")
        played, _ = round_.run(root)
        landed = played[0][1]["_board"]["landed"]
        self.assertEqual([(r["seat"], r["status"]) for r in landed], [("drafter", "created")])
        self.assertEqual(self.branch(f"convene/{frozen['name']}"), [f"{AUTHOR}|seat commit"])
        self.operator_untouched()

    def test_a_fanout_lands_only_by_hand_once_unsealed(self):
        root, frozen = plan.prepare(self.box.plan(
            kind="fanout",
            seats=[{"id": "one", "persona": "connie-tinuity"},
                   {"id": "two", "persona": "archie-tecture"}],
            brief={"text": "[[stub:commit-repo]] Implement it."}), project_root=self.box.project)
        played, _ = round_.run(root)
        self.assertEqual(played[0][1]["_board"]["landed"], [])
        self.assertEqual(self.box.git("branch", "--list", "convene/*").strip(), "",
                         "a branch named after a seat would hand over the key")
        with self.assertRaisesRegex(ValueError, "withheld"):
            landing.land(root, seat="one")
        sealed = seal.seal(root, seed=3)
        (seal.sealed_dir(root, sealed["round"]) / "judgment.md").write_text("A wins.\n")
        seal.unseal(root)
        with self.assertRaisesRegex(ValueError, "2 clone seats; name one with --seat"):
            landing.land(root)
        code, text = self.cli("land", frozen["name"], "--seat", "two")
        self.assertEqual(code, 0, text)
        self.assertIn(f"branch: convene/{frozen['name']}/two created", text)
        self.assertEqual(self.branch(f"convene/{frozen['name']}/two"), [f"{AUTHOR}|seat commit"])
        self.operator_untouched()


if __name__ == "__main__":
    unittest.main()
