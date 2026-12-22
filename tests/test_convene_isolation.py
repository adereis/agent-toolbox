"""Isolation tiers, platform breadcrumbs and the doctor for the convene plugin."""

import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from convene_support import REPO, STUBS, Sandbox, environment_of

from convene import (doctor, harnesses, isolation, platform, plan, round as round_,
                     workspace)
from convene.harnesses import claude as claude_, codex as codex_
from convene.isolation import bwrap
from convene.storage import read


class TierResolutionTests(unittest.TestCase):
    def setUp(self):
        self.box = Sandbox(self, fake_bwrap=True)
        self.box.tier("enforced", "private-home", "none")

    def test_strongest_prefers_enforced_when_bwrap_exists(self):
        with patch.object(bwrap.sys, "platform", "linux"):
            self.assertEqual(isolation.resolve("strongest"), "enforced")

    def test_darwin_falls_back_to_private_home_and_names_it_when_enforced_is_asked(self):
        with patch.object(bwrap.sys, "platform", "darwin"):
            self.assertEqual(isolation.resolve("strongest"), "private-home")
            with self.assertRaisesRegex(ValueError, "Linux-only.*private-home"):
                isolation.resolve("enforced")

    def test_missing_bwrap_names_the_package_and_the_alternative(self):
        with patch.object(bwrap.sys, "platform", "linux"), \
             patch.object(bwrap.shutil, "which", return_value=None):
            self.assertIn("bubblewrap", isolation.get("enforced").available())
            self.assertEqual(isolation.resolve("strongest"), "private-home")

    def test_unknown_request_is_refused(self):
        with self.assertRaisesRegex(ValueError, "isolation must be one of"):
            isolation.resolve("chroot")


class BwrapArgvTests(unittest.TestCase):
    def setUp(self):
        self.box = Sandbox(self, fake_bwrap=True)

    def wrap(self, harness_name="claude", repo_ro=True, project=None):
        harness = harnesses.get(harness_name)
        work = self.box.root / "work"
        (work / "materials").mkdir(parents=True, exist_ok=True)
        (work / "START.md").write_text("x")
        with patch.object(bwrap.sys, "platform", "linux"):
            return isolation.get("enforced").wrap(
                ["claude", "-p"], harness=harness, seat_home=self.box.root / "seat-home",
                workspace=work, project_root=project or self.box.project, repo_ro=repo_ro)

    def test_a_linked_worktree_from_an_older_run_is_refused_by_name(self):
        tree = self.box.root / "work/repo"
        self.box.git("worktree", "add", "--detach", "-q", str(tree), "HEAD")
        with self.assertRaisesRegex(RuntimeError, "linked git worktree.*`convene prepare` the plan "
                                                  "again"):
            self.wrap()

    def test_judge_letters_are_bound_read_only_and_attested_only_when_staged(self):
        home = str(self.box.home)
        launched = self.wrap()
        self.assertNotIn(f"{home}/workspace/sealed", launched.attestation["read_only_in_workspace"],
                         "a seat with no letters is not attested as having them")
        (self.box.root / "work/sealed/A").mkdir(parents=True)
        launched = self.wrap()
        argv = launched.argv
        self.assertIn(f"{home}/workspace/sealed", launched.attestation["read_only_in_workspace"])
        letters = argv.index(str(self.box.root / "work/sealed"))
        self.assertEqual((argv[letters - 1], argv[letters + 1]),
                         ("--ro-bind", f"{home}/workspace/sealed"))
        self.assertGreater(letters, argv.index(str(self.box.root / "work")),
                           "the letters are bound over the writable workspace, not under it")

    def test_order_blank_then_allow_list_then_workspace_then_chdir(self):
        launched = self.wrap()
        argv = launched.argv
        home = str(self.box.home)
        self.assertEqual(argv[0], "bwrap")
        self.assertIn("--die-with-parent", argv)
        joined = " ".join(argv)
        for flag in ("--unshare-pid", "--unshare-ipc", "--unshare-uts", "--unshare-cgroup-try"):
            self.assertIn(flag, argv)
        self.assertIn("--ro-bind /usr /usr", joined)
        self.assertIn("--ro-bind /etc /etc", joined)
        self.assertNotIn("--bind / /", joined, "the root is an allow-list, never bound whole")
        self.assertIn("--dev /dev", joined)
        self.assertNotIn("--dev-bind", argv, "the host's devices stay out")
        self.assertNotIn("/run/user", joined, "the runtime directory and its bus stay out")
        self.assertNotIn("--sync-fd", argv, "a claude seat proxies no bus")
        self.assertEqual(launched.pass_fds, ())
        self.assertIsNone(launched.attestation["session_bus"])
        self.assertEqual(launched.attestation["namespaces"], ["pid", "ipc", "uts", "cgroup"])
        self.assertIn("/usr", launched.attestation["root_read_only"])
        tmpfs = argv.index("--tmpfs")
        self.assertEqual(argv[tmpfs - 2:tmpfs], ["--size", str(bwrap.TMPFS_BYTES)])
        self.assertEqual(argv[tmpfs + 1], home)
        private = argv.index(str(self.box.root / "seat-home/claude"))
        self.assertEqual(argv[private - 1], "--bind")
        self.assertEqual(argv[private + 1], f"{home}/.claude")
        self.assertGreater(private, tmpfs, "the private home is bound after the home is blanked")
        launcher = argv.index(str(STUBS))
        self.assertGreater(launcher, private)
        self.assertEqual(argv[launcher - 1], "--ro-bind")
        repo = argv.index(str(self.box.project))
        self.assertEqual(argv[repo - 1], "--ro-bind")
        workspace = argv.index(str(self.box.root / "work"))
        self.assertEqual(argv[workspace - 1], "--bind")
        self.assertGreater(workspace, repo, "the writable bind comes after every read-only one")
        self.assertEqual(argv[workspace + 1], f"{home}/workspace")
        materials = argv.index(f"{home}/workspace/materials")
        self.assertGreater(materials, workspace)
        self.assertEqual(argv[materials - 1 - 1], "--ro-bind")
        chdir = argv.index("--chdir")
        self.assertGreater(chdir, materials)
        self.assertEqual(argv[chdir + 1], f"{home}/workspace")
        self.assertEqual(argv[-2:], ["claude", "-p"])
        self.assertEqual(launched.env["CLAUDE_CONFIG_DIR"], f"{home}/.claude")
        self.assertEqual(launched.env["HOME"], home)
        self.assertEqual(launched.env["CLAUDE_CODE_OAUTH_TOKEN"], "sk-ant-oat-fake-access")
        self.assertNotIn("SECRET_FROM_OPERATOR", launched.env)
        self.assertTrue(launched.attestation["enforced"])
        self.assertEqual(launched.attestation["backend_version"], "bubblewrap 0.11.0")
        self.assertEqual(launched.attestation["repository_read_only"], str(self.box.project))
        self.assertTrue((self.box.root / "seat-home/claude/.claude.json").exists())

    def test_codex_credentials_are_bound_read_only_into_the_private_home(self):
        launched = self.wrap("codex")
        argv = launched.argv
        auth = argv.index(str(self.box.home / ".codex/auth.json"))
        self.assertEqual(argv[auth - 1], "--ro-bind")
        self.assertEqual(argv[auth + 1], f"{self.box.home}/.codex/auth.json")
        self.assertEqual(launched.env["CODEX_HOME"], f"{self.box.home}/.codex")
        self.assertFalse((self.box.root / "seat-home/codex/auth.json").exists(), "never copied")

    def test_finish_removes_only_empty_credential_stubs(self):
        harness = harnesses.get("codex")
        private = self.box.root / "seat-home/codex"
        private.mkdir(parents=True)
        (private / "auth.json").write_text("")
        isolation.get("enforced").finish(harness, self.box.root / "seat-home")
        self.assertFalse((private / "auth.json").exists())
        (private / "auth.json").write_text("{}")
        isolation.get("enforced").finish(harness, self.box.root / "seat-home")
        self.assertTrue((private / "auth.json").exists(), "a written file is kept visible")

    def test_project_inside_a_bound_tree_is_blanked_unless_repo_ro(self):
        """A project under `/opt` would stay readable through the `/opt` bind."""
        outside = self.box.root / "elsewhere"
        outside.mkdir()
        launched = self.wrap(repo_ro=False, project=outside)
        self.assertNotIn(str(outside), launched.attestation["blanked"],
                         "outside every bound tree there is nothing to cover")
        self.assertNotIn(str(outside), " ".join(launched.argv))
        with patch.object(bwrap, "OPTIONAL_TREES", (str(outside.parent),)):
            launched = self.wrap(repo_ro=False, project=outside)
            self.assertIn(str(outside), launched.attestation["blanked"])
            self.assertIsNone(launched.attestation["repository_read_only"])
            launched = self.wrap(repo_ro=True, project=outside)
            self.assertNotIn(str(outside), launched.attestation["blanked"])
            self.assertEqual(launched.attestation["repository_read_only"], str(outside))

    def test_system_root_is_an_allow_list_of_host_trees(self):
        fake = self.box.root / "fakeroot"
        for name in ("usr/bin", "etc", "opt", "var/lib", "var/mnt", "home/me", "nas",
                     "run/systemd/resolve", "lib32"):
            (fake / name).mkdir(parents=True)
        (fake / "bin").symlink_to("usr/bin")
        (fake / "run/systemd/resolve/stub-resolv.conf").write_text("nameserver 127.0.0.53\n")
        (fake / "etc/resolv.conf").symlink_to("../run/systemd/resolve/stub-resolv.conf")
        triples = bwrap.system_root(fake)
        bound = [t[1] for t in triples if t[0] == "--ro-bind"]
        self.assertEqual(bound[:2], [str(fake / "usr"), str(fake / "etc")])
        self.assertIn(str(fake / "opt"), bound)
        self.assertIn(str(fake / "var/lib"), bound)
        self.assertIn(str(fake / "lib32"), bound, "a real directory alias is bound")
        self.assertIn(("--symlink", "usr/bin", str(fake / "bin")), triples)
        self.assertIn(str(fake / "run/systemd/resolve/stub-resolv.conf"), bound,
                      "the resolver's real file comes along or nothing resolves")
        for absent in ("home", "nas", "var/mnt", "var", "run"):
            self.assertNotIn(str(fake / absent), bound)
        self.assertTrue(all(t[1] == t[2] for t in triples if t[0] == "--ro-bind"),
                        "every tree is bound at its own path")
        self.assertTrue(bwrap.visible(fake / "opt/src/thing", bwrap.bound_trees(triples)))
        self.assertFalse(bwrap.visible(fake / "home/me/thing", bwrap.bound_trees(triples)))

    def test_system_root_names_a_missing_required_tree(self):
        fake = self.box.root / "bare"
        (fake / "etc").mkdir(parents=True)
        with self.assertRaisesRegex(RuntimeError, "usr is missing"):
            bwrap.system_root(fake)

    def test_resolver_inside_etc_needs_no_extra_bind(self):
        fake = self.box.root / "etcroot"
        (fake / "etc").mkdir(parents=True)
        (fake / "etc/resolv.real").write_text("")
        (fake / "etc/resolv.conf").symlink_to("resolv.real")
        self.assertEqual(bwrap.resolver_paths(fake / "etc/resolv.conf", fake), [])
        (fake / "etc/dangling").symlink_to("../run/gone")
        self.assertEqual(bwrap.resolver_paths(fake / "etc/dangling", fake), [])
        (fake / "home/me").mkdir(parents=True)
        (fake / "home/me/resolv.conf").write_text("")
        (fake / "etc/stray").symlink_to("../home/me/resolv.conf")
        with self.assertRaisesRegex(RuntimeError, "outside /etc and /run"):
            bwrap.resolver_paths(fake / "etc/stray", fake)

    def test_offline_jail_shares_the_seats_root(self):
        argv = bwrap.offline_jail(self.box.home)
        joined = " ".join(argv)
        self.assertIn("--unshare-net", argv)
        self.assertIn("--ro-bind /usr /usr", joined)
        self.assertIn(f"--bind {self.box.home} {self.box.home}", joined)
        self.assertNotIn("--bind / /", joined)

    def test_launcher_paths_follow_intermediate_links(self):
        real = self.box.root / "opt/app-1.0/bin"
        real.mkdir(parents=True)
        (real / "tool").write_text("")
        current = self.box.root / "opt/current"
        current.symlink_to(self.box.root / "opt/app-1.0")
        (self.box.root / "bin").mkdir()
        (self.box.root / "bin/tool").symlink_to(current / "bin/tool")
        found = bwrap.launcher_paths(self.box.root / "bin/tool")
        # Unresolved on purpose: bwrap binds by the spelled path, so binding
        # opt/current/bin keeps the `current` link somewhere to point.
        self.assertEqual(found, [self.box.root / "bin", self.box.root / "opt/current/bin"])


