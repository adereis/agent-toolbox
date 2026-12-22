"""Plan validation, freezing and staging for the convene plugin."""

import json
import os
import unittest
from pathlib import Path

from convene_support import PLUGIN, Sandbox, environment_of  # noqa: F401  (sets sys.path)

from convene import harnesses, instruments, personas, plan, round as round_, runs
from convene.presets import panel
from convene.storage import read


class PlanTests(unittest.TestCase):
    def setUp(self):
        self.box = Sandbox(self)

    def prepare(self, path, **kwargs):
        kwargs.setdefault("project_root", self.box.project)
        kwargs.setdefault("range_spec", "HEAD~1..HEAD")
        return plan.prepare(path, **kwargs)

    def test_panel_freezes_defaults_materials_and_start_text(self):
        root, frozen = self.prepare(self.box.plan(materials=[
            {"path": "docs.md", "label": "the design note"}]))
        self.assertTrue((root / "plan.json").is_file())
        self.assertEqual(read(root / "plan-digest.json")["sha256"],
                         __import__("convene.storage", fromlist=["digest"]).digest(root / "plan.json"))
        seat = frozen["seats"][0]
        self.assertEqual(seat["scope"], "repo", "a panel stands in the read-only repository")
        self.assertEqual(seat["isolation"], "private-home")
        self.assertEqual(seat["tools"], "read")
        self.assertEqual(seat["model"], "opus")
        self.assertEqual(sorted(seat["reads"]), ["diff.patch", "docs.md", "log.txt"])
        start = (environment_of(root) / "work/skeptic/START.md").read_text()
        self.assertIn("Quinn T. Shun", start)
        self.assertIn("the design note (materials/docs.md)", start)
        self.assertIn("Break addition", (environment_of(root) / "work/skeptic/materials/log.txt").read_text())
        self.assertIn("-    return a + b", (environment_of(root) / "work/skeptic/materials/diff.patch").read_text())
        self.assertNotIn("opus", start.lower(), "model names never reach a seat")
        self.assertIn("Report findings", start)
        self.assertTrue((root / ".gitignore").exists())
        self.assertTrue(str(root).startswith(str(self.box.state)), "state lives under XDG, not the project")

    def test_a_range_limited_to_paths_presents_only_what_touches_them(self):
        base = self.box.git("rev-parse", "HEAD").strip()
        def commit(path, text, message):
            (self.box.project / path).parent.mkdir(exist_ok=True)
            (self.box.project / path).write_text(text)
            self.box.git("add", ".")
            self.box.git("commit", "-q", "-m", message)
        commit("src/one.py", "one\n", "Change the source")
        commit("docs.md", "other\n", "Change the notes")
        # A side branch that touches the path and undoes it: git's default
        # history would leave both commits out.
        self.box.git("checkout", "-q", "-b", "side")
        commit("src/two.py", "two\n", "Try something")
        self.box.git("revert", "--no-edit", "HEAD")
        self.box.git("checkout", "-q", "main")
        commit("docs.md", "another\n", "Change the notes again")
        self.box.git("merge", "-q", "--no-ff", "--no-edit", "side")
        spec = f"{base}..HEAD"
        for how in ({"range_paths": ["src/"]}, {}):
            with self.subTest(how=how):
                path = self.box.plan(panel=None if how else {"paths": ["src/"]})
                root, frozen = self.prepare(path, range_spec=spec, **how)
                got = environment_of(root) / "work/skeptic/materials"
                log, diff = (got / "log.txt").read_text(), (got / "diff.patch").read_text()
                self.assertIn("Change the source", log)
                self.assertIn("Try something", log)
                self.assertNotIn("Change the notes", log)
                self.assertIn("src/one.py", diff)
                self.assertNotIn("docs.md", diff)
                self.assertEqual((len(frozen["delta"]["commits"]), frozen["delta"]["left_out"]),
                                 (3, 3))
                self.assertIn("limited to these paths: src/", frozen["brief"]["text"])
        with self.assertRaisesRegex(ValueError, r"no commits under lib/.*\(6 touch other paths\)"):
            self.prepare(self.box.plan(), range_spec=spec, range_paths=["lib/"])
        with self.assertRaisesRegex(ValueError, "kind = \"panel\" only"):
            self.prepare(self.box.plan(kind="room"), range_spec=None, range_paths=["src/"])
        (self.box.project / "docs.md").write_text("uncommitted\n")
        (self.box.project / "src/new.py").write_text("untracked\n")
        root, _ = self.prepare(self.box.plan(), range_spec="HEAD", range_paths=["src/"])
        got = environment_of(root) / "work/skeptic/materials"
        self.assertIn("src/new.py", (got / "log.txt").read_text())
        self.assertNotIn("docs.md", (got / "log.txt").read_text())
        self.assertEqual((got / "diff.patch").read_text(), "")
        with self.assertRaisesRegex(ValueError, "clean under app.py"):
            self.prepare(self.box.plan(), range_spec="HEAD", range_paths=["app.py"])

    def test_hide_is_refused_where_it_would_hide_nothing(self):
        clone = {"kind": "room", "scope": "clone", "tools": "write"}
        for tier, fields, why in (
                ("enforced", {"hide": ["docs.mdd"]}, "docs.mdd does not exist; check the spelling"),
                ("enforced", {"hide": ["../state"]}, "not inside the repository"),
                ("enforced", {"hide": "docs.md"}, "must be a list of paths"),
                ("enforced", {"ignored": "no"}, "ignored must be true"),
                ("enforced", {"hide": ["docs.md"], **clone}, "a clone carries every tracked file"),
                ("private-home", {"hide": ["docs.md"]}, "only the jail"),
                ("private-home", {"ignored": False}, "only the jail")):
            with self.subTest(tier=tier, **fields):
                self.box.tier(tier)
                with self.assertRaisesRegex(ValueError, why):
                    self.prepare(self.box.plan(**fields),
                                 range_spec=None if "kind" in fields else "HEAD~1..HEAD")

    def test_a_seat_without_a_repository_has_nothing_to_hide(self):
        _, frozen = self.prepare(self.box.plan(hide=["docs.md"], scope="none"))
        self.assertEqual(frozen["seats"][0]["hide"], [])

    def test_records_stay_in_state_and_the_environment_goes_to_a_tagged_cache(self):
        """A backup keeps the records and can skip what the seats ran in."""
        root, frozen = self.prepare(self.box.plan())
        base = self.box.cache / "agent-toolbox/convene"
        environment = base / root.parent.name / root.name
        self.assertEqual(frozen["environment"], str(environment))
        self.assertEqual(root.parent.parent, self.box.state / "agent-toolbox/convene")
        self.assertTrue((environment / "work/skeptic/START.md").is_file())
        self.assertTrue((environment / "homes/skeptic").is_dir())
        self.assertEqual(oct((environment / "homes/skeptic").stat().st_mode & 0o777), "0o700")
        self.assertFalse((root / "work").exists(), "no workspace among the records")
        self.assertFalse((root / "homes").exists(), "no private home among the records")
        tag = (base / "CACHEDIR.TAG").read_text()
        self.assertTrue(tag.startswith("Signature: 8a477f597d28d172789f06886806bc55\n"),
                        "the exact signature tag-aware backups test for")
        self.assertIn("*", (environment / ".gitignore").read_text())
        self.assertEqual(runs.environment(root, frozen), environment)
        self.assertEqual(runs.seat_work(root, frozen, "skeptic"), environment / "work/skeptic")

    def test_run_names_are_dated_and_do_not_collide(self):
        first, _ = self.prepare(self.box.plan())
        second, _ = self.prepare(self.box.plan())
        self.assertNotEqual(first, second)
        self.assertTrue(second.name.endswith("-2"))
        with self.assertRaisesRegex(ValueError, "run exists"):
            self.prepare(self.box.plan(), name=first.name)
        # An environment outlives its deleted records: the name stays taken,
        # so a new run never inherits an old run's homes and workspaces.
        orphan = environment_of(second)
        __import__("shutil").rmtree(second)
        with self.assertRaisesRegex(ValueError, f"or its environment {orphan}"):
            self.prepare(self.box.plan(), name=second.name)
        third, _ = self.prepare(self.box.plan())
        self.assertTrue(third.name.endswith("-3"))

    def test_tools_none_cannot_take_materials(self):
        with self.assertRaisesRegex(ValueError, "cannot read materials"):
            self.prepare(self.box.plan(seats=[{"id": "a", "persona": "sec-urity", "tools": "none"}]))

    def test_codex_seat_resolves_effort_and_window_from_the_catalog(self):
        root, frozen = self.prepare(self.box.plan(seats=[
            {"id": "a", "persona": "sec-urity", "harness": "codex", "model": "gpt-5-6-sol",
             "effort": "xhigh"}]))
        seat = frozen["seats"][0]
        self.assertEqual(seat["model"], "gpt-5.6-sol")
        self.assertEqual(seat["context_window"], 872000)
        with self.assertRaisesRegex(ValueError, "supports efforts"):
            self.prepare(self.box.plan(seats=[{"id": "a", "persona": "sec-urity",
                                               "harness": "codex", "model": "gpt-5.5",
                                               "effort": "xhigh"}]))
        with self.assertRaisesRegex(ValueError, "does not list"):
            self.prepare(self.box.plan(seats=[{"id": "a", "persona": "sec-urity",
                                               "harness": "codex", "model": "gpt-9"}]))

    def test_claude_seat_resolves_user_shorthand_without_a_version_list(self):
        """`opus-5.5` is what a person says; `claude-opus-5-5` is what the CLI takes."""
        for said, taken in (("opus-5.5", "claude-opus-5-5"), ("Opus-5", "claude-opus-5"),
                            ("claude-opus", "opus"), ("Fable", "fable"),
                            ("claude-unreleased-9", "claude-unreleased-9")):
            with self.subTest(model=said):
                root, frozen = self.prepare(self.box.plan(seats=[
                    {"id": "a", "persona": "sec-urity", "harness": "claude", "model": said}]))
                self.assertEqual(frozen["seats"][0]["model"], taken)
        # An id nothing lists still runs, so a release needs no code change,
        # but the plan records that only the receipt will verify it.
        self.assertIn("receipt verifies",
                      harnesses.get("claude").resolve("claude-unreleased-9", "high")["catalog"])
        # A string that is neither an alias nor a Claude version is refused
        # here rather than at launch, where it returns `unrecognized_model`.
        for bogus in ("opus5", "gpt-5", "terra"):
            with self.subTest(model=bogus):
                with self.assertRaisesRegex(ValueError, "not a name Claude Code accepts"):
                    self.prepare(self.box.plan(seats=[
                        {"id": "a", "persona": "sec-urity", "harness": "claude",
                         "model": bogus}]))

    def test_codex_family_resolves_to_its_newest_listed_version(self):
        """A plan says `terra`; a Terra released tomorrow needs no code change."""
        root, frozen = self.prepare(self.box.plan(seats=[
            {"id": "a", "persona": "sec-urity", "harness": "codex", "model": "Terra"}]))
        seat = frozen["seats"][0]
        # Newer than gpt-5.4-terra; the hidden gpt-7-terra is Codex's own.
        self.assertEqual(seat["model"], "gpt-5.6-terra")
        self.assertEqual(seat["model_requested"], "Terra")
        self.assertEqual(seat["context_window"], 872000)
        self.assertIn("codex/gpt-5.6-terra (from Terra) effort=high",
                      round_.render_status(round_.status(root)))
        # A family with a single member, newer than every other family.
        root, frozen = self.prepare(self.box.plan(seats=[
            {"id": "a", "persona": "sec-urity", "harness": "codex", "model": "astra"}]))
        self.assertEqual(frozen["seats"][0]["model"], "gpt-6-astra")
        # An exact slug pins, and records no family.
        root, frozen = self.prepare(self.box.plan(seats=[
            {"id": "a", "persona": "sec-urity", "harness": "codex", "model": "gpt-5.4-terra"}]))
        self.assertEqual(frozen["seats"][0]["model"], "gpt-5.4-terra")
        self.assertNotIn("model_requested", frozen["seats"][0])
        # An unknown family is refused with the families that exist.
        with self.assertRaisesRegex(ValueError, "families gpt, gpt-astra, gpt-sol, gpt-terra"):
            self.prepare(self.box.plan(seats=[
                {"id": "a", "persona": "sec-urity", "harness": "codex", "model": "nova"}]))
        # Without a catalog a family cannot resolve, and says what would.
        (self.box.home / ".codex/models_cache.json").unlink()
        with self.assertRaisesRegex(ValueError, "is a family.*start codex once"):
            self.prepare(self.box.plan(seats=[
                {"id": "a", "persona": "sec-urity", "harness": "codex", "model": "terra"}]))

    def test_family_resolution_rules(self):
        slugs = ["gpt-5.5", "gpt-5.4-terra", "gpt-5.10-terra", "gpt-6-terra-mini",
                 "gemini-3.8-flash", "gemini-4-neon", "gemini-4-carbon",
                 "claude-haiku-4-5-20251001"]
        pick = harnesses.newest_in_family
        # Versions compare as numbers, so 5.10 is newer than 5.4, and the
        # plainest member wins: the newer gpt-6-terra-mini is not `terra`.
        self.assertEqual(pick("terra", slugs), "gpt-5.10-terra")
        self.assertEqual(pick("terra-mini", slugs), "gpt-6-terra-mini")
        self.assertEqual(pick("Gemini-Carbon", slugs), "gemini-4-carbon")
        self.assertEqual(pick("neon", slugs), "gemini-4-neon")
        self.assertEqual(pick("haiku", slugs), "claude-haiku-4-5-20251001")
        self.assertIsNone(pick("luna", slugs))
        with self.assertRaisesRegex(ValueError, r"more than one family \(gemini-carbon, gemini-flash, gemini-neon\)"):
            pick("gemini", slugs)
        self.assertTrue(harnesses.is_family("neon"))
        self.assertFalse(harnesses.is_family("gpt-5.6-terra"))
        # The served id satisfies a family when it carries every family word;
        # `fable` failed here once, because only three aliases were known.
        match = harnesses.model_matches
        self.assertTrue(match("fable", "claude-fable-5-1"))
        self.assertTrue(match("opus", "claude-opus-5-5"))
        self.assertFalse(match("opus", "claude-sonnet-5"))
        self.assertTrue(match("claude-opus-5-5", "claude-opus-5-5-20260901"))
        self.assertFalse(match("claude-opus-5", "claude-opus-5-5"))
        self.assertFalse(match("opus", None))

    def test_a_seat_without_a_model_takes_its_own_harness_default(self):
        """One default across harnesses would hand `opus` to Gemini."""
        self.assertIsNone(plan.DEFAULTS["model"], "no cross-harness model default")
        for name, expected in (("claude", "opus"), ("codex", "terra"),
                               ("agy", "neon")):
            with self.subTest(harness=name):
                self.assertEqual(harnesses.get(name).default_model, expected)
        # Stated as invariants, not as a list: a harness added later that
        # forgets a default would pass `None` to a CLI as the string "None",
        # and one that names a version would go stale at the next release.
        for name, harness in harnesses.registry().items():
            with self.subTest(harness=name):
                self.assertIsNotNone(harness.default_model,
                                     f"{name} must name the model a seat gets by default")
                self.assertTrue(harnesses.is_family(harness.default_model),
                                f"{name} must default to a family, not a version")
        # End to end, where the plan names no model at any level, for each
        # harness whose catalog the sandbox can stand in for.
        for name, expected, extra in (("claude", "opus", {}),
                                      ("codex", "gpt-5.6-terra", {}),
                                      ("agy", "gemini-4-neon-high", {"context": "full"})):
            with self.subTest(harness=name):
                root, frozen = self.prepare(self.box.plan(model=None, seats=[
                    {"id": "a", "persona": "sec-urity", "harness": name, **extra}]))
                self.assertEqual(frozen["seats"][0]["model"], expected)

    def test_an_audited_harness_widens_an_inherited_tool_set_and_says_so(self):
        """A review panel writes `tools = "read"` once, for every seat."""
        root, frozen = self.prepare(self.box.plan(tools="read", seats=[
            {"id": "a", "persona": "sec-urity", "harness": "agy",
             "model": "gemini-4-carbon", "context": "full"}]))
        seat = frozen["seats"][0]
        self.assertEqual(seat["tools"], "write")
        self.assertEqual(seat["tools_relaxed"]["requested"], "read")
        self.assertEqual(seat["tools_relaxed"]["used"], "write")
        # Named on the seat it is refused, because widening past what the
        # plan spelled out for this seat is not a default to be corrected.
        with self.assertRaisesRegex(ValueError, "cannot confine a seat"):
            self.prepare(self.box.plan(seats=[
                {"id": "a", "persona": "sec-urity", "harness": "agy",
                 "model": "gemini-4-carbon", "context": "full", "tools": "read"}]))

    def test_every_harness_can_take_raw_arguments_from_the_plan(self):
        """`agy` is a first-class harness, so `agy_args` must reach the seat."""
        for harness in ("claude", "codex", "agy"):
            with self.subTest(harness=harness):
                self.assertIn(f"{harness}_args", plan.ACCESS_FIELDS)
                self.assertIn(f"{harness}_args", plan.DEFAULTS)

    def test_unsupported_plan_shapes_are_refused_by_name(self):
        for fields, message in (
            ({"synthesis": {"by": "skeptic"}}, "needs at least one other seat"),
            ({"synthesis": {"by": 3}}, "synthesis.by must be"),
            ({"scope": "clone"}, "needs tools"),
            ({"phases": [{"name": "a", "rounds": 1, "deliverable": "changes.patch"}]},
             "captured from a clone seat"),
        ):
            with self.subTest(fields=fields), self.assertRaisesRegex(ValueError, message):
                self.prepare(self.box.plan(**fields))

    def test_a_deliverable_needs_a_seat_that_can_write_files(self):
        """A read-only seat used to post and silently never write the file."""
        def seats():
            return [{"id": "reader", "persona": "quinn-t-shun"},
                    {"id": "writer", "persona": "archie-tecture", "tools": "write"}]
        with self.assertRaisesRegex(ValueError, "asks seat 'reader' for notes.md, but tools = "
                                                "\"read\" cannot write files.*tools = \"write\""):
            self.prepare(self.box.plan(seats=seats(), phases=[
                {"name": "notes", "rounds": 1, "deliverable": "notes.md"}]))
        # A seat the phase leaves out is not asked for the file.
        _, frozen = self.prepare(self.box.plan(seats=seats(), phases=[
            {"name": "notes", "rounds": 1, "seats": ["writer"], "deliverable": "notes.md"}]))
        self.assertEqual(frozen["phases"][0]["deliverable"], "notes.md")

    def test_unknown_persona_names_where_it_looked(self):
        with self.assertRaisesRegex(ValueError, "unknown persona 'nobody'.*personas list"):
            self.prepare(self.box.plan(seats=[{"id": "a", "persona": "nobody"}]))

    def test_project_persona_shadows_plugin_persona(self):
        directory = self.box.project / ".convene/personas"
        directory.mkdir(parents=True)
        (directory / "quinn-t-shun.json").write_text(json.dumps({
            "schema_version": 1, "id": "quinn-t-shun", "revision": 7, "label": "Local Quinn",
            "description": "project override", "tags": ["skeptic"], "prompt": "You are Local Quinn."}))
        root, frozen = self.prepare(self.box.plan())
        self.assertEqual(frozen["seats"][0]["persona"]["profile"]["revision"], 7)
        self.assertIn("You are Local Quinn.", (environment_of(root) / "work/skeptic/START.md").read_text())

    def test_instruction_files_never_travel_as_materials(self):
        for path in ("AGENTS.md", "docs/../CLAUDE.md", ".claude/settings.json"):
            with self.subTest(path=path), self.assertRaisesRegex(ValueError, "instruction files|plain relative path"):
                self.prepare(self.box.plan(materials=[{"path": path}]))

    def test_symlinked_material_is_refused(self):
        (self.box.project / "link.md").symlink_to(self.box.project / "docs.md")
        with self.assertRaisesRegex(ValueError, "symlink"):
            self.prepare(self.box.plan(materials=[{"path": "link.md"}]))

    def test_a_directory_material_expands_to_its_files(self):
        """A folder of screenshots is one entry; hidden files stay behind."""
        shots = self.box.project / "m"
        (shots / "mobile").mkdir(parents=True)
        (shots / "a.jpg").write_bytes(b"jpeg")
        (shots / "mobile/b.png").write_bytes(b"png")
        (shots / ".DS_Store").write_bytes(b"junk")
        (shots / ".cache").mkdir()
        (shots / ".cache/c.png").write_bytes(b"hidden")
        root, frozen = self.prepare(self.box.plan(materials=[
            {"path": "m", "label": "the screenshots"}]))
        work = environment_of(root) / "work/skeptic/materials"
        self.assertEqual((work / "m/a.jpg").read_bytes(), b"jpeg")
        self.assertEqual((work / "m/mobile/b.png").read_bytes(), b"png")
        self.assertFalse((work / "m/.DS_Store").exists())
        self.assertFalse((work / "m/.cache").exists())
        start = (work.parent / "START.md").read_text()
        self.assertIn("- the screenshots, a.jpg (materials/m/a.jpg, image)", start)
        self.assertIn("- the screenshots, mobile/b.png (materials/m/mobile/b.png, image)", start)

    def test_an_absolute_or_home_relative_material_lands_under_its_name(self):
        """Host files outside the project are a normal input, as a scratchpad's are."""
        scratch = self.box.home / "tmp/review"
        scratch.mkdir(parents=True)
        (scratch / "proposal.md").write_text("fictitious proposal\n")
        (scratch / "shots").mkdir()
        (scratch / "shots/home.png").write_bytes(b"png")
        root, frozen = self.prepare(self.box.plan(materials=[
            {"path": str(scratch / "proposal.md")},
            {"path": "~/tmp/review/shots"},
            {"path": str(scratch / "proposal.md"), "as": "copy/proposal.md"}]))
        work = environment_of(root) / "work/skeptic/materials"
        self.assertEqual((work / "proposal.md").read_text(), "fictitious proposal\n")
        self.assertEqual((work / "shots/home.png").read_bytes(), b"png")
        self.assertTrue((work / "copy/proposal.md").is_file())
        sources = {m["path"]: m["source"].get("path") for m in frozen["materials"]}
        self.assertEqual(sources["shots/home.png"], str(scratch / "shots/home.png"))

    def test_two_materials_landing_on_one_path_are_refused(self):
        for name in ("one", "two"):
            (self.box.home / name).mkdir()
            (self.box.home / name / "home.png").write_bytes(name.encode())
        with self.assertRaisesRegex(ValueError, "two materials land at materials/home.png"):
            self.prepare(self.box.plan(materials=[{"path": str(self.box.home / "one/home.png")},
                                                  {"path": str(self.box.home / "two/home.png")}]))
        with self.assertRaisesRegex(ValueError, "is a file and also the folder"):
            self.prepare(self.box.plan(materials=[{"path": "docs.md", "as": "one"},
                                                  {"path": str(self.box.home / "one")}]))

    def test_a_directory_material_refuses_links_and_emptiness(self):
        (self.box.project / "m").mkdir()
        (self.box.project / "m/link.md").symlink_to(self.box.project / "docs.md")
        with self.assertRaisesRegex(ValueError, "holds a symlink, link.md"):
            self.prepare(self.box.plan(materials=[{"path": "m"}]))
        (self.box.project / "m/link.md").unlink()
        with self.assertRaisesRegex(ValueError, "holds no files"):
            self.prepare(self.box.plan(materials=[{"path": "m"}]))
        with self.assertRaisesRegex(ValueError, "material not found"):
            self.prepare(self.box.plan(materials=[{"path": "/no/such/file.png"}]))

    def test_range_resolution(self):
        with self.assertRaisesRegex(ValueError, "covers no commits"):
            panel.resolve_range(self.box.project, "HEAD..HEAD")
        with self.assertRaisesRegex(ValueError, "not a git range"):
            panel.resolve_range(self.box.project, "main")
        with self.assertRaisesRegex(ValueError, "working tree, and it is clean"):
            panel.resolve_range(self.box.project, "HEAD")
        (self.box.project / "app.py").write_text("changed\n")
        delta = panel.resolve_range(self.box.project, "HEAD")
        self.assertEqual(delta["kind"], "worktree")
        staged = panel.materials(self.box.project, delta)
        self.assertIn("changed", staged[0]["text"])

    def test_plugin_catalogs_validate(self):
        names = set(personas.catalog())
        self.assertEqual(names, {"quinn-t-shun", "ada-versary", "connie-tinuity", "emma-pirical",
                                 "sec-urity", "axel-cess", "archie-tecture", "tess-tcase",
                                 "xavier-pert", "percy-formance", "consultant"})
        self.assertEqual(set(instruments.catalog()), {"review", "design", "implement", "synthesize", "judge"})
        self.assertIn("json_schema", instruments.catalog()["review"]["profile"])

    def test_run_resolution_by_name_and_path(self):
        root, frozen = self.prepare(self.box.plan())
        self.assertEqual(runs.resolve(frozen["name"], self.box.project), root)
        self.assertEqual(runs.resolve(str(root), self.box.project), root)
        with self.assertRaisesRegex(ValueError, "no run at"):
            runs.resolve("missing", self.box.project)
        self.assertEqual(runs.latest(self.box.project), root)

    def test_a_run_name_is_found_from_another_project(self):
        """Runs are keyed by where `prepare` ran; a name should not be."""
        elsewhere = self.box.root / "plans"
        elsewhere.mkdir()
        root, frozen = self.prepare(self.box.plan(name="plans/p.toml", kind="room",
                                                  scope="none"),
                                    project_root=elsewhere, range_spec=None, name="shared")
        self.assertNotEqual(root.parent, runs.runs_dir(self.box.project))
        self.assertEqual(runs.resolve("shared", self.box.project), root)
        # The same name in a second project is ambiguous from a third.
        other = self.box.root / "other"
        other.mkdir()
        self.prepare(self.box.plan(name="other/p.toml", kind="room", scope="none"),
                     project_root=other, range_spec=None, name="shared")
        third = self.box.root / "third"
        third.mkdir()
        with self.assertRaisesRegex(ValueError, r"(?s)runs of that name exist for 2 other "
                                    r"projects.*: .*/(plans|other)\n.*: .*/(plans|other)\n.*--project DIR"):
            runs.resolve("shared", third)
        self.assertEqual(runs.resolve("shared", other).parent, runs.runs_dir(other),
                         "the project's own run wins")
        with self.assertRaisesRegex(ValueError, "no other project has a run named nothing"):
            runs.resolve("nothing", third)



class TemplateTests(unittest.TestCase):
    """Every shipped template prepares as written and names each seat's context."""

    def test_templates_prepare_with_the_context_they_promise(self):
        box = Sandbox(self)
        expected = {"panel": {"skeptic": "blind", "maintainer": "blind", "security": "blind"},
                    "room": {"architect": "blind", "skeptic": "blind", "drafter": "project"},
                    "fanout": {"one": "blind", "two": "blind", "three": "blind"}}
        for name, contexts in expected.items():
            with self.subTest(template=name):
                plan_file = box.root / f"{name}.toml"
                plan_file.write_text((PLUGIN / "templates" / f"{name}.toml").read_text())
                _, frozen = plan.prepare(plan_file, project_root=box.project, name=f"t-{name}",
                                         range_spec="HEAD~1..HEAD" if name == "panel" else None)
                self.assertEqual({s["id"]: s["context"] for s in frozen["seats"]}, contexts)


if __name__ == "__main__":
    unittest.main()
