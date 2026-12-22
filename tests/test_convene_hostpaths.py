"""A brief naming host files a jailed seat cannot see is refused before launch."""

import os
import unittest

from convene_support import Sandbox

from convene import ask, hostpaths, plan, round as round_
from convene.storage import read


class UnseenPathTests(unittest.TestCase):
    def setUp(self):
        self.box = Sandbox(self)
        self.scratch = self.box.home / "tmp"
        (self.scratch / "views").mkdir(parents=True)
        self.diff = self.scratch / "review.diff"
        self.diff.write_text("fictitious diff\n")
        (self.scratch / "views/pair_a.jpg").write_bytes(b"x")
        (self.box.project / "src").mkdir(exist_ok=True)
        (self.box.project / "src/app.py").write_text("x = 1\n")

    def seat(self, **fields):
        return {"id": "s", "isolation": "enforced", "scope": "none", **fields}

    def unseen(self, text, materials=(), **fields):
        return hostpaths.unseen(text, self.seat(**fields), self.box.project, list(materials))

    def test_an_existing_host_file_outside_the_jail_is_named_with_the_fix(self):
        lines = self.unseen(f"Review {self.diff} and tell me.")
        self.assertEqual(len(lines), 1)
        self.assertTrue(lines[0].startswith(f"{self.diff}: this file is outside"), lines)
        self.assertIn("--file PATH", lines[0])

    def test_home_relative_paths_globs_and_trailing_punctuation(self):
        os.environ["HOME"] = str(self.box.home)
        lines = self.unseen("See ~/tmp/review.diff, then the renders in "
                            f"{self.scratch}/views/pair_*.jpg.")
        self.assertEqual([line.split(":")[0] for line in lines],
                         ["~/tmp/review.diff", f"{self.scratch}/views/pair_*.jpg"])

    def test_what_the_seat_sees_passes(self):
        text = (f"Read {self.box.project}/src/app.py, /usr/bin/env and /etc/hosts; ignore "
                "/no/such/path and https://example.com/a/b and src/app.py.")
        self.assertEqual(self.unseen(text, scope="repo"), [])

    def test_a_path_hidden_from_the_seat_is_refused_unless_staged(self):
        (self.box.project / ".gitignore").write_text("scratch/\n")
        (self.box.project / "scratch").mkdir()
        (self.box.project / "scratch/r1.md").write_text("verdict\n")
        text = f"Read {self.box.project}/scratch/r1.md and {self.box.project}/src/app.py."
        self.assertEqual(self.unseen(text, scope="repo", ignored=True), [])
        (line,) = self.unseen(text, scope="repo", ignored=False)
        self.assertIn("scratch/r1.md: hidden from the seat", line)
        (line,) = self.unseen(text, scope="repo", ignored=True, hide=["src"])
        self.assertIn("src/app.py: hidden from the seat", line)

    def test_a_staged_file_is_named_by_its_materials_path(self):
        staged = [{"path": "review.diff", "source": {"kind": "file", "path": str(self.diff)}}]
        lines = self.unseen(f"Review {self.diff}.", staged)
        self.assertEqual(lines, [f"{self.diff}: staged for the seat as materials/review.diff; "
                                 "write that path instead"])

    def test_a_staged_directory_is_named_by_its_materials_path(self):
        views = self.scratch / "views"
        staged = [{"path": "views/pair_a.jpg", "source": {
            "kind": "file", "path": str(views / "pair_a.jpg"), "directory": str(views),
            "directory_as": "views"}}]
        lines = self.unseen(f"Compare the renders in {views}.", staged)
        self.assertEqual(lines, [f"{views}: staged for the seat as materials/views; "
                                 "write that path instead"])

    def test_a_clone_seat_is_told_to_use_the_repository_relative_path(self):
        lines = self.unseen(f"Fix {self.box.project}/src/app.py.", scope="clone")
        self.assertEqual(len(lines), 1)
        self.assertIn("relative to the repository root (src/app.py)", lines[0])

    def test_a_tier_that_does_not_hide_the_host_is_not_checked(self):
        for tier in ("private-home", "none"):
            with self.subTest(tier=tier):
                self.assertEqual(self.unseen(f"Review {self.diff}.", isolation=tier), [])


class RefusalBeforeLaunchTests(unittest.TestCase):
    def setUp(self):
        self.box = Sandbox(self, fake_bwrap=True)
        self.box.tier("enforced")
        self.diff = self.box.home / "scratch/review.diff"
        self.diff.parent.mkdir()
        self.diff.write_text("fictitious diff\n")

    def test_an_ask_naming_an_unstaged_file_never_starts_a_seat(self):
        with self.assertRaisesRegex(ValueError, r"(?s)brief names host paths.*No model was "
                                    r"called.*review\.diff: this file is outside"):
            ask.start(f"Review {self.diff}.", "codex", context="blind", project=self.box.project, name="q1")
        self.assertEqual(self.box.calls("q1", "codex"), [])

    def test_a_staged_file_named_by_its_host_path_is_refused_with_its_new_name(self):
        with self.assertRaisesRegex(ValueError, "staged for the seat as materials/review.diff"):
            ask.start(f"Review {self.diff}.", "codex", context="blind", project=self.box.project,
                      files=[str(self.diff)], name="q2")

    def test_a_chair_note_is_checked_before_its_round_opens(self):
        root, _ = plan.prepare(self.box.plan(kind="room", rounds=2, scope="none", seats=[
            {"id": "x", "persona": "sec-urity", "harness": "codex", "model": "gpt-5.5",
             "effort": "low"}]), project_root=self.box.project)
        (root / "chair/r001.md").write_text(f"Also read {self.diff}.\n")
        with self.assertRaisesRegex(ValueError, r"chair note for round 1 \(chair/r001\.md\)"):
            round_.run_round(root, 1)
        self.assertNotIn("round-opened", (root / "run.log").read_text())


if __name__ == "__main__":
    unittest.main()