class FullContextTests(unittest.TestCase):
    """`context = "full"`: the operator's harness home, read-only, under the seat's own."""

    def setUp(self):
        self.box = Sandbox(self, fake_bwrap=True)
        self.real = self.box.home / ".claude"
        (self.real / "CLAUDE.md").write_text("operator instructions\n")
        self.shared = self.box.home / "checkout/instructions"
        self.shared.mkdir(parents=True)
        (self.shared / "baseline.md").write_text("shared baseline\n")
        (self.real / "instructions").mkdir()
        (self.real / "instructions/baseline.md").symlink_to(self.shared / "baseline.md")
        (self.real / "skills").mkdir()
        (self.real / "skills/tool").symlink_to(self.shared)
        (self.box.home / ".claude.json").write_text('{"mcpServers": {"docs": {}}}')

    def wrap(self, harness_name="claude", start_in=None):
        harness = harnesses.get(harness_name)
        work = self.box.root / "work"
        (work / "materials").mkdir(parents=True, exist_ok=True)
        with patch.object(bwrap.sys, "platform", "linux"):
            return isolation.get("enforced").wrap(
                [harness_name], harness=harness, seat_home=self.box.root / "seat-home",
                workspace=work, project_root=self.box.project, repo_ro=True,
                start_in=start_in, context="full")

    def test_the_operator_home_is_the_lower_layer_and_the_seat_writes_its_own(self):
        launched = self.wrap()
        argv, home = launched.argv, str(self.box.home)
        at = argv.index("--overlay-src")
        self.assertEqual(argv[at:at + 6], ["--overlay-src", str(self.real), "--overlay",
                                           str(self.box.root / "seat-home/claude"),
                                           str(self.box.root / "seat-home/.overlay-work/claude"),
                                           f"{home}/.claude"])
        self.assertNotIn(f"{home}/.claude", [argv[i + 2] for i, a in enumerate(argv)
                                             if a == "--bind"], "no plain bind beside it")
        mask = argv.index(f"{home}/.claude/.credentials.json")
        self.assertEqual(argv[mask - 2], "--ro-bind")
        self.assertGreater(mask, at, "the mask lies over the overlay")
        self.assertEqual(Path(argv[mask - 1]).read_text(), "{}\n",
                         "the rotating refresh token never reaches the seat")
        self.assertEqual(launched.env["CLAUDE_CODE_OAUTH_TOKEN"], "sk-ant-oat-fake-access")
        copied = self.box.root / "seat-home/claude/.claude.json"
        self.assertEqual(json.loads(copied.read_text()), {"mcpServers": {"docs": {}}})
        overlay = launched.attestation["harness_home_overlay"]
        self.assertEqual(overlay["lower"], str(self.real))
        self.assertEqual(overlay["masked"], [".credentials.json"])

    def test_links_out_of_the_home_are_bound_read_only_at_their_own_path(self):
        launched = self.wrap()
        argv = launched.argv
        at = argv.index(str(self.shared))
        self.assertEqual(argv[at - 1:at + 2], ["--ro-bind", str(self.shared), str(self.shared)])
        self.assertEqual(launched.attestation["harness_home_overlay"]["link_targets"],
                         [str(self.shared)], "a bound directory covers the file inside it")

    def test_the_link_scan_skips_history_and_the_runtime_directory(self):
        (self.real / "projects").mkdir()
        elsewhere = self.box.root / "elsewhere.md"
        elsewhere.write_text("x")
        (self.real / "projects/note.md").symlink_to(elsewhere)
        (self.real / "bus").symlink_to(f"/run/user/{os.getuid()}")
        (self.real / "own.md").symlink_to(self.real / "CLAUDE.md")
        (self.real / "dangling.md").symlink_to(self.box.root / "missing.md")
        self.assertEqual(bwrap.outward_links(self.real), [self.shared])

    def test_a_missing_home_is_refused_by_name(self):
        shutil.rmtree(self.real)
        with self.assertRaisesRegex(RuntimeError, r"\.claude does not exist; run claude once"):
            self.wrap()

    def test_the_private_home_tier_refuses_full_with_the_alternative(self):
        with self.assertRaisesRegex(RuntimeError, "needs the enforced tier.*dnf install bubblewrap"):
            isolation.get("private-home").wrap(
                ["claude"], harness=harnesses.get("claude"), seat_home=self.box.root / "s",
                workspace=self.box.root, project_root=self.box.project, repo_ro=False,
                context="full")


