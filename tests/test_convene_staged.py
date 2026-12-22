"""Staged reading: a phase's own materials, released when its round opens."""

import json
import os
import shutil
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from convene_support import Sandbox, environment_of

from convene import harnesses, plan, round as round_, staging
from convene.storage import read, write

REPORT = "[[report:materials]]"
HERE = "/home/u/workspace"


class StagedReadingTests(unittest.TestCase):
    def setUp(self):
        self.box = Sandbox(self)
        self.parts = self.box.root / "text"
        self.parts.mkdir()
        for name in ("one.md", "two.md", "three.md", "plate.png"):
            (self.parts / name).write_text(f"{name}\n")

    def prepare(self, phases, **fields):
        for number, phase in enumerate(phases, 1):
            phase.setdefault("name", f"part-{number}")
            phase.setdefault("rounds", 1)
            phase["materials"] = [str(self.parts / name) for name in phase.get("materials", ())]
        fields.setdefault("seats", [{"id": "reader", "persona": "consultant"}])
        fields.setdefault("scope", "none")
        fields.setdefault("visibility", "blind")
        fields.setdefault("brief", {"text": "Read each part as it comes."})
        data = {"schema": 1, "kind": "room", "title": "Staged", "harness": "claude",
                "context": "blind", "rounds": sum(p["rounds"] for p in phases),
                "phases": phases, **fields}
        path = self.box.root / "staged.json"
        path.write_text(json.dumps(data))
        return plan.prepare(path, project_root=self.box.project)

    def text(self, root, n, name, seat="reader"):
        return (root / "records" / seat / f"r{n:03d}" / name).read_text()

    def receipt(self, root, n, seat="reader"):
        return read(root / "records" / seat / f"r{n:03d}" / "receipt.json")

    def reading(self):
        return [{"materials": ["one.md"], "instruction": f"First. {REPORT} [[open:materials/one.md]]"},
                {"materials": ["two.md", "three.md"],
                 "instruction": f"Second. {REPORT} [[open:materials/two.md]] [[open:materials/gone.md]]"},
                {"instruction": f"Last. {REPORT} [[open:materials/three.md]]"}]

    def test_each_turn_sees_its_own_files_and_the_receipt_names_a_skipped_one(self):
        root, _ = self.prepare(self.reading())
        start = (environment_of(root) / "work/reader/START.md").read_text()
        self.assertNotIn(".md", start, "nothing says what is coming")
        self.assertNotIn("one of 1", start)
        played, why = round_.run(root)
        self.assertEqual((len(played), why), (3, "done"))
        for n, seen in ((1, "one.md"), (2, "one.md,three.md,two.md"), (3, "one.md,three.md,two.md")):
            self.assertIn(f"MATERIALS={seen}\n", self.text(root, n, "answer.md"))
        self.assertNotIn("two.md", self.text(root, 1, "prompt.md"))
        second = self.text(root, 2, "prompt.md")
        self.assertIn("New files for this turn", second)
        self.assertIn("- materials/two.md\n- materials/three.md\n", second)
        self.assertNotIn("- materials/one.md", second, "the session already holds it")
        self.assertNotIn("New files", self.text(root, 3, "prompt.md"))
        self.assertEqual(self.receipt(root, 1)["materials"],
                         {"opened": ["one.md"], "not_opened": []})
        got = self.receipt(root, 2)
        self.assertTrue(got["inputs_intact"])
        self.assertEqual(got["materials"], {"opened": ["one.md", "two.md"],
                                            "not_opened": ["three.md"]})
        skipped = [w for w in got["warnings"] if w.startswith("answered without opening")]
        self.assertEqual(len(skipped), 1)
        self.assertTrue(skipped[0].endswith("show: three.md"), skipped)
        self.assertEqual(self.receipt(root, 3)["materials"]["not_opened"], [])
        self.assertIn("opened 2 of 3 materials", round_.render_status(round_.status(root)))

    def test_a_tier_that_hides_nothing_says_the_stages_are_advisory(self):
        root, _ = self.prepare(self.reading())
        round_.run(root)
        said = [any(w.startswith("staged reading is advisory") for w in
                    self.receipt(root, n)["warnings"]) for n in (1, 2, 3)]
        self.assertEqual(said, [True, False, False])

    @unittest.skipUnless(sys.platform.startswith("linux") and shutil.which("/usr/bin/bwrap"),
                         "needs the real bubblewrap")
    def test_a_jailed_reader_cannot_reach_a_later_stage(self):
        self.box.tier("enforced")
        phases = self.reading()
        root, _ = self.prepare(phases, brief={
            "text": f"[[stub:canary]] [[probe:{self.box.cache}]] Read."})
        held = environment_of(root) / "held/01/two.md"
        self.assertTrue(held.is_file())
        round_.run(root)
        first = self.text(root, 1, "answer.md")
        self.assertIn("PROBE=absent", first, "the held files are not in the jail")
        self.assertIn("MATERIALS=one.md\n", first)
        self.assertIn("MATERIALS=one.md,three.md,two.md\n", self.text(root, 2, "answer.md"))
        self.assertFalse([w for n in (1, 2, 3) for w in self.receipt(root, n)["warnings"]
                          if "advisory" in w])

    def test_only_the_seats_a_phase_names_receive_its_files(self):
        root, _ = self.prepare(
            [{"materials": ["one.md"]}, {"materials": ["two.md"], "seats": ["b"]}],
            seats=[{"id": "a", "persona": "consultant"}, {"id": "b", "persona": "consultant"}])
        round_.run(root)
        work = environment_of(root) / "work"
        self.assertEqual(sorted(p.name for p in (work / "a/materials").iterdir()), ["one.md"])
        self.assertEqual(sorted(p.name for p in (work / "b/materials").iterdir()),
                         ["one.md", "two.md"])

    def test_a_reader_whose_session_was_lost_is_told_of_every_file_so_far(self):
        root, _ = self.prepare(self.reading())
        round_.run(root, rounds=1)
        state = root / "records/reader/state.json"
        write(state, {**read(state), "session_id": None})
        round_.run(root, rounds=2)
        self.assertIn("- materials/one.md\n- materials/two.md\n- materials/three.md",
                      self.text(root, 2, "prompt.md"))

    def test_an_image_is_attached_to_the_codex_turn_that_releases_it(self):
        root, _ = self.prepare([{"materials": ["one.md"]}, {"materials": ["plate.png"]}, {}],
                               harness="codex")
        round_.run(root)
        attached = [[a.rsplit("/", 1)[1] for a in call["argv"] if a.startswith("--image=")]
                    for call in self.box.calls("reader", "codex")]
        self.assertEqual(attached, [[], ["plate.png"], []])
        self.assertIn("attached to this message", self.text(root, 2, "prompt.md"))
        self.assertEqual(self.receipt(root, 2)["materials"]["opened"], ["plate.png"])

    def test_a_file_held_back_in_name_only_is_refused(self):
        inside = self.box.project / "docs.md"
        def phases():
            return [{"name": "a", "rounds": 1}, {"name": "b", "rounds": 1,
                                                "materials": [{"path": str(inside)}]}]
        def prepare(**fields):
            path = self.box.root / "p.json"
            path.write_text(json.dumps({
                "schema": 1, "kind": "room", "title": "T", "harness": "claude", "rounds": 2,
                "context": "blind", "brief": {"text": "Read."}, "phases": phases(),
                "seats": [{"id": "r", "persona": "consultant", **fields}]}))
            return plan.prepare(path, project_root=self.box.project)
        self.box.tier("enforced")
        for fields in ({"scope": "repo"}, {"scope": "clone", "tools": "write"}):
            with self.assertRaisesRegex(ValueError, "could open it in the repository before that"):
                prepare(**fields)
        with self.assertRaisesRegex(ValueError, "cannot read them"):
            prepare(tools="none")
        with self.assertRaisesRegex(ValueError, "print it from git history before that"):
            prepare(scope="repo", hide=["docs.md"])
        prepare(scope="none")
        prepare(scope="repo", hide=["docs.md", ".git"])
        # What git holds is found by its content under another name, by its
        # path once it has changed, and in another checkout of the repository.
        copied = self.box.root / "copy.md"
        copied.write_bytes(inside.read_bytes())
        inside.write_text("a new draft\n")
        with self.assertRaisesRegex(ValueError, "print it from git history"):
            prepare(scope="repo", hide=["docs.md"])
        linked = self.box.root / "linked"
        self.box.git("worktree", "add", "-q", "--detach", str(linked))
        (linked / "docs.md").write_text("another draft\n")
        for inside in (copied, linked / "docs.md"):
            with self.assertRaisesRegex(ValueError, "print it from git history"):
                prepare(scope="repo")
            with self.assertRaisesRegex(ValueError, "since its clone carries it"):
                prepare(scope="clone", tools="write")
        inside = self.box.root / "new.md"
        inside.write_text("never committed\n")
        prepare(scope="repo")
        prepare(scope="clone", tools="write")

    def test_a_file_every_jail_holds_cannot_be_held_back(self):
        self.box.tier("enforced")
        system = next(p for p in Path("/usr/share").rglob("*") if p.is_file()
                      and not p.is_symlink() and os.access(p, os.R_OK) and p.stat().st_size)
        def prepare(source, **fields):
            path = self.box.root / "p.json"
            path.write_text(json.dumps({
                "schema": 1, "kind": "room", "title": "T", "harness": "claude", "rounds": 2,
                "context": "blind", "scope": "none", "brief": {"text": "Read."},
                "seats": [{"id": "r", "persona": "consultant"}], "phases": [
                    {"name": "a", "rounds": 1},
                    {"name": "b", "rounds": 1, "materials": [{"path": str(source)}]}], **fields}))
            return plan.prepare(path, project_root=self.box.project)
        with self.assertRaisesRegex(ValueError, "every jail holds that directory"):
            prepare(system)
        # The operator's own harness home is in the jail under full context.
        note = self.box.home / ".claude/note.md"
        note.parent.mkdir(exist_ok=True)
        note.write_text("mine\n")
        prepare(note)
        with self.assertRaisesRegex(ValueError, "every jail holds that directory"):
            prepare(note, context="full")
        with patch.dict(os.environ, XDG_CACHE_HOME="/var/lib/somewhere"), \
                self.assertRaisesRegex(ValueError, "set XDG_CACHE_HOME"):
            prepare(note)

    def test_a_glob_counts_only_for_the_files_its_turn_had(self):
        root, _ = self.prepare([
            {"materials": ["one.md"], "instruction": "[[run:cat materials/*.md]]"},
            {"materials": ["two.md", "three.md"], "instruction": "[[run:cat materials/two.md]]"}],
            harness="codex")
        round_.run(root)
        self.assertEqual(self.receipt(root, 1)["materials"]["opened"], ["one.md"])
        self.assertEqual(self.receipt(root, 2)["materials"],
                         {"opened": ["one.md", "two.md"], "not_opened": ["three.md"]})

    def test_one_name_in_two_phases_is_refused(self):
        with self.assertRaisesRegex(ValueError, "two materials land at materials/one.md"):
            self.prepare([{"materials": ["one.md"]}, {"materials": ["one.md"]}])