class PlacementTests(unittest.TestCase):
    """Where a seat starts, as the seat sees it, under each tier."""

    def test_the_jail_moves_the_workspace_and_a_clone_inside_it(self):
        tier, home = isolation.get("enforced"), Path.home()
        work = Path("/state/work/s")
        self.assertEqual(tier.place(work), harnesses.Place(str(home / "workspace"),
                                                           str(home / "workspace")))
        self.assertEqual(tier.place(work, work / "repo").cwd, str(home / "workspace/repo"))
        self.assertEqual(tier.place(work, Path("/src/project")),
                         harnesses.Place("/src/project", str(home / "workspace")))
        self.assertTrue(tier.place(work, Path("/src/project")).outside())

    def test_the_other_tiers_see_host_paths(self):
        for name in ("private-home", "none"):
            with self.subTest(tier=name):
                place = isolation.get(name).place(Path("/w"), Path("/src/p"))
                self.assertEqual(place, harnesses.Place("/src/p", "/w"))


@unittest.skipUnless(sys.platform.startswith("linux") and shutil.which("/usr/bin/bwrap"),
                     "needs the real bubblewrap")
class RealFullContextTests(unittest.TestCase):
    """A full-context seat in a real jail reads the operator's home and writes its own."""

    def setUp(self):
        self.box = Sandbox(self)
        self.box.tier("enforced")
        real = self.box.home / ".claude"
        (real / "CLAUDE.md").write_text("operator instructions\n")
        shared = self.box.home / "checkout/baseline.md"
        shared.parent.mkdir()
        shared.write_text("shared baseline\n")
        (real / "linked.md").symlink_to(shared)
        os.environ["CONVENE_STUB_FULL"] = "1"
        self.addCleanup(os.environ.pop, "CONVENE_STUB_FULL", None)

    def test_reads_through_the_overlay_and_never_writes_the_operators_home(self):
        root, _ = plan.prepare(self.box.plan(
            seats=[{"id": "s", "persona": "quinn-t-shun",
                    "scope": "repo", "env": ["CONVENE_STUB_FULL"]}],
            context="full", brief={"text": "[[stub:canary]] Review."}),
            project_root=self.box.project, range_spec="HEAD~1..HEAD")
        played, why = round_.run(root)
        got = read(root / "records/s/r001/receipt.json")
        self.assertEqual(got["status"], "answered", (played, got.get("error"),
                         (root / "records/s/r001/stderr.log").read_text()))
        answer = (root / "records/s/r001/answer.md").read_text()
        self.assertIn("FULLCONF=operator_instructions", answer)
        self.assertIn("LINKED=shared_baseline", answer, "the outward link resolves inside")
        self.assertIn("CREDS={}", answer, "the credentials file is masked")
        self.assertIn("WROTE=ok", answer)
        self.assertIn(f"CWD={self.box.project}", answer, "a full seat starts in the repository")
        self.assertFalse((self.box.home / ".claude/seat-wrote.txt").exists(),
                         "the operator's home is the read-only lower layer")
        private = environment_of(root) / "homes/s/claude"
        self.assertTrue((private / "seat-wrote.txt").exists(), "writes land in the seat's home")
        self.assertTrue(list((private / "projects").rglob("*.jsonl")),
                        "the session landed in the seat's own home")
        self.assertFalse((self.box.home / ".claude/projects").exists())
        self.assertEqual(got["context"], "full")


@unittest.skipUnless(sys.platform.startswith("linux") and shutil.which("/usr/bin/bwrap"),
                     "needs the real bubblewrap")
class RealJailTests(unittest.TestCase):
    """The stub claude inside a real jail: what it can and cannot reach."""

    def setUp(self):
        self.box = Sandbox(self)
        self.box.tier("enforced")

    def test_project_is_readable_only_when_repo_ro(self):
        for workspace, expect in (("repo", "READ=ok"), ("none", "READ=fail")):
            with self.subTest(workspace=workspace):
                # The path travels in the environment: a brief naming it
                # would be refused for the seat that cannot see it.
                os.environ["CONVENE_STUB_PROBE"] = str(self.box.project)
                self.addCleanup(os.environ.pop, "CONVENE_STUB_PROBE", None)
                root, _ = plan.prepare(self.box.plan(seats=[{"id": "s", "persona": "quinn-t-shun",
                                                            "scope": workspace,
                                                            "env": ["CONVENE_STUB_PROBE"]}],
                                                     brief={"text": "[[stub:canary]] Review."}),
                                       project_root=self.box.project, range_spec="HEAD~1..HEAD")
                played, why = round_.run(root)
                got = read(root / "records/s/r001/receipt.json")
                self.assertEqual(got["status"], "answered", (played, got.get("error"),
                                 (root / "records/s/r001/stderr.log").read_text()))
                answer = (root / "records/s/r001/answer.md").read_text()
                self.assertIn(expect, answer)
                self.assertIn(f"CWD={self.box.home}/workspace", answer)
                self.assertIn("SECRET=no", answer)
                self.assertIn("RUNTIME=no", answer, "no /run/user, so no session bus to escape by")
                entries = set(re.search(r"ROOT=(\S+)", answer).group(1).split(","))
                self.assertLessEqual(entries, {"bin", "dev", "etc", "home", "lib", "lib32",
                                               "lib64", "libx32", "nix", "opt", "proc", "run",
                                               "sbin", "snap", "sys", "tmp", "usr", "var"},
                                     entries)
                pids = int(re.search(r"PIDS=(\d+)", answer).group(1))
                self.assertLess(pids, 16, "a private pid namespace shows the seat only")
                self.assertTrue(got["isolation"]["enforced"])
                self.assertEqual(got["isolation"]["tier"], "enforced")
                self.assertIn("/usr", got["isolation"]["root_read_only"])
                self.assertIsNone(got["isolation"]["session_bus"])
                self.assertTrue(list((environment_of(root) / "homes/s/claude/projects").rglob("*.jsonl")),
                                "the seat's session landed in its private home")

    def test_a_codex_seat_is_inventoried_inside_its_own_jail(self):
        """The app server must see the seat's home and login, so it runs in the jail."""
        root, _ = plan.prepare(self.box.plan(kind="room", scope="none", seats=[
            {"id": "x", "persona": "sec-urity", "harness": "codex", "model": "gpt-5.5",
             "effort": "low"}]), project_root=self.box.project)
        played, why = round_.run(root)
        got = read(root / "records/x/r001/receipt.json")
        self.assertEqual(got["status"], "answered", (played, got.get("error")))
        self.assertEqual(got["mcp_servers"], {})
        (asked,) = [json.loads(line) for line in
                    (environment_of(root) / "homes/x/codex/stub-app-server.jsonl").read_text().splitlines()]
        self.assertEqual(asked["cwd"], f"{self.box.home}/workspace")


@unittest.skipUnless(sys.platform.startswith("linux") and shutil.which("/usr/bin/bwrap"),
                     "needs the real bubblewrap")
class RealJailJudgeTests(unittest.TestCase):
    def setUp(self):
        self.box = Sandbox(self)
        self.box.tier("enforced")

    def test_judge_reads_the_letters_and_cannot_reach_the_run(self):
        root, _ = plan.prepare(self.box.plan(
            kind="fanout", judgment={"by": "judge"},
            seats=[{"id": "one", "persona": "connie-tinuity"},
                   {"id": "two", "persona": "archie-tecture"},
                   {"id": "judge", "persona": "quinn-t-shun"}],
            brief={"text": f"[[stub:canary]] [[probe:{self.box.state}]] Implement it."}),
            project_root=self.box.project)
        played, why = round_.run(root)
        got = read(root / "records/judge/r002/receipt.json")
        self.assertEqual(got["status"], "answered", (played, got.get("error"),
                         (root / "records/judge/r002/stderr.log").read_text()))
        answer = (root / "records/judge/r002/answer.md").read_text()
        self.assertIn("SEALED=A,B", answer, answer)
        self.assertIn("PROBE=absent", answer, "the run directory, key included, is out of reach")
        self.assertIn(f"{self.box.home}/workspace/sealed", got["isolation"]["read_only_in_workspace"])
        self.assertFalse([f for f in got["warnings"] if f.startswith("judging is advisory")])
        self.assertEqual((root / "sealed/r001/judgment.md").read_text().strip(), answer.strip())
        round_.prune(root)


@unittest.skipUnless(sys.platform.startswith("linux") and shutil.which("/usr/bin/bwrap"),
                     "needs the real bubblewrap")
class RealJailWorktreeTests(unittest.TestCase):
    def setUp(self):
        self.box = Sandbox(self)
        self.box.tier("enforced")

    def test_worktree_seat_can_use_git_inside_the_jail(self):
        root, _ = plan.prepare(self.box.plan(kind="room", scope="none", seats=[
            {"id": "d", "persona": "connie-tinuity", "tools": "write",
             "scope": "clone"}],
            brief={"text": "[[stub:canary]] Build."}), project_root=self.box.project)
        played, why = round_.run(root)
        got = read(root / "records/d/r001/receipt.json")
        self.assertEqual(got["status"], "answered", (played, got.get("error"),
                         (root / "records/d/r001/stderr.log").read_text()))
        answer = (root / "records/d/r001/answer.md").read_text()
        self.assertIn("GIT=ok", answer, answer)
        self.assertIn("READ=fail", answer, "the operator's checkout stays out of reach")
        patch = (root / "board/made/d/r001/changes.patch").read_text()
        self.assertIn("STUB-NOTE.md", patch)
        self.assertNotIn(str(self.box.project), " ".join(got["isolation"]["read_only_binds"]),
                         "nothing of the operator's repository is bound for a clone")
        round_.prune(root)
        self.assertFalse((environment_of(root) / "work/d/repo").exists())

    def test_seats_commit_in_the_jail_and_never_see_each_others_commits(self):
        """Linked worktrees shared the operator's .git: under the jail its
        read-only object store refused every commit, and on private-home a
        seat's `git log --all` listed the others' commits."""
        root, _ = plan.prepare(self.box.plan(
            kind="fanout", per_harness=1,
            seats=[{"id": "one", "persona": "connie-tinuity"},
                   {"id": "two", "persona": "archie-tecture"}],
            brief={"text": "[[stub:commit-repo]] [[report:git-all]] Implement it."}),
            project_root=self.box.project)
        round_.run(root)
        for seat in ("one", "two"):
            with self.subTest(seat=seat):
                got = read(root / "records" / seat / "r001/receipt.json")
                self.assertEqual(got["status"], "answered", got.get("error"))
                answer = (root / "records" / seat / "r001/answer.md").read_text()
                # Its own commit landed, and the other seat's, made first or
                # second, is nowhere its repository can reach.
                self.assertIn("SEAT_COMMITS=1", answer, answer)
                patch = (root / "board/made" / seat / "r001/changes.patch").read_text()
                self.assertIn("COMMITTED.md", patch)
        self.assertNotIn("seat commit", self.box.git("log", "--all", "--format=%s"))
        self.assertEqual(len(self.box.git("worktree", "list").splitlines()), 1)
        round_.prune(root)


@unittest.skipUnless(sys.platform.startswith("linux") and shutil.which("/usr/bin/bwrap"),
                     "needs the real bubblewrap")