class OpenedTests(unittest.TestCase):
    """Which staged files a turn's tool calls show it opened."""

    PATHS = ["ch1.md", "ch2.md", "notes/a.md"]

    def opened(self, *commands, files=()):
        return staging.opened(self.PATHS, files, [c if isinstance(c, tuple) else (c, "")
                                                  for c in commands], HERE)

    def test_paths_named_or_matched_by_a_command_that_reads(self):
        for command, expect in (
                ("/bin/bash -lc 'cat materials/ch1.md'", ["ch1.md"]),
                ("sed -n '1,200p' /home/u/workspace/materials/ch2.md | head", ["ch2.md"]),
                ("cat materials/*.md", ["ch1.md", "ch2.md"]),
                ("cat materials/*/*.md", ["notes/a.md"]),
                ("cat ~/workspace/materials/ch1.md", ["ch1.md"]),
                ("cat docs/materials/ch1.md /repo/materials/ch2.md", []),
                ("cd materials/notes && cat a.md", ["notes/a.md"]),
                ("cd elsewhere && cat ch1.md", []),
                ("cat materials/ch{1,2}.md", ["ch1.md", "ch2.md"]),
                ("cd materials && cat ch1.md notes/a.md", ["ch1.md", "notes/a.md"]),
                ("wc -l materials/*; nl -ba materials/ch2.md", ["ch2.md"]),
                ("ls materials && find materials/ -name ch1.md", []),
                ("rg -n word materials/ch1.md", []),
                ("cat ch1.md", []),
                ("cat materials/ch1.markdown", []),
                ('text(await tools.exec_command({cmd:"cat materials/ch1.md\\nwc materials/ch2.md"}))',
                 ["ch1.md"])):
            with self.subTest(command=command):
                self.assertEqual(self.opened(command), expect)
        self.assertEqual(staging.opened(["a[1].md"], ["materials/a[1].md"], [], HERE),
                         ["a[1].md"])
        self.assertEqual(staging.opened([".env", "a"], [], [("cat materials/*", "")], HERE), ["a"])
        self.assertEqual(self.opened(files=["/home/u/workspace/materials/ch1.md", "materials/ch2.md",
                                            "/elsewhere/ch1.md"]), ["ch1.md", "ch2.md"])

    def test_a_command_that_could_not_read_a_file_opened_nothing(self):
        for command, output, expect in (
                ("cat materials/ch1.md materials/ch2.md || true",
                 "cat: materials/ch1.md: No such file or directory\ntext two", ["ch2.md"]),
                ("cd materials && head ch1.md; true",
                 "head: cannot open 'ch1.md' for reading: No such file or directory", []),
                ("python3 -c 'print(open(\"materials/ch1.md\").read())'; true",
                 "FileNotFoundError: [Errno 2] No such file or directory: 'materials/ch1.md'", []),
                ("cat materials/ch1.md", "The note said: No such file or directory", ["ch1.md"])):
            with self.subTest(command=command):
                self.assertEqual(self.opened((command, output)), expect)

    def test_each_harness_reports_only_the_reads_that_succeeded(self):
        record = Path(Sandbox(self).root) / "record"
        record.mkdir()
        def rows(*values):
            (record / "events.jsonl").write_text("".join(json.dumps(v) + "\n" for v in values))
        def seen(harness, native=()):
            return staging.opened(self.PATHS, *harnesses.get(harness).file_access(record, native),
                                  HERE)
        def step(tool, state="DONE", output="4 lines", **given):
            return {"event": "step_update", "step_update": {
                "step_type": "tool", "state": state, "tool_name": tool,
                "tool_info": {"parameters": given, "output": output}}}
        rows(step("read_file", Path=f"{HERE}/materials/ch1.md", StartLine="1"),
             step("run_command", CommandLine="cat materials/ch2.md"),
             step("write_file", Path="materials/notes/a.md"))
        self.assertEqual(seen("agy"), ["ch1.md", "ch2.md"])
        rows(step("read_file", state="ACTIVE", Path="materials/ch1.md"),
             step("read_file", output="Error: file not found", Path="materials/ch2.md"))
        self.assertEqual(seen("agy"), [])
        def use(number, name, error, **given):
            return [{"type": "assistant", "message": {"content": [
                        {"type": "tool_use", "id": number, "name": name, "input": given}]}},
                    {"type": "user", "message": {"content": [
                        {"type": "tool_result", "tool_use_id": number, "is_error": error,
                         "content": [{"type": "text", "text": "x"},
                                     {"type": "image", "source": {"data": "AA"}}]}]}}]
        rows(*use("1", "Read", False, file_path=f"{HERE}/materials/ch1.md"),
             *use("2", "Bash", True, command="cat materials/ch2.md"),
             use("3", "Read", False, file_path=f"{HERE}/materials/notes/a.md")[0])
        self.assertEqual(seen("claude"), ["ch1.md"], "one failed and one never returned")
        rows({"type": "item.completed", "item": {
            "type": "command_execution", "exit_code": 1, "command": "cat materials/ch2.md"}})
        def call(output):
            return [{"type": "response_item", "payload": {
                        "type": "custom_tool_call", "call_id": "c", "name": "exec",
                        "input": 'text(await tools.exec_command({cmd:"cat materials/ch1.md"}))'}},
                    {"type": "response_item", "payload": {
                        "type": "custom_tool_call_output", "call_id": "c", "output": output}}]
        def blocks(*texts):
            return [{"type": "input_text", "text": t} for t in texts]
        for output, expect in (
                (blocks("Script completed\nOutput:\n", "chapter text"), ["ch1.md"]),
                (blocks("Script completed\n", '{"exit_code": 0, "output": "x"}'), ["ch1.md"]),
                (blocks("Script completed\n", '{"exit_code": 1, "output": ""}'), []),
                (blocks("Script completed\n", "cat: materials/ch1.md: No such file or directory"), []),
                (blocks("Script failed\n", "TypeError"), []),
                ("Chunk ID: 1\nProcess exited with code 1\nOutput:\n", []),
                ('{"output": "x", "metadata": {"exit_code": 0}}', ["ch1.md"])):
            with self.subTest(output=output):
                self.assertEqual(seen("codex", call(output)), expect)
        self.assertEqual(seen("codex", call("x")[:1]), [], "a call with no result")


if __name__ == "__main__":
    unittest.main()