class RealJailRepositoryTests(unittest.TestCase):
    """A shell in the jail of a seat with scope = "repo", with no model in it."""

    def setUp(self):
        self.box = Sandbox(self)
        self.tree = self.box.root / "linked"
        self.box.git("worktree", "add", "-q", "-b", "side", str(self.tree))

    def shell(self, script, project, tier="enforced", **options):
        work = self.box.root / f"work-{tier}"
        work.mkdir(exist_ok=True)
        launched = isolation.get(tier).wrap(
            ["bash", "-c", script], harness=harnesses.get("claude"),
            seat_home=self.box.root / f"seat-{tier}", workspace=work, project_root=project,
            repo_ro=True, start_in=project, **options)
        done = subprocess.run(launched.argv, env=launched.env, cwd=launched.cwd,
                              capture_output=True, text=True, timeout=60)
        return done, launched.attestation

    def test_a_linked_worktree_has_its_history(self):
        """Its .git is a file naming a directory of the main checkout, which
        the jail did not bind, so every git command failed."""
        (self.tree / "app.py").write_text("uncommitted\n")
        for tier in ("enforced", "private-home"):
            with self.subTest(tier=tier):
                done, got = self.shell(
                    "set -e; git log --format=%s; git show --stat HEAD; git diff; "
                    "git status --short; git branch --show-current", self.tree, tier)
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertIn("Initial commit", done.stdout)
                self.assertIn("docs.md |", done.stdout)
                self.assertIn("+uncommitted", done.stdout)
                self.assertTrue(done.stdout.endswith("side\n"), done.stdout)
        done, got = self.shell("true", self.tree)
        self.assertEqual(got["repository_git_dirs"], [str(self.box.project / ".git")])

    def test_the_main_checkout_stays_out_of_reach_and_its_git_read_only(self):
        done, _ = self.shell(f"ls -A {self.box.project}; git tag seat-was-here", self.tree)
        self.assertEqual(done.stdout.split(), [".git"], "none of the main checkout's files")
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("Read-only file system", done.stderr)
        self.assertEqual(self.box.git("tag"), "")

    def test_uncommitted_state_of_other_checkouts_is_empty(self):
        """The shared git directory also holds each checkout's own index."""
        main, other = self.box.project, self.box.root / "other"
        self.box.git("worktree", "add", "-q", "-b", "third", str(other))
        for tree in (main, other, self.tree):
            (tree / "secret.txt").write_text(f"staged in {tree.name}\n")
            subprocess.run(["git", "-C", str(tree), "add", "secret.txt"], check=True)
        (main / ".git/MERGE_MSG").write_text("half a merge\n")
        common = main / ".git"
        look = "; ".join(f"GIT_INDEX_FILE={index} git show :secret.txt" for index in (
            common / "index", common / "worktrees/other/index"))
        done, got = self.shell(
            f"{look}; cat {common}/MERGE_MSG; ls {common}/worktrees; git show :secret.txt; "
            "git status --short; set -e; git fsck; git log --all --format=%s; git stash list; "
            "git branch -a; git for-each-ref; git blame app.py; git worktree list; "
            "git reflog; git show --stat HEAD; git grep -c . HEAD", self.tree)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertNotIn("staged in project", done.stdout)
        self.assertNotIn("staged in other", done.stdout)
        self.assertNotIn("half a merge", done.stdout)
        self.assertTrue(done.stdout.startswith("linked\nstaged in linked\nA  secret.txt\n"),
                        done.stdout)
        listed = got["repository_other_checkouts"]
        self.assertIn(str(common / "index"), listed["hidden"])
        self.assertIn("stash", listed["still_shared"])
        # From the main checkout, the worktrees are the others.
        done, got = self.shell(f"ls {common}/worktrees; git show :secret.txt; git status --short",
                               main)
        self.assertEqual(done.stdout, "staged in project\nA  secret.txt\n")
        self.assertEqual(got["repository_other_checkouts"]["hidden"], [str(common / "worktrees")])

    def scratch(self):
        """A repository with earlier verdicts in it, ignored and committed."""
        project = self.box.project
        (project / ".gitignore").write_text("scratch/\n*.log\n")
        (project / "verdicts").mkdir()
        (project / "verdicts/r1.md").write_text("earlier verdict\n")
        self.box.git("add", ".")
        self.box.git("commit", "-q", "-m", "Record a verdict")
        (project / "scratch/deep").mkdir(parents=True)
        (project / "scratch/deep/notes.md").write_text("scratch verdict\n")
        (project / "run.log").write_text("logged verdict\n")
        (project / "draft.md").write_text("untracked, not ignored\n")
        return project

    def view(self, project, **seat):
        """Everything a shell can read of the project as this seat sees it."""
        seat = {"id": "s", "scope": "repo", "isolation": "enforced", "hide": [],
                "ignored": True, **seat}
        found = workspace.withheld(seat, project)
        return self.shell("grep -rh verdict . --exclude-dir=.git; cat draft.md; "
                          "touch scratch/x verdicts/x; git log -p --format=%s -1 -- verdicts",
                          project, hide=found["named"] + found["ignored"])

    def test_ignored_files_are_empty_to_a_seat_that_does_not_see_them(self):
        project = self.scratch()
        done, _ = self.view(project)
        self.assertIn("scratch verdict", done.stdout, "the leak this closes")
        self.assertIn("logged verdict", done.stdout)
        done, got = self.view(project, ignored=False)
        self.assertNotIn("scratch verdict", done.stdout)
        self.assertNotIn("logged verdict", done.stdout)
        self.assertIn("earlier verdict", done.stdout, "a tracked file stays")
        self.assertIn("untracked, not ignored", done.stdout)
        self.assertEqual(done.stderr.count("Read-only file system"), 2, done.stderr)
        self.assertEqual(got["repository_hidden"],
                         [str(project / "run.log"), str(project / "scratch")])

    def test_a_nested_repository_answers_for_its_own_ignored_files(self):
        """git lists none of a submodule's ignored files from outside it."""
        project, part = self.box.project, self.box.root / "part"
        part.mkdir()
        (part / ".gitignore").write_text("scratch/\n")
        (part / "kept.md").write_text("tracked in the part\n")
        for step in (["init", "-q"], ["add", "."],
                     ["-c", "user.name=T", "-c", "user.email=t@example.com", "commit", "-qm", "Part"]):
            subprocess.run(["git", "-C", str(part), *step], check=True, capture_output=True)
        self.box.git("-c", "protocol.file.allow=always", "submodule", "--quiet", "add", str(part), "sub")
        self.box.git("commit", "-q", "-m", "Add the part")
        shutil.copytree(part, project / "deep/plain")
        for nested in ("sub", "deep/plain"):
            (project / nested / "scratch").mkdir()
            (project / nested / "scratch/r1.md").write_text(f"verdict in {nested}\n")
        done, got = self.view(project)
        self.assertEqual(done.stdout.count("verdict in"), 2, "the leak this closes")
        done, got = self.view(project, ignored=False)
        self.assertNotIn("verdict in", done.stdout)
        self.assertEqual(sorted(got["repository_hidden"]),
                         [str(project / "deep/plain/scratch"), str(project / "sub/scratch")])
        self.assertTrue(workspace.tracked(project, project / "sub/kept.md"),
                        "a submodule's file is in its history, so hiding it warns")
        # An uninitialized submodule is an empty folder and holds nothing.
        self.box.git("submodule", "--quiet", "deinit", "-f", "sub")
        self.assertEqual(workspace.ignored(project), [project / "deep/plain/scratch"])

    def test_a_named_path_is_hidden_and_git_with_it_on_request(self):
        project = self.scratch()
        done, _ = self.view(project, hide=["verdicts"], ignored=False)
        self.assertEqual(done.stdout.count("earlier verdict"), 1, "git history still holds it")
        done, _ = self.view(project, hide=["verdicts", ".git"], ignored=False)
        self.assertNotIn("earlier verdict", done.stdout)
        self.box.git("worktree", "add", "-q", "--detach", str(self.box.root / "other"))
        done, got = self.view(self.box.root / "other", hide=["verdicts", ".git"])
        self.assertNotIn("earlier verdict", done.stdout, "a linked worktree's history goes too")
        self.assertEqual(got["repository_git_dirs"], [])

    def test_a_blind_seat_loses_ignored_files_and_its_receipt_says_so(self):
        project = self.scratch()
        self.box.tier("enforced")
        for context, options, hidden in (
                ("blind", {}, {"paths": [], "ignored": 2}), ("project", {}, None),
                ("blind", {"ignored": True}, None),
                ("project", {"ignored": False, "hide": ["verdicts", "scratch"]},
                 {"paths": ["scratch", "verdicts"], "ignored": 1})):
            with self.subTest(context=context, **options):
                root, frozen = plan.prepare(self.box.plan(context=context, **options),
                                            project_root=project, range_spec="HEAD~1..HEAD")
                round_.run(root)
                got = read(root / "records/skeptic/r001/receipt.json")
                self.assertEqual(got["status"], "answered", got.get("error"))
                self.assertEqual(got["access"].get("hidden"), hidden)
                start = (environment_of(root) / "work/skeptic/START.md").read_text()
                self.assertEqual("withheld from you" in start, hidden is not None)
                self.assertEqual([w for w in got["warnings"] if w.startswith("hidden but")],
                                 ["hidden but committed: verdicts; the files were empty to the "
                                  "seat, and git history still held them (hide .git as well to "
                                  "withhold it)"] if options.get("hide") else [])
        self.assertIn("gave: the repository without scratch, verdicts, 1 git-ignored path",
                      round_.render_status(round_.status(root)))

    def test_a_file_name_that_is_not_utf8_is_hidden_and_recorded(self):
        project = self.scratch()
        name = os.fsdecode(b"caf\xe9.log")
        (project / name).write_text("verdict\n")
        self.box.tier("enforced")
        root, _ = plan.prepare(self.box.plan(), project_root=project, range_spec="HEAD~1..HEAD")
        round_.run(root)
        got = read(root / "records/skeptic/r001/receipt.json")
        self.assertEqual(got["status"], "answered", got.get("error"))
        self.assertIn(str(project / name), got["isolation"]["repository_hidden"])

    def test_more_hidden_files_than_a_jail_can_mask_are_refused_at_prepare(self):
        self.box.tier("enforced")
        with patch.object(bwrap, "MASK_ARGUMENTS", 3):
            with self.assertRaisesRegex(RuntimeError, "2 paths .* --ignored"):
                plan.prepare(self.box.plan(), project_root=self.scratch(),
                             range_spec="HEAD~1..HEAD")

    def test_an_ordinary_checkout_needs_no_extra_bind(self):
        done, got = self.shell("git log --format=%s", self.box.project)
        self.assertIn("Initial commit", done.stdout, done.stderr)
        self.assertEqual(got["repository_git_dirs"], [])


# Captured before any Sandbox replaces them: the one test that dials the
# operator's real bus needs the real address back.
HOST_BUS = {k: os.environ[k] for k in ("XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS")
            if k in os.environ}


def host_bus_answers(name):
    """Whether the operator's session bus has `name` and dbus-send can reach it."""
    if not (shutil.which("dbus-send") and os.environ.get("DBUS_SESSION_BUS_ADDRESS")):
        return False
    done = subprocess.run(["dbus-send", "--session", "--print-reply", f"--dest={name}",
                           "/", "org.freedesktop.DBus.Peer.Ping"], capture_output=True, timeout=30)
    return done.returncode == 0


@unittest.skipUnless(sys.platform.startswith("linux") and shutil.which("/usr/bin/bwrap")
                     and shutil.which("xdg-dbus-proxy") and host_bus_answers("org.freedesktop.secrets"),
                     "needs the real bubblewrap, xdg-dbus-proxy and a session bus with a keyring")
class RealBusProxyTests(unittest.TestCase):
    """The proxied bus lets exactly the granted name through."""

    def test_secrets_reachable_and_systemd_refused_inside_the_jail(self):
        box = Sandbox(self)
        (box.home / ".gemini").mkdir()
        (box.home / ".gemini/oauth_creds.json").write_text("{}")
        # The host bus, not the sandbox's dead address: this test dials it.
        with patch.dict(os.environ, HOST_BUS):
            work = box.root / "work"
            work.mkdir()
            harness = harnesses.get("agy")
            tier = isolation.get("enforced")
            ping = ("dbus-send --session --print-reply --dest={} / org.freedesktop.DBus.Peer.Ping "
                    ">/dev/null 2>&1; echo {}=$?")
            script = "; ".join([ping.format("org.freedesktop.secrets", "SECRETS"),
                                ping.format("org.freedesktop.systemd1", "SYSTEMD"),
                                "ls /run/user/*/ | tr '\\n' ' '"])
            launched = tier.wrap(["/bin/sh", "-c", script], harness=harness,
                                 seat_home=box.root / "seat", workspace=work,
                                 project_root=box.project, repo_ro=False)
            try:
                proc = subprocess.Popen(launched.argv, env=launched.env, cwd=launched.cwd,
                                        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                        pass_fds=launched.pass_fds, start_new_session=True)
            finally:
                launched.release()
            out, err = proc.communicate(timeout=60)
            tier.finish(harness, box.root / "seat")
        text = out.decode()
        self.assertIn("SECRETS=0", text, (text, err.decode()))
        self.assertIn("SYSTEMD=1", text, "the filter refuses every name but the granted one")
        self.assertEqual(text.strip().splitlines()[-1].strip(), "bus",
                         "the runtime directory holds the proxied socket and nothing else")
        self.assertEqual(launched.attestation["session_bus"]["names"], ["org.freedesktop.secrets"])
        self.assertIsNone(tier._buses.get(str(box.root / "seat")), "finish reaped the proxy")


class BusSweepTests(unittest.TestCase):
    """A SIGKILLed run leaves its bus directory behind; the next one clears it."""

    def test_only_directories_whose_proxy_is_gone_are_swept(self):
        box = Sandbox(self)
        base = box.root / "runtime" / "agent-toolbox"

        def directory(name, owner=None, age=0):
            path = base / f"bus.{name}"
            path.mkdir(parents=True)
            (path / "bus").write_text("")
            if owner is not None:
                (path / bwrap.BUS_OWNER).write_text(json.dumps(owner))
            stamp = time.time() - age
            os.utime(path, (stamp, stamp))
            return path

        gone = subprocess.Popen(["sleep", "30"])
        identity = platform.process_identity(gone.pid)
        gone.kill()
        gone.wait()
        dead = directory("dead", {"pid": gone.pid, "identity": identity})
        live = directory("live", {"pid": os.getpid(),
                                  "identity": platform.process_identity(os.getpid())})
        orphan = directory("orphan", age=bwrap.BUS_SWEEP_GRACE + 1)
        fresh = directory("fresh")
        removed = bwrap.sweep_buses(base)
        self.assertEqual(sorted(removed), sorted([dead, orphan]))
        self.assertTrue(live.exists(), "a live proxy's directory stays")
        self.assertTrue(fresh.exists(), "one still being set up stays")

    def test_a_new_bus_directory_sweeps_first_and_records_its_proxy(self):
        box = Sandbox(self, fake_bwrap=True)
        (box.home / ".gemini").mkdir(exist_ok=True)
        (box.home / ".gemini/oauth_creds.json").write_text("{}")
        base = Path(os.environ["XDG_RUNTIME_DIR"]) / "agent-toolbox"
        base.mkdir(parents=True, exist_ok=True)
        stale = base / "bus.stale"
        stale.mkdir()
        old = time.time() - bwrap.BUS_SWEEP_GRACE - 1
        os.utime(stale, (old, old))
        work = box.root / "work"
        (work / "materials").mkdir(parents=True)
        (work / "START.md").write_text("x")
        tier, harness = isolation.get("enforced"), harnesses.get("agy")
        with patch.object(bwrap.sys, "platform", "linux"):
            tier.wrap(["agy"], harness=harness, seat_home=box.root / "seat", workspace=work,
                      project_root=box.project, repo_ro=True)
        try:
            self.assertFalse(stale.exists())
            bus = tier._buses[str(box.root / "seat")]
            owner = json.loads((bus["dir"] / bwrap.BUS_OWNER).read_text())
            self.assertEqual(owner["pid"], bus["process"].pid)
            self.assertEqual(owner["identity"], platform.process_identity(bus["process"].pid))
        finally:
            tier.finish(harness, box.root / "seat")


class JailInvariantTests(unittest.TestCase):
    """One test per invariant AGENTS.md lists for the jail, by label.

    The list is the contract a reviewer reads and quirework's copy of the
    jail follows; these keep it true here.
    """

    LABELS = ("J1", "J2", "J3", "J4", "J5", "J6", "J7")

    def setUp(self):
        self.box = Sandbox(self, fake_bwrap=True)

    def wrap(self, harness_name="claude"):
        harness = harnesses.get(harness_name)
        if harness_name == "agy":
            (self.box.home / ".gemini").mkdir(exist_ok=True)
            (self.box.home / ".gemini/oauth_creds.json").write_text("{}")
        work = self.box.root / f"work-{harness_name}"
        (work / "materials").mkdir(parents=True, exist_ok=True)
        (work / "START.md").write_text("x")
        tier = isolation.get("enforced")
        with patch.object(bwrap.sys, "platform", "linux"):
            launched = tier.wrap([harness_name], harness=harness,
                                 seat_home=self.box.root / f"seat-{harness_name}",
                                 workspace=work, project_root=self.box.project, repo_ro=True)
        return tier, harness, launched

    def test_every_listed_invariant_has_a_test(self):
        listed = re.findall(r"\*\*(J\d+) ", (REPO / "AGENTS.md").read_text())
        self.assertEqual(tuple(listed), self.LABELS)
        for label in self.LABELS:
            self.assertTrue(hasattr(self, f"test_{label.lower()}"), label)

    def test_j1(self):
        _, _, launched = self.wrap()
        joined = " ".join(launched.argv)
        self.assertNotIn("--bind / /", joined)
        self.assertIn("--ro-bind /usr /usr", joined)
        self.assertIn("--ro-bind /etc /etc", joined)
        self.assertNotIn("/proc/self/mounts", Path(bwrap.__file__).read_text())

    def test_j2(self):
        _, harness, launched = self.wrap()
        argv = launched.argv
        home = str(self.box.home)
        blank = argv.index(home)
        self.assertEqual(argv[blank - 3: blank], ["--size", str(bwrap.TMPFS_BYTES), "--tmpfs"])
        for target in ("/tmp", "/var/tmp"):
            at = argv.index(target)
            self.assertEqual(argv[at - 3: at],
                             ["--size", str(bwrap.TMPFS_BYTES), "--tmpfs"], target)
        private = argv.index(str(self.box.root / "seat-claude/claude"))
        workspace = argv.index(launched.attestation["writable"][0])
        self.assertLess(blank, private)
        self.assertLess(private, workspace)
        binds = [i for i, a in enumerate(argv) if a == "--bind"]
        self.assertEqual(argv[binds[-1] + 2], launched.attestation["writable"][0],
                         "the writable workspace is the last bind")
        # Under full context the operator's home is the overlay's read-only
        # lower layer, with its rotating credential masked.
        (self.box.home / ".claude/x").symlink_to(self.box.project)
        with patch.object(bwrap.sys, "platform", "linux"):
            full = isolation.get("enforced").wrap(
                ["claude"], harness=harness, seat_home=self.box.root / "seat-full",
                workspace=self.box.root / "work-claude", project_root=self.box.project,
                repo_ro=False, context="full")
        argv = full.argv
        at = argv.index("--overlay-src")
        self.assertEqual(argv[at + 1], str(self.box.home / ".claude"))
        self.assertEqual(argv[at + 3], str(self.box.root / "seat-full/claude"), "the upper")
        self.assertLess(argv.index(home), at)
        mask = argv.index(f"{home}/.claude/.credentials.json")
        self.assertEqual(argv[mask - 2], "--ro-bind")
        link = argv.index(str(self.box.project))
        self.assertEqual(argv[link - 1:link + 2], ["--ro-bind", str(self.box.project),
                                                  str(self.box.project)])
        binds = [i for i, a in enumerate(argv) if a == "--bind"]
        self.assertEqual(argv[binds[-1] + 2], full.attestation["writable"][0])

    def test_j3(self):
        _, _, launched = self.wrap()
        self.assertNotIn("/run/user", " ".join(launched.argv))
        tier, harness, launched = self.wrap("agy")
        try:
            argv = launched.argv
            runtime = f"/run/user/{os.getuid()}"
            socket = argv[argv.index(f"{runtime}/bus") - 1]
            self.assertFalse(socket.startswith("/run/user/"), "the host bus is never bound")
            self.assertIn("--sync-fd", argv)
            proxy = tier._buses[str(self.box.root / "seat-agy")]["process"].args
            self.assertIn("--filter", proxy)
            self.assertIn("--talk=org.freedesktop.secrets", proxy)
        finally:
            tier.finish(harness, self.box.root / "seat-agy")

    def test_j4(self):
        _, _, launched = self.wrap()
        argv = launched.argv
        for flag in ("--unshare-pid", "--unshare-ipc", "--unshare-uts",
                     "--unshare-cgroup-try", "--die-with-parent"):
            self.assertIn(flag, argv)
        self.assertIn("--dev", argv)
        self.assertNotIn("--dev-bind", argv)

    def test_j5(self):
        _, _, launched = self.wrap()
        got = launched.attestation
        self.assertIn("/usr", got["root_read_only"])
        self.assertEqual(got["namespaces"], ["pid", "ipc", "uts", "cgroup"])
        self.assertIsNone(got["session_bus"])
        # Through a real launch, so the receipt is checked where it is made.
        (self.box.home / ".gemini").mkdir(exist_ok=True)
        (self.box.home / ".gemini/oauth_creds.json").write_text("{}")
        self.box.tier("enforced")
        with patch.object(bwrap.sys, "platform", "linux"):
            root, _ = plan.prepare(self.box.plan(seats=[
                {"id": "g", "persona": "quinn-t-shun", "harness": "agy",
                 "model": "gemini-4-hydrogen", "effort": "low", "tools": "write"}]), project_root=self.box.project,
                range_spec="HEAD~1..HEAD")
            round_.run_round(root, 1)
        got = read(root / "records/g/r001/receipt.json")
        self.assertEqual(got["isolation"]["session_bus"]["names"],
                         ["org.freedesktop.secrets"])
        self.assertEqual(got["access"]["session_bus"], ["org.freedesktop.secrets"],
                         "the proxied bus is recorded as a fact of the launch")
        self.assertFalse([w for w in got["warnings"] if "session bus" in w])

    def test_j6(self):
        bare = self.box.root / "bare"
        (bare / "etc").mkdir(parents=True)
        with self.assertRaisesRegex(RuntimeError, "usr is missing"):
            bwrap.system_root(bare)
        real = shutil.which

        def which(name, *args, **kwargs):
            return None if name == bwrap.BUS_PROXY else real(name, *args, **kwargs)

        with patch.object(bwrap.sys, "platform", "linux"), \
             patch.object(bwrap.shutil, "which", side_effect=which):
            with self.assertRaisesRegex(ValueError, "xdg-dbus-proxy"):
                isolation.resolve("enforced", harnesses.get("agy"))

    def test_j7(self):
        _, _, launched = self.wrap()
        self.assertEqual(launched.attestation["repository_git_dirs"], [])
        main = self.box.project
        self.box.git("worktree", "add", "-q", "--detach", str(self.box.root / "linked"))
        self.box.project = self.box.root / "linked"
        _, _, launched = self.wrap()
        joined = " ".join(launched.argv)
        self.assertIn(f"--ro-bind {self.box.project} {self.box.project} "
                      f"--ro-bind {main}/.git {main}/.git", joined)
        self.assertNotIn(f"--ro-bind {main} ", joined)
        # Hidden paths are masked after the repository is bound and before
        # the workspace, which stays the last writable bind.
        hidden = self.box.project / "app.py"
        with patch.object(bwrap.sys, "platform", "linux"):
            argv = isolation.get("enforced").wrap(
                ["claude"], harness=harnesses.get("claude"), workspace=self.box.root / "work-claude",
                seat_home=self.box.root / "seat-claude", project_root=self.box.project,
                repo_ro=True, hide=[hidden]).argv
        self.assertLess(argv.index(str(self.box.project)), argv.index(str(hidden)))
        self.assertLess(argv.index(str(hidden)), argv.index(str(self.box.root / "work-claude")))


class PlatformTests(unittest.TestCase):
    def test_darwin_process_identity_uses_ps(self):
        done = subprocess.CompletedProcess([], 0, stdout="Mon Sep 21 10:00:00 2026\n", stderr="")
        with patch.object(platform.sys, "platform", "darwin"), \
             patch.object(platform.subprocess, "run", return_value=done) as run:
            self.assertEqual(platform.process_identity(4242), "Mon Sep 21 10:00:00 2026")
            self.assertEqual(run.call_args[0][0], ["ps", "-o", "lstart=", "-p", "4242"])
        gone = subprocess.CompletedProcess([], 1, stdout="", stderr="")
        with patch.object(platform.sys, "platform", "darwin"), \
             patch.object(platform.subprocess, "run", return_value=gone):
            self.assertIsNone(platform.process_identity(4242))

    def test_other_platforms_fail_loudly(self):
        with patch.object(platform.sys, "platform", "win32"), \
             self.assertRaisesRegex(RuntimeError, "Linux and macOS"):
            platform.process_identity(1)

    def test_state_home_follows_xdg(self):
        env = {"HOME": "/h", "XDG_STATE_HOME": "/s"}
        self.assertEqual(platform.state_home(env), Path("/s/agent-toolbox/convene"))
        self.assertEqual(platform.state_home({"HOME": "/h"}), Path("/h/.local/state/agent-toolbox/convene"))

    def test_macos_keychain_hint_when_credentials_file_is_absent(self):
        box = Sandbox(self, claude_credentials=False)
        with patch.object(claude_.sys, "platform", "darwin"), \
             self.assertRaisesRegex(RuntimeError, "security find-generic-password"):
            harnesses.get("claude").credential_env(box.home / ".claude")
        import os
        os.environ["CLAUDE_CODE_OAUTH_TOKEN"] = "from-operator"
        self.assertEqual(harnesses.get("claude").credential_env(box.home / ".claude"),
                         {"CLAUDE_CODE_OAUTH_TOKEN": "from-operator"})


class LiveDoctorTests(unittest.TestCase):
    """`convene doctor --live`: one turn jailed, one unjailed, side by side."""

    def test_both_turns_answer_and_each_names_its_tier_and_context(self):
        box = Sandbox(self)
        data = doctor.live("claude", box.project)
        self.assertEqual([(t["label"], t["tier"], t["context"], t["status"]) for t in data["turns"]],
                         [("jailed", "private-home", "blind", "answered"),
                          ("unjailed", "none", "full", "answered")])
        text, bad = doctor.render_live(data)
        self.assertFalse(bad)
        self.assertIn("✓ claude jailed (tier private-home, context blind): answered", text)
        self.assertIn("run doctor-live-claude-unjailed-", text)
        calls = box.calls("claude-jailed", "claude")
        self.assertEqual(calls, [], "each turn is an ask of its own, under its own run")

    def test_a_jail_that_breaks_the_cli_is_named_as_the_jails(self):
        # The fake bwrap refuses to run anything, as a broken jail would.
        box = Sandbox(self, fake_bwrap=True)
        box.tier("enforced", "private-home", "none")
        with patch.object(bwrap.sys, "platform", "linux"):
            data = doctor.live("codex", box.project)
        jailed, unjailed = data["turns"]
        self.assertEqual((jailed["tier"], jailed["status"]), ("enforced", "stopped"))
        self.assertTrue(jailed["error"], "the reason the jail stopped the seat is shown")
        self.assertEqual(unjailed["status"], "answered")
        text, bad = doctor.render_live(data)
        self.assertTrue(bad)
        self.assertIn("fails in the jail", text)

    def test_a_harness_that_cannot_withhold_tools_still_gets_both_turns(self):
        box = Sandbox(self)
        (box.home / ".gemini").mkdir(exist_ok=True)
        (box.home / ".gemini/oauth_creds.json").write_text("{}")
        data = doctor.live("agy", box.project)
        jailed, unjailed = data["turns"]
        self.assertNotIn("cannot confine", jailed.get("error") or "")
        self.assertEqual(unjailed["status"], "answered", unjailed.get("error"))

    def test_a_refusal_is_named_as_convenes_not_the_clis(self):
        data = {"harness": "x", "turns": [
            {"label": "jailed", "tier": "enforced", "context": "blind", "status": "refused",
             "error": "e"},
            {"label": "unjailed", "tier": "none", "context": "full", "status": "refused",
             "error": "e"}]}
        text, bad = doctor.render_live(data)
        self.assertTrue(bad)
        self.assertIn("it is convene's, not the CLI's", text)
        self.assertNotIn("CLI itself is not working", text)

    def test_the_cli_flag_names_the_harness(self):
        box = Sandbox(self)
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            from convene.cli import main
            code = main(["--project", str(box.project), "doctor", "--live", "claude"])
        self.assertEqual(code, 0, out.getvalue())
        self.assertIn("claude unjailed (tier none, context full): answered", out.getvalue())


class DoctorTests(unittest.TestCase):
    def setUp(self):
        self.box = Sandbox(self)
        real = shutil.which
        def which(name, *args, **kwargs):
            return None if name == "bwrap" else real(name, *args, **kwargs)
        patcher = patch.object(doctor.shutil, "which", side_effect=which)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_probes_run_against_the_stubs_and_report(self):
        data = doctor.report(project_root=self.box.project)
        for name in ("claude", "codex"):
            self.assertTrue(data["harnesses"][name]["installed"])
            self.assertEqual(data["harnesses"][name]["credentials"], "present")
            self.assertTrue(all(p["ok"] for p in data["harnesses"][name]["probes"]),
                            data["harnesses"][name]["probes"])
        text, bad = doctor.render(data)
        self.assertFalse(bad)
        self.assertIn("✓ claude 2.1.278", text)

    def test_dead_flag_is_reported_with_its_reason(self):
        probe = doctor.Probe("--bogus", ("--help",), needles=("never-printed",), why="reason here")
        ok, detail = doctor.run_probe("claude", probe)
        self.assertFalse(ok)
        self.assertIn("accepted a deliberately invalid value", detail)

    def test_a_feature_that_stays_on_is_reported(self):
        """A codex feature's invalid value errors whether or not the feature
        exists, so its probe reads `features list` with the setting applied."""
        labels = [p.label for p in harnesses.get("codex").probes]
        for label in ("features.apps", "features.plugins", "features.image_generation",
                      "multi_agent_v2 thread limit", "tool-free features"):
            self.assertIn(label, labels)
        probe = doctor.Probe("apps", ("features", "list"), expect="ok",
                             patterns=(r"^apps\s.*\sfalse\s*$",), why="reason here")
        ok, detail = doctor.run_probe("codex", probe)
        self.assertFalse(ok)
        self.assertIn("no longer matches", detail)

    def test_missing_codex_login_is_named(self):
        (self.box.home / ".codex/auth.json").unlink()
        data = doctor.report(probes=False)
        self.assertIn("auth.json", data["harnesses"]["codex"]["credentials"])

    def test_an_agy_login_is_confirmed_by_asking_the_account(self):
        """No file shows agy's keyring login, so a home without credential
        files proves nothing either way; `agy usage` answering does."""
        for name in ("oauth_creds.json", "google_accounts.json", "installation_id"):
            (self.box.home / ".gemini" / name).unlink(missing_ok=True)
        data = doctor.report(probes=False)
        self.assertEqual(data["harnesses"]["agy"]["credentials"],
                         "confirmed (`agy usage` read the account)")

    def test_a_signed_out_agy_is_named_and_its_probe_left_untested(self):
        """Signed out, agy asks for a login before it reads `--model`, so the
        probe must not report the flag dead."""
        with patch.dict(os.environ, {"CONVENE_STUB_AGY_SIGNED_OUT": "1"}):
            data = doctor.report()
        entry = data["harnesses"]["agy"]
        self.assertTrue(entry["credentials"].startswith("missing: agy is not signed in"),
                        entry["credentials"])
        self.assertIn("Please sign in", entry["credentials"])
        probe = entry["probes"][0]
        self.assertFalse(probe["ok"])
        self.assertTrue(probe["detail"].startswith("untested: agy asked for a login"),
                        probe["detail"])
        self.assertNotIn("dead", probe["detail"])
        text, bad = doctor.render(data)
        self.assertIn("credentials missing: agy is not signed in", text)
        self.assertTrue(bad)

    def test_a_dead_flag_names_what_the_cli_printed(self):
        probe = doctor.Probe("--bogus", ("--version",), needles=("never-printed",),
                             why="reason here")
        ok, detail = doctor.run_probe("agy", probe)
        self.assertFalse(ok)
        self.assertIn("accepted a deliberately invalid value", detail)
        self.assertIn("it printed: 1.2.7", detail)

    def test_first_line_skips_spinner_frames_and_escapes(self):
        out = "\r⠋ Fetching usage...\r⠙ Fetching usage...\r\x1b[K\nError: Please sign in.\nmore"
        self.assertEqual(doctor.first_line(out), "Error: Please sign in.")
        self.assertEqual(doctor.first_line(""), "")


if __name__ == "__main__":
    unittest.main()
