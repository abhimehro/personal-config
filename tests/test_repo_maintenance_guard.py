"""Guard regression tests. No network, personal checkout, or real analyzer."""

import contextlib
import importlib.util
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

BIN = Path(__file__).resolve().parents[1] / "maintenance/bin"
SPEC = importlib.util.spec_from_file_location("repo_guard", BIN / "repo_maintenance_guard.py")
guard = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(guard)
HEAD = "a" * 40
TIP = "b" * 40


def _is_case_insensitive_fs(root):
    probe_dir = Path(tempfile.mkdtemp(prefix="case-probe-", dir=root))
    lower = probe_dir / "probe.tmp"
    upper = probe_dir / "PROBE.TMP"
    try:
        lower.write_text("probe\n")
        return upper.exists() and os.path.samefile(lower, upper)
    finally:
        lower.unlink(missing_ok=True)
        probe_dir.rmdir()


class GuardTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.repo = self.home / "dev/surf"
        (self.repo / ".git").mkdir(parents=True)
        (self.repo / ".trunk").mkdir()
        (self.repo / ".trunk/trunk.yaml").write_text("version: 0.1\n")
        self.g = guard.Guard(self.home)
        self.events = []
        self.g.log = self.events.append
        self.g.monitor = Mock()
        self.calls = []
        self.status = ""
        self.head = HEAD
        self.g.run = self.fake

    def fake(self, args, cwd=None, timeout=30, **kwargs):
        self.calls.append(args)
        if args[0] == "trunk":
            self.assertEqual(args, ["trunk", "upgrade", "--dry-run", "--no-progress"])
            return "previews available"
        if args[0] == str(self.g.cli):
            if args[1] == "cypher":
                return json.dumps({
                    "row_count": 1,
                    "markdown": "| f.filePath |\n| --- |\n| src/main.py |",
                    "staleness": {"status": "current", "branch": "main", "lastCommit": self.head,
                                  "measuredAgainst": "HEAD"},
                })
            if args[1] == "analyze":
                return "exit zero alone is NOT evidence"
            self.fail(f"unexpected CLI call {args[1]}")
        self.assertEqual(args[0], "git")
        if "status" in args:
            return self.status
        if "symbolic-ref" in args or "branch" in args:
            return "main"
        if "remote" in args:
            return f"git@github.com:abhimehro/{cwd.name}.git"
        if "rev-parse" in args:
            if "--show-toplevel" in args:
                return str(cwd)
            if "--abbrev-ref" in args:
                return "origin/main"
            if "FETCH_HEAD" in args or any("origin/main" in s for s in args):
                return TIP
            return self.head
        if "fetch" in args or "merge-base" in args or "ls-files" in args or "diff-tree" in args:
            return ""
        if "update-ref" in args:
            self.head = args[-2]
            return ""
        if "read-tree" in args:
            return ""
        if "merge" in args:
            self.head = TIP
            return ""
        self.fail(f"unexpected Git operation {args}")

    def mirror(self):
        path = self.g.clones / "personal-config"
        (path / ".git").mkdir(parents=True)
        (path / ".gitnexusrc").write_text('{"embeddings":true}')
        return path

    def metadata(self, repo, *, version=None, dirty=False):
        storage = repo / ".gitnexus"
        storage.mkdir(exist_ok=True)
        data = {
            "repoPath": str(repo), "storagePath": str(storage),
            "lastCommit": self.head, "branch": "main",
            "runnerIdentity": {"cliVersion": version or guard.RC},
            "stats": {"files": 2, "nodes": 3, "embeddings": 0},
            "fileHashes": {"src/main.py": "test-hash"},
            "capabilities": {"graph": {"status": "available"}, "fts": {"status": "available"}},
            "indexCoverage": {"dirtyPaths": ["x"] if dirty else [], "maxFileSizeBytes": 524288},
        }
        (repo / "src").mkdir(exist_ok=True)
        (repo / "src/main.py").write_text("print(1)\n")
        (storage / "meta.json").write_text(json.dumps(data))
        return storage

    def test_surf_staged_files_never_trigger_trunk_or_mutation(self):
        for dirty in ("A  .trunk/trunk.yaml\nM  packages/backend/src/store/models.rs", " M app", "?? new"):
            self.status = dirty
            with self.assertRaises(guard.Failure):
                self.g.preview([self.repo])
        self.assertTrue(any("status" in c for c in self.calls))
        self.assertFalse(any(c[0] != "git" or set(c) & {"commit", "reset", "add", "push"} for c in self.calls))

    def test_clean_trunk_is_only_a_dry_run(self):
        self.g.preview([self.repo])
        self.assertEqual([c for c in self.calls if c[0] == "trunk"],
                         [["trunk", "upgrade", "--dry-run", "--no-progress"]])
        self.assertTrue(any("PREVIEW" in e for e in self.events))

    def test_dirty_mirror_blocked_before_fetch(self):
        self.status = " D client/index.html\n?? client/index copy.html"
        with self.assertRaises(guard.Failure):
            self.g.update(self.mirror(), "main")
        self.assertFalse(any("fetch" in c or "merge" in c for c in self.calls))

    def test_fetch_does_not_authorize_merging_after_an_edit(self):
        def changed(args, **kw):
            if "fetch" in args:
                self.status = "M  changed-while-fetching"
            return self.fake(args, **kw)
        self.g.run = changed
        with self.assertRaises(guard.Failure):
            self.g.update(self.mirror(), "main")
        self.assertTrue(any("fetch" in c for c in self.calls))
        self.assertFalse(any("merge" in c for c in self.calls))

    def test_update_is_exact_fast_forward_or_nothing(self):
        self.g.update(self.mirror(), "main")
        fetch = next(c for c in self.calls if "fetch" in c)
        self.assertTrue({"--no-prune", "--no-prune-tags", "--refmap=", "--no-write-fetch-head"} <= set(fetch))
        merge = next(c for c in self.calls if "merge" in c)
        self.assertTrue({"--ff-only", "--no-edit", "--no-overwrite-ignore", "--no-autostash", TIP} <= set(merge))
        self.assertFalse(any(set(c) & {"checkout", "reset", "clean", "push", "--force", "update-ref", "read-tree"} for c in self.calls))

    def test_update_propagates_hold_and_batch_timeout_without_killing_merge(self):
        for exc_cls in (guard.Hold, guard.BatchTimeout):
            with self.subTest(exc=exc_cls.__name__):
                g = guard.Guard(self.home)
                g.log = self.events.append
                g.monitor = Mock()
                mirror = self.g.clones / f"repo-{exc_cls.__name__.lower()}"
                (mirror / ".git").mkdir(parents=True, exist_ok=True)
                with patch.dict(guard.MIRRORS, {mirror.name: "main"}):
                    def fake_run(args, *, exc_cls=exc_cls, **kw):
                        if "merge" in args:
                            self.assertFalse(kw.get("allow_cancel", True))
                            self.assertTrue(kw.get("file_output", False))
                            raise exc_cls("pressure during merge")
                        return self.fake(args, **kw)
                    g.run = fake_run
                    with self.assertRaises(exc_cls):
                        g.update(mirror, "main")

    def test_real_git_merge_ignored_collisions_and_branch_switch(self):
        fixture_env = {
            **os.environ,
            "HOME": str(self.home),
            "XDG_CONFIG_HOME": str(self.home / ".config"),
            "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_CONFIG_SYSTEM": "/dev/null",
        }
        git_base = ["git", "-c", "core.hooksPath=/dev/null", "-c", "commit.gpgSign=false"]

        def git_call(*args, cwd=None, silence_stderr=False):
            subprocess.check_call(
                [*git_base, *args],
                cwd=cwd,
                env=fixture_env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL if silence_stderr else None,
            )

        def git_out(*args, cwd=None):
            return subprocess.check_output(
                [*git_base, *args],
                cwd=cwd,
                env=fixture_env,
                text=True,
            ).strip()

        def make_bare_and_mirror(name, *, ign_setup):
            origin = self.home / f"origin-{name}.git"
            work = self.home / f"work-{name}"
            mirror = self.home / f"mirror-{name}"
            git_call("init", "--bare", "-b", "main", str(origin))
            git_call("clone", str(origin), str(work), silence_stderr=True)
            git_call("-C", str(work), "config", "user.email", "t@example.invalid")
            git_call("-C", str(work), "config", "user.name", "Test")
            (work / ".gitignore").write_text("*.ign\nLocal.env\nlocal.env\nfoo/\nfoo\n")
            (work / "base.txt").write_text("base\n")
            git_call("-C", str(work), "add", ".gitignore", "base.txt")
            git_call("-C", str(work), "commit", "-m", "c1")
            c1 = git_out("-C", str(work), "rev-parse", "HEAD")
            git_call("-C", str(work), "push", "-u", "origin", "main", silence_stderr=True)
            git_call("clone", str(origin), str(mirror), silence_stderr=True)
            git_call("-C", str(mirror), "remote", "set-url", "origin", f"git@github.com:abhimehro/{mirror.name}.git")
            ign_setup(work, mirror)
            git_call("-C", str(work), "commit", "-m", "c2")
            c2 = git_out("-C", str(work), "rev-parse", "HEAD")
            git_call("-C", str(work), "push", "origin", "main", silence_stderr=True)
            # Pre-populate tracking ref without network fetch via local fetch
            git_call("-C", str(mirror), "fetch", str(origin), "refs/heads/main:refs/remotes/origin/main", silence_stderr=True)
            return mirror, c1, c2

        def run_real_update(mirror):
            g = guard.Guard(self.home)
            g.clones = self.home
            g.log = self.events.append
            g.monitor = Mock()
            g.last_check = time.monotonic()
            orig_run = g.run
            def local_fetch_run(args, cwd=None, **kw):
                if "fetch" in args:
                    return ""
                return orig_run(args, cwd=cwd, **kw)
            g.run = local_fetch_run
            with g.locked(), patch.dict(guard.MIRRORS, {mirror.name: "main"}):
                return g.update(mirror, "main")

        # 1. Exact ignored collision
        def exact_setup(w, m):
            (w / "a.ign").write_text("tracked\n")
            git_call("-C", str(w), "add", "-f", "a.ign")
            (m / "a.ign").write_text("keep\n")
        m1, c1, _ = make_bare_and_mirror("exact", ign_setup=exact_setup)
        with self.assertRaises(guard.Failure):
            run_real_update(m1)
        self.assertEqual(git_out("-C", str(m1), "rev-parse", "HEAD"), c1)
        self.assertEqual((m1 / "a.ign").read_text(), "keep\n")

        # 2. Case-insensitive ignored collision (Local.env vs local.env)
        with self.subTest("case_insensitive_ignored_collision"):
            if not _is_case_insensitive_fs(self.home):
                self.skipTest("fixture filesystem is case-sensitive")

            def case_setup(w, m):
                (w / "local.env").write_text("tracked\n")
                git_call("-C", str(w), "add", "-f", "local.env")
                (m / "Local.env").write_text("keep_upper\n")
            m2, c1, _ = make_bare_and_mirror("case", ign_setup=case_setup)
            with self.assertRaises(guard.Failure):
                run_real_update(m2)
            self.assertEqual(git_out("-C", str(m2), "rev-parse", "HEAD"), c1)
            self.assertEqual((m2 / "Local.env").read_text(), "keep_upper\n")

        # 3. D/F collision: ignored foo/secret.txt vs tracked file foo
        def df1_setup(w, m):
            (w / "foo").write_text("tracked_file\n")
            git_call("-C", str(w), "add", "-f", "foo")
            (m / "foo").mkdir()
            (m / "foo/secret.txt").write_text("keep_secret\n")
        m3, c1, _ = make_bare_and_mirror("df1", ign_setup=df1_setup)
        with self.assertRaises(guard.Failure):
            run_real_update(m3)
        self.assertEqual(git_out("-C", str(m3), "rev-parse", "HEAD"), c1)
        self.assertEqual((m3 / "foo/secret.txt").read_text(), "keep_secret\n")

        # 4. D/F collision: ignored file foo vs tracked foo/bar.txt
        def df2_setup(w, m):
            (w / "foo").mkdir()
            (w / "foo/bar.txt").write_text("tracked_nested\n")
            git_call("-C", str(w), "add", "-f", "foo/bar.txt")
            (m / "foo").write_text("keep_file\n")
        m4, c1, _ = make_bare_and_mirror("df2", ign_setup=df2_setup)
        with self.assertRaises(guard.Failure):
            run_real_update(m4)
        self.assertEqual(git_out("-C", str(m4), "rev-parse", "HEAD"), c1)
        self.assertEqual((m4 / "foo").read_text(), "keep_file\n")

        # 5. Concurrent branch switch during fetch is rejected before merge
        def clean_setup(w, _m):
            (w / "base.txt").write_text("c2\n")
            git_call("-C", str(w), "add", "base.txt")
        m5, c1, c2 = make_bare_and_mirror("switch", ign_setup=clean_setup)
        git_call("-C", str(m5), "branch", "feature", c1)
        g5 = guard.Guard(self.home)
        g5.clones = self.home
        g5.log = self.events.append
        g5.monitor = Mock()
        g5.last_check = time.monotonic()
        orig_run5 = g5.run
        def switch_on_fetch(args, cwd=None, **kw):
            if "fetch" in args:
                git_call("-C", str(cwd), "switch", "-q", "feature")
                return ""
            return orig_run5(args, cwd=cwd, **kw)
        g5.run = switch_on_fetch
        with g5.locked(), patch.dict(guard.MIRRORS, {m5.name: "main"}), self.assertRaisesRegex(guard.Failure, "HEAD moved"):
            g5.update(m5, "main")
        self.assertEqual(git_out("-C", str(m5), "rev-parse", "main"), c1)
        self.assertEqual(git_out("-C", str(m5), "rev-parse", "feature"), c1)

        # 6. Switch between pre-merge checkout() and merge is detected post-merge
        # (documents single-command `git merge` boundary — no split update-ref/read-tree)
        git_call("-C", str(m5), "switch", "-q", "main")
        g6 = guard.Guard(self.home)
        g6.clones = self.home
        g6.log = self.events.append
        g6.monitor = Mock()
        g6.last_check = time.monotonic()
        orig_run6 = g6.run
        def switch_before_merge(args, cwd=None, **kw):
            if "fetch" in args:
                return ""
            if "merge" in args:
                git_call("-C", str(cwd), "switch", "-q", "feature")
            return orig_run6(args, cwd=cwd, **kw)
        g6.run = switch_before_merge
        with g6.locked(), patch.dict(guard.MIRRORS, {m5.name: "main"}), self.assertRaisesRegex(guard.Failure, "not verified"):
            g6.update(m5, "main")
        self.assertEqual(git_out("-C", str(m5), "rev-parse", "main"), c1)
        self.assertEqual(git_out("-C", str(m5), "rev-parse", "feature"), c2)

    def test_case_collision_subcase_skips_on_case_sensitive_fs(self):
        # Probe runs cleanly on the real fixture filesystem and cleans up after itself.
        self.assertIsInstance(_is_case_insensitive_fs(self.home), bool)
        self.assertEqual(list(self.home.glob("case-probe-*")), [])

        # Probe returns False when uppercase sibling does not exist (case-sensitive FS).
        orig_exists = Path.exists

        def fake_exists(path_obj, *args, **kwargs):
            if path_obj.name == "PROBE.TMP":
                return False
            return orig_exists(path_obj, *args, **kwargs)

        with patch.object(Path, "exists", new=fake_exists):
            self.assertFalse(_is_case_insensitive_fs(self.home))
        self.assertEqual(list(self.home.glob("case-probe-*")), [])

        # Exercise the subcase #2 skip path end-to-end; subcases 1, 3, 4, 5, 6 still run.
        orig_update = guard.Guard.update
        updated_mirrors = []

        def spy_update(guard_self, repo, *args, **kwargs):
            updated_mirrors.append(repo.name)
            return orig_update(guard_self, repo, *args, **kwargs)

        with patch.dict(globals(), {"_is_case_insensitive_fs": lambda _root: False}), \
                patch.object(guard.Guard, "update", new=spy_update):
            case_test = GuardTest("test_real_git_merge_ignored_collisions_and_branch_switch")
            result = unittest.TestResult()
            case_test.run(result)
        self.assertTrue(result.wasSuccessful(), f"errors={result.errors} failures={result.failures}")
        self.assertEqual(len(result.skipped), 1)
        self.assertIn("case-sensitive", result.skipped[0][1])
        self.assertEqual(
            updated_mirrors,
            ["mirror-exact", "mirror-df1", "mirror-df2", "mirror-switch", "mirror-switch"],
        )

    def test_repair_stranded_gitnexusrc_safety_checks(self):
        mirror = self.mirror()
        self.g.watcher_stopped = True
        # Dirty repo with extra untracked/modified file must NOT move .gitnexusrc
        def extra_dirty(args, **kw):
            if "status" in args:
                return "?? .gitnexusrc\n?? other.txt"
            if "ls-tree" in args:
                return f"100644 blob {HEAD}\t.gitnexusrc"
            return self.fake(args, **kw)
        self.g.run = extra_dirty
        self.g.repair_stranded_gitnexusrc(mirror, "main")
        self.assertTrue((mirror / ".gitnexusrc").exists())

        # Symlink in origin tree must NOT move .gitnexusrc
        def symlink_blob(args, **kw):
            if "status" in args:
                return "?? .gitnexusrc"
            if "ls-tree" in args:
                return f"120000 blob {HEAD}\t.gitnexusrc"
            return self.fake(args, **kw)
        self.g.run = symlink_blob
        self.g.repair_stranded_gitnexusrc(mirror, "main")
        self.assertTrue((mirror / ".gitnexusrc").exists())

        # Detached HEAD / missing origin ref returns cleanly without crashing
        def detached(args, **kw):
            if "symbolic-ref" in args:
                raise guard.Failure("detached")
            return self.fake(args, **kw)
        self.g.run = detached
        self.g.repair_stranded_gitnexusrc(mirror, "main")
        self.assertTrue((mirror / ".gitnexusrc").exists())

        # Regular file at .git/stranded raises Failure (not FileExistsError)
        def clean_stranded(args, **kw):
            if "status" in args:
                return "?? .gitnexusrc"
            if "ls-tree" in args:
                return f"100644 blob {HEAD}\t.gitnexusrc"
            return self.fake(args, **kw)
        self.g.run = clean_stranded
        (mirror / ".git/stranded").write_text("not a dir")
        with self.assertRaisesRegex(guard.Failure, "unsafe .git/stranded"):
            self.g.repair_stranded_gitnexusrc(mirror, "main")
        (mirror / ".git/stranded").unlink()

        # Sole ?? .gitnexusrc tracked as 100644 blob moves into .git/stranded/
        self.g.repair_stranded_gitnexusrc(mirror, "main")
        self.assertFalse((mirror / ".gitnexusrc").exists())
        moved = list((mirror / ".git/stranded").glob("gitnexusrc-*/.gitnexusrc"))
        self.assertEqual(len(moved), 1)
        self.assertEqual(moved[0].read_text(), '{"embeddings":true}')

    def test_current_graph_is_queried_and_not_rebuilt(self):
        self.metadata(self.repo)
        self.g.index(self.repo)
        query = next(c for c in self.calls if "cypher" in c)
        self.assertIn("src/main.py", query[2])
        self.assertFalse(any("analyze" in c for c in self.calls))

    def test_graph_receipt_and_result_must_both_be_complete(self):
        self.metadata(self.repo)
        meta = self.g.metadata(self.repo)
        for change in ({"truncated": True}, {"partial": True}, {"markdown": "wrong.py"}):
            def bad_query(args, *, change=change, **kw):
                result = json.loads(self.fake(args, **kw))
                return json.dumps({**result, **change})
            self.g.run = bad_query
            self.assertFalse(self.g.usable(self.repo, "main", HEAD, meta, False))
        self.g.run = self.fake
        meta["stats"]["embeddings"] = 10
        meta["capabilities"]["vectorSearch"] = {"status": "unavailable"}
        self.assertFalse(self.g.usable(self.repo, "main", HEAD, meta, True))
        meta["capabilities"]["fts"]["status"] = "unavailable"
        self.assertFalse(self.g.usable(self.repo, "main", HEAD, meta, False))

    def test_graph_write_collapsed_and_incremental_in_progress_force_rebuild(self):
        self.metadata(self.repo)
        base_meta = self.g.metadata(self.repo)
        # Clean metadata without either marker (or explicit None/False) is usable.
        for clean_extra in ({}, {"graphWriteCollapsed": False, "incrementalInProgress": None}):
            with self.subTest(clean_extra=clean_extra):
                self.calls.clear()
                self.assertTrue(self.g.usable(self.repo, "main", HEAD, {**base_meta, **clean_extra}, False))
        # Any truthy graphWriteCollapsed or incrementalInProgress rejects CURRENT
        # before querying cypher and forces index() to invoke analyze for repair.
        for marker in (
            {"graphWriteCollapsed": True},
            {"graphWriteCollapsed": {"expected": 500, "persisted": 10}},
            {"incrementalInProgress": True},
            {"incrementalInProgress": {"attemptId": "a1", "phase": "fts"}},
        ):
            with self.subTest(marker=marker):
                self.metadata(self.repo)
                meta = {**self.g.metadata(self.repo), **marker}
                (self.repo / ".gitnexus/meta.json").write_text(json.dumps(meta))
                self.calls.clear()
                self.assertFalse(self.g.usable(self.repo, "main", HEAD, meta, False))
                self.assertFalse(any("cypher" in c for c in self.calls))
                # If analyze leaves the marker in place, index() invokes analyze AND refuses success.
                with self.assertRaisesRegex(guard.Failure, "index or coverage not verified"):
                    self.g.index(self.repo)
                self.assertTrue(any("analyze" in c for c in self.calls))
                # If analyze clears the marker, index() succeeds.
                self.calls.clear()

                def repair_run(args, **kw):
                    out = self.fake(args, **kw)
                    if "analyze" in args:
                        self.metadata(self.repo)
                    return out

                self.g.run = repair_run
                try:
                    self.g.index(self.repo)
                finally:
                    self.g.run = self.fake
                self.assertTrue(any("analyze" in c for c in self.calls))

    def test_skipped_worktree_and_assume_unchanged_files_block_updates(self):
        for flag in ("S", "h"):
            def hidden(args, *, flag=flag, **kw):
                if "ls-files" in args:
                    return f"{flag} hidden.txt\0"
                return self.fake(args, **kw)
            self.g.run = hidden
            with self.assertRaisesRegex(guard.Failure, "hidden"):
                self.g.checkout(self.repo)
        self.assertFalse(any("fetch" in c or "merge" in c for c in self.calls))

    def test_concurrent_writer_or_sustained_cpu_prevents_admission(self):
        for command, expected in (
            ("/bin/gitnexus analyze", "gitnexus"),
            ("node /store/gitnexus/dist/cli/index.js analyze", "gitnexus"),
            ("node .gitnexus/run.cjs analyze", "gitnexus"),
            ("trunk check --all", "trunk"),
            ("/opt/homebrew/bin/mo clean", "cleaner"),
            ("pnpm store prune", "cleaner"),
            ("cmm clean dev", "cleaner"),
            ("cargo test", "build"),
            ("env -u FOO gitnexus analyze", "gitnexus"),
            ("env -C /tmp/repo gitnexus analyze", "gitnexus"),
            ("env -P /opt/homebrew/bin gitnexus analyze", "gitnexus"),
            ("env -P /opt/homebrew/bin -S 'gitnexus analyze'", "gitnexus"),
            ("env -S '-P /usr/bin gitnexus analyze'", "gitnexus"),
            ("env -iP /opt/homebrew/bin gitnexus analyze", "gitnexus"),
            ("env -iC /tmp gitnexus analyze", "gitnexus"),
            ("env -iu FOO gitnexus analyze", "gitnexus"),
            ("env -uP gitnexus analyze", "gitnexus"),
            ("env -uP echo hi", None),
            ("env -S 'gitnexus analyze'", "gitnexus"),
            ("env -S 'FOO=1 gitnexus analyze'", "gitnexus"),
            ("env -S '-u FOO BAR=2 gitnexus analyze'", "gitnexus"),
            ("env --split-string='FOO=1 gitnexus analyze'", "gitnexus"),
            ("env -S'FOO=1 gitnexus analyze'", "gitnexus"),
            ("env -S'-u FOO gitnexus analyze'", "gitnexus"),
            ("env -iS 'FOO=1 gitnexus analyze'", "gitnexus"),
            ("env -iS'FOO=1 gitnexus analyze'", "gitnexus"),
            ("env -uS gitnexus analyze", "gitnexus"),
            ("env -uS echo hi", None),
            ("env -S 'FOO=1 echo hi'", None),
            ('env -S "unterminated', "env"),
            ("env -S 'FOO=1 \"unterminated'", "env"),
            ("env -S'FOO=1 \"unterminated'", "env"),
            ('env --split-string="unterminated', "env"),
            ("env -S", "env"),
            ("env -S '' -S '' -S '' -S '' -S 'echo hi'", "env"),
            ("/bin/sh -c \"trap 'term=1", None),
            ("gitnexus auto-sync", "gitnexus"),
            ("gitnexus auto-sync status", None),
            ("gitnexus auto-sync stop", None),
            ("timeout -s TERM 10m gitnexus analyze", "gitnexus"),
            ("exec -a foo gitnexus analyze", "gitnexus"),
            ("time -f %e trunk check", "trunk"),
            ("node --max-old-space-size 4096 /store/gitnexus/dist/cli/index.js analyze", "gitnexus"),
            ("node -r dotenv/config /store/gitnexus/dist/cli/index.js analyze", "gitnexus"),
            ("node analyze-worker.mjs", "gitnexus"),
            ("node /opt/homebrew/bin/pnpm.cjs store prune", "cleaner"),
            ("pnpm --dir /tmp store prune", "cleaner"),
            ("pnpm -C /tmp store prune", "cleaner"),
            ("pnpm exec gitnexus analyze", "gitnexus"),
            ("npx gitnexus analyze", "gitnexus"),
            ("swift --package-path /tmp build", "build"),
            ("cargo +nightly test", "build"),
            ("gitnexus --repo /tmp analyze", "gitnexus"),
            ("trunk --config foo check", "trunk"),
            ("gitnexus analyze --repo foo -- --help", "gitnexus"),
            ("gitnexus-safe check", None),
            ("gitnexus analyze --help", None),
            ("node -e 'console.log(1)'", None),
            ("zsh -c 'echo gitnexus analyze && trunk check'", None),
            ("rg 'trunk check' .", None),
        ):
            self.assertEqual(guard.competitor_category(command), expected, command)
        g = guard.Guard(self.home)
        with patch.object(guard, "telemetry", return_value=(1, 0.1, 20, 0)), \
                patch.object(guard, "system_read", return_value="10 10 99.0 worker\n"), \
                patch.object(guard.os, "cpu_count", return_value=1), \
                self.assertRaisesRegex(guard.Hold, "CPU"):
            g.monitor()
        with patch.object(guard, "telemetry", return_value=(1, 0.1, 20, 0)), \
                patch.object(guard, "system_read", return_value="11 999 0.1 /bin/trunk check\n"), \
                self.assertRaisesRegex(guard.Hold, "competing trunk process detected"):
            g.monitor()
        # A competing process sharing os.getpgrp() (with pid != os.getpid()) must still be detected.
        other_pid = os.getpid() + 1
        same_pgid = os.getpgrp()
        with patch.object(guard, "telemetry", return_value=(1, 0.1, 20, 0)), \
                patch.object(guard, "system_read", return_value=f"{other_pid} {same_pgid} 0.1 /bin/trunk check\n"), \
                self.assertRaisesRegex(guard.Hold, "competing trunk process detected"):
            g.monitor()
        # Unparseable env -S input must fail conservatively as Hold, never ValueError or pass.
        with patch.object(guard, "telemetry", return_value=(1, 0.1, 20, 0)), \
                patch.object(guard, "system_read", return_value="12 888 0.1 env -S 'FOO=1 \"unterminated\n"), \
                self.assertRaisesRegex(guard.Hold, "competing env process detected"):
            g.monitor()

    def test_wrong_version_dirty_or_missing_receipt_cannot_claim_success(self):
        for opts in ({"version": "1.6.12"}, {"dirty": True}):
            self.metadata(self.repo, **opts)
            with self.assertRaises(guard.Failure):
                self.g.index(self.repo)
        calls = [c for c in self.calls if "analyze" in c]
        self.assertEqual(len(calls), 2)
        for args in calls:
            self.assertIn("--index-only", args)
            self.assertEqual(args[args.index("--workers") + 1], "1")
            self.assertIn("--resource-budget", args)
            self.assertFalse(set(args) & {"--force", "--no-parse-cache", "--skip-fts", "--drop-embeddings"})

    def test_query_must_be_current_and_return_a_file(self):
        self.metadata(self.repo)
        for result in ({}, {"row_count": 0}, {"row_count": 1, "staleness": {"status": "stale"}}):
            def bad_query(args, *, result=result, **kw):
                if "cypher" in args:
                    return json.dumps(result)
                return self.fake(args, **kw)
            self.g.run = bad_query
            with self.assertRaises(guard.Failure):
                self.g.index(self.repo)

    def test_graph_probe_supports_spaces_unicode_and_safe_cypher_escaping(self):
        # 1. Spaces and Unicode path accepted with safe Cypher literal encoding.
        unicode_rel = "My Sources/café.py"
        unicode_file = self.repo / unicode_rel
        unicode_file.parent.mkdir(parents=True, exist_ok=True)
        unicode_file.write_text("x = 1\n")
        self.metadata(self.repo)
        meta_u = {**self.g.metadata(self.repo), "fileHashes": {unicode_rel: "h"}}

        def cypher_echo(args, **kw):
            if "cypher" in args:
                self.calls.append(args)
                return json.dumps({
                    "row_count": 1,
                    "markdown": f"| f.filePath |\n| --- |\n| {current_rel} |",
                    "staleness": {"measuredAgainst": "HEAD", "status": "current", "branch": "main", "lastCommit": HEAD},
                })
            return self.fake(args, **kw)

        current_rel = unicode_rel
        self.g.run = cypher_echo
        self.calls.clear()
        self.assertTrue(self.g.usable(self.repo, "main", HEAD, meta_u, False))
        self.assertIn("WHERE f.filePath = 'My Sources/café.py'", self.calls[0][2])

        # 2. Single quote and backslash are escaped (backslash first, then single quote).
        quoted_rel = "My Sources/o'hare\\v1.py"
        quoted_file = self.repo / quoted_rel
        quoted_file.write_text("x = 2\n")
        meta_q = {**meta_u, "fileHashes": {quoted_rel: "h"}}
        current_rel = quoted_rel
        self.calls.clear()
        self.assertTrue(self.g.usable(self.repo, "main", HEAD, meta_q, False))
        self.assertIn("WHERE f.filePath = 'My Sources/o\\'hare\\\\v1.py'", self.calls[0][2])

        # 3. Pipe character matches GitNexus's escaped markdown table cell (\|).
        pipe_rel = "My Sources/a|b.py"
        pipe_file = self.repo / pipe_rel
        pipe_file.write_text("x = 3\n")
        meta_p = {**meta_u, "fileHashes": {pipe_rel: "h"}}
        current_rel = "My Sources/a\\|b.py"
        self.calls.clear()
        self.assertTrue(self.g.usable(self.repo, "main", HEAD, meta_p, False))
        self.assertIn("WHERE f.filePath = 'My Sources/a|b.py'", self.calls[0][2])

        # 4. Unsafe/traversal/control-char paths and out-of-repo symlinks are rejected.
        outside = self.home / "outside.py"
        outside.write_text("secret = 1\n")
        link = self.repo / "escape_link.py"
        link.symlink_to(outside)
        unsafe_hashes = {
            "/etc/passwd": "h",
            "../outside.py": "h",
            "a//b.py": "h",
            "bad\nname.py": "h",
            "bad\x00name.py": "h",
            "escape_link.py": "h",
        }
        meta_bad = {**meta_u, "fileHashes": unsafe_hashes}
        with self.assertRaisesRegex(guard.Failure, "no verifiable local file"):
            self.g.usable(self.repo, "main", HEAD, meta_bad, False)

    def test_named_mirror_never_falls_back_to_main_checkout(self):
        repo = self.mirror()
        with self.assertRaises(guard.Failure):
            self.g.index(repo, "github.com/abhimehro/personal-config")
        cmd = next(c for c in self.calls if "analyze" in c)
        self.assertEqual(cmd[cmd.index("--name") + 1], "github.com/abhimehro/personal-config")

    def test_cross_process_lock_and_crash_recovery(self):
        # Both real wrappers must stop before SSH, resource probes or repo access.
        env = {"HOME": str(self.home), "PATH": "/usr/bin:/bin"}
        with self.g.locked():
            for script in ("gitnexus_auto_sync_once.sh", "trunk_upgrade_guarded.sh"):
                out = subprocess.run(["/bin/bash", str(BIN / script)], env=env,
                                     capture_output=True, text=True, timeout=8, cwd=self.home, check=False)
                self.assertEqual(out.returncode, 75, out.stdout + out.stderr)
                self.assertIn("busy", out.stdout + out.stderr)
        with guard.Guard(self.home).locked():
            pass

    def test_timeout_stops_only_the_test_child_and_releases_lock(self):
        g = guard.Guard(self.home)
        g.monitor = Mock()
        g.last_check = time.monotonic()
        g.log = self.events.append
        with g.locked(), self.assertRaises(guard.Hold):
            g.run([sys.executable, "-IB", "-c", "import time; time.sleep(20)"], timeout=0.15)
        lock_file = self.home / ".local/state/repo-maintenance/writer.lock"
        self.assertEqual(lock_file.read_text().strip(), "")
        with self.g.locked():
            pass

    def test_stop_group_waits_for_grandchild_after_leader_exits_on_sigint(self):
        code = (
            "import os, signal, subprocess, sys, time; "
            "subprocess.Popen([sys.executable, '-IB', '-c', "
            "\"import signal, time; signal.signal(signal.SIGINT, signal.SIG_IGN); time.sleep(20)\"], "
            "stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL); "
            "time.sleep(20)"
        )
        proc = subprocess.Popen(
            [sys.executable, "-IB", "-c", code],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            start_new_session=True,
        )
        time.sleep(0.25)
        try:
            guard.stop_group(proc)
            self.assertTrue(guard.wait_group_gone(proc, time.monotonic() + 1))
        finally:
            proc.stdout.close()
            proc.stderr.close()

    def test_batch_deadline_exits_without_stopping_child(self):
        g = guard.Guard(self.home)
        g.log = self.events.append
        g.deadline = time.monotonic() - 1
        with g.locked(), patch.object(guard, "stop_group") as stop_mock:
            with self.assertRaises(guard.BatchTimeout):
                g.run([sys.executable, "-IB", "-c", "import time; time.sleep(1)"], timeout=5)
            stop_mock.assert_not_called()
        lock_file = self.home / ".local/state/repo-maintenance/writer.lock"
        self.assertEqual(lock_file.read_text().strip(), "")

        # Mid-flight deadline expiration leaves proc.pid in writer.lock, skips stop_group,
        # and uses unlinked temp files so a writing child does NOT die from SIGPIPE.
        marker = self.home / "child-survived"
        release = self.home / "release-child"
        writer_code = (
            "import pathlib, time; "
            f"m = pathlib.Path({str(marker)!r}); "
            f"r = pathlib.Path({str(release)!r}); "
            "print('line1', flush=True); "
            "deadline = time.monotonic() + 5\n"
            "while not r.exists() and time.monotonic() < deadline:\n"
            "    time.sleep(0.02)\n"
            "print('line2', flush=True); m.write_text('ok')"
        )
        g2 = guard.Guard(self.home)
        g2.log = self.events.append
        g2.deadline = time.monotonic() + 10
        g2.last_check = time.monotonic() - 5
        proc_pid_seen = []

        def expire_monitor(group=0):
            if group:
                proc_pid_seen.append(group)
                raise guard.BatchTimeout("batch timeout (6h) reached")

        g2.monitor = expire_monitor
        real_popen = guard.subprocess.Popen
        spawned = []

        def capture_popen(*args, **kwargs):
            proc = real_popen(*args, **kwargs)
            spawned.append(proc)
            return proc

        try:
            with g2.locked(), patch.object(guard, "stop_group") as stop_mock, \
                    patch.object(guard.subprocess, "Popen", side_effect=capture_popen):
                with self.assertRaises(guard.BatchTimeout):
                    g2.run([sys.executable, "-IB", "-c", writer_code], timeout=5, file_output=True)
                stop_mock.assert_not_called()
            self.assertEqual(len(spawned), 1)
            child = spawned[0]
            self.assertEqual(proc_pid_seen, [child.pid])
            self.assertIsNone(child.poll())
            self.assertTrue(guard.group_alive(child.pid))
            self.assertEqual(lock_file.read_text().strip(), str(child.pid))
            release.write_text("go")
            self.assertEqual(child.wait(timeout=5), 0)
            self.assertTrue(guard.wait_group_gone(child, time.monotonic() + 1))
            self.assertTrue(marker.is_file(), "child died before finishing writes (SIGPIPE?)")
        finally:
            for proc in spawned:
                if proc.poll() is None:
                    with contextlib.suppress(ProcessLookupError, PermissionError):
                        os.killpg(proc.pid, signal.SIGTERM)
                    try:
                        proc.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        with contextlib.suppress(ProcessLookupError, PermissionError):
                            os.killpg(proc.pid, signal.SIGKILL)
                        proc.wait(timeout=2)
                else:
                    proc.wait(timeout=2)
            lock_file.write_text("")

        # When guard.deadline expires at or before command end inside capture(),
        # BatchTimeout must take precedence over Hold("command deadline reached")
        # in both file_handles and PIPE capture loops, without calling stop_group.
        for use_files in (False, True):
            for cmd_offset, label in ((10.0, "future_cmd_deadline"), (-0.05, "both_expired")):
                with self.subTest(capture_file_handles=use_files, case=label):
                    g3 = guard.Guard(self.home)
                    g3.log = self.events.append
                    g3.last_check = time.monotonic()
                    g3.deadline = time.monotonic() - 0.1
                    fake_proc = Mock()
                    fake_proc.poll.return_value = None
                    fake_proc.stdout = None
                    fake_proc.stderr = None
                    with patch.object(guard, "stop_group") as stop_mock:
                        with self.assertRaises(guard.BatchTimeout):
                            g3.capture(
                                fake_proc,
                                time.monotonic() + cmd_offset,
                                file_handles=(Mock(), None) if use_files else None,
                            )
                        stop_mock.assert_not_called()

    def test_group_alive_handles_macos_eperm(self):
        with patch.object(guard.os, "killpg", side_effect=PermissionError("EPERM")):
            with patch.object(guard.subprocess, "run", return_value=subprocess.CompletedProcess(["ps"], 1, "", "")):
                self.assertFalse(guard.group_alive(55555))
            with patch.object(guard.subprocess, "run", return_value=subprocess.CompletedProcess(["ps"], 1, "", "ps: error")):
                self.assertTrue(guard.group_alive(55555))
            with patch.object(guard.subprocess, "run", return_value=subprocess.CompletedProcess(["ps"], 0, "Z\n", "")):
                self.assertFalse(guard.group_alive(55555))
            with patch.object(guard.subprocess, "run", return_value=subprocess.CompletedProcess(["ps"], 0, "S\n", "")):
                self.assertTrue(guard.group_alive(55555))

    def test_locked_handles_permission_error_and_path_includes_local_bin(self):
        g = guard.Guard(self.home)
        self.assertIn(str(self.home / ".local/bin"), g.env["PATH"].split(":"))
        lock_dir = self.home / ".local/state/repo-maintenance"
        lock_dir.mkdir(parents=True, exist_ok=True)
        (lock_dir / "writer.lock").write_text("4242")
        with patch.object(guard.os, "killpg", side_effect=PermissionError("not owner")), \
                self.assertRaisesRegex(guard.Hold, "permission|reused"), \
                g.locked():
            pass

    def test_pass_fds_scoped_to_analyze_only(self):
        g = guard.Guard(self.home)
        g.monitor = Mock()
        g.last_check = time.monotonic()
        with g.locked(), patch.object(guard.subprocess, "Popen") as popen_mock:
            proc = popen_mock.return_value
            proc.pid = 99999
            proc.returncode = 0
            proc.stdout.close = Mock()
            proc.stderr.close = Mock()
            with patch.object(g, "capture", return_value=("", "")), \
                    patch.object(guard.os, "killpg", side_effect=ProcessLookupError):
                g.run(["trunk", "upgrade", "--dry-run"], timeout=5)
                self.assertEqual(popen_mock.call_args.kwargs["pass_fds"], ())
                g.run([str(g.cli), "analyze", "--index-only"], timeout=5)
                self.assertEqual(popen_mock.call_args.kwargs["pass_fds"], (g.lock.fileno(),))
                self.assertNotEqual(popen_mock.call_args.kwargs["stdout"], subprocess.PIPE)
                g.run(["git", "merge", "--ff-only", TIP], timeout=5, allow_cancel=False, file_output=True)
                self.assertEqual(popen_mock.call_args.kwargs["pass_fds"], (g.lock.fileno(),))
                self.assertNotEqual(popen_mock.call_args.kwargs["stdout"], subprocess.PIPE)

    def test_uninterruptible_child_keeps_lock_and_marker_on_startup_signal(self):
        lock_file = self.home / ".local/state/repo-maintenance/writer.lock"
        release = self.home / "release-merge"
        waiter_code = (
            "import pathlib, time; "
            f"r = pathlib.Path({str(release)!r}); "
            "deadline = time.monotonic() + 5\n"
            "while not r.exists() and time.monotonic() < deadline:\n"
            "    time.sleep(0.02)\n"
        )
        real_popen = guard.subprocess.Popen
        spawned = []

        def popen_then_sigterm(*args, **kwargs):
            proc = real_popen(*args, **kwargs)
            spawned.append(proc)
            guard.interrupted(signal.SIGTERM, None)
            return proc

        g = guard.Guard(self.home)
        g.log = self.events.append
        g.monitor = Mock()
        g.last_check = time.monotonic()
        try:
            with g.locked(), patch.object(guard, "stop_group") as stop_mock, \
                    patch.object(guard.subprocess, "Popen", side_effect=popen_then_sigterm):
                with self.assertRaisesRegex(guard.Hold, "interrupted"):
                    g.run([sys.executable, "-IB", "-c", waiter_code], timeout=5, allow_cancel=False, file_output=True)
                stop_mock.assert_not_called()
            self.assertEqual(len(spawned), 1)
            child = spawned[0]
            self.assertIsNone(child.poll())
            self.assertEqual(lock_file.read_text().strip(), str(child.pid))
            # Even after parent releases its flock handle, child inherits the fd so
            # another guard invocation fails closed with Hold("busy...").
            with self.assertRaisesRegex(guard.Hold, "busy"), guard.Guard(self.home).locked():
                pass
            release.write_text("go")
            self.assertEqual(child.wait(timeout=5), 0)
            self.assertTrue(guard.wait_group_gone(child, time.monotonic() + 1))
            with guard.Guard(self.home).locked():
                pass
            self.assertEqual(lock_file.read_text().strip(), "")
        finally:
            for proc in spawned:
                if proc.poll() is None:
                    with contextlib.suppress(ProcessLookupError, PermissionError):
                        os.killpg(proc.pid, signal.SIGTERM)
                    try:
                        proc.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        with contextlib.suppress(ProcessLookupError, PermissionError):
                            os.killpg(proc.pid, signal.SIGKILL)
                        proc.wait(timeout=2)
                else:
                    proc.wait(timeout=2)
            lock_file.write_text("")

        # Cancellable child still receives stop_group and clears writer.lock on startup signal.
        release2 = self.home / "release-cancel"
        waiter_code2 = waiter_code.replace(str(release), str(release2))
        spawned2 = []

        def popen_then_sigterm2(*args, **kwargs):
            proc = real_popen(*args, **kwargs)
            spawned2.append(proc)
            guard.interrupted(signal.SIGTERM, None)
            return proc

        g2 = guard.Guard(self.home)
        g2.log = self.events.append
        g2.monitor = Mock()
        g2.last_check = time.monotonic()
        try:
            with g2.locked(), patch.object(guard.subprocess, "Popen", side_effect=popen_then_sigterm2), \
                    self.assertRaisesRegex(guard.Hold, "interrupted"):
                g2.run([sys.executable, "-IB", "-c", waiter_code2], timeout=5, allow_cancel=True)
            self.assertEqual(len(spawned2), 1)
            self.assertTrue(guard.wait_group_gone(spawned2[0], time.monotonic() + 2))
            self.assertEqual(lock_file.read_text().strip(), "")
        finally:
            for proc in spawned2:
                if proc.poll() is None:
                    with contextlib.suppress(ProcessLookupError, PermissionError):
                        os.killpg(proc.pid, signal.SIGTERM)
                    proc.wait(timeout=2)
                else:
                    proc.wait(timeout=2)
            lock_file.write_text("")

    def test_resource_guard_fails_closed(self):
        g = guard.Guard(self.home)
        with patch.object(guard, "telemetry", return_value=(2, 0, 20, 0)), self.assertRaises(guard.Hold):
            g.monitor()
        # In-flight pressure=2 tolerates 2 transient samples and holds on the 3rd
        with patch.object(guard, "telemetry", return_value=(2, 0, 20, 0)), \
                patch.object(guard, "competing", return_value=None):
            g.monitor(group=123)
            g.monitor(group=123)
            with self.assertRaises(guard.Hold):
                g.monitor(group=123)
        # Recovery to pressure=1 resets counter; pressure=4 holds immediately
        g2 = guard.Guard(self.home)
        with patch.object(guard, "competing", return_value=None):
            with patch.object(guard, "telemetry", return_value=(2, 0, 20, 0)):
                g2.monitor(group=123)
            with patch.object(guard, "telemetry", return_value=(1, 0, 20, 0)):
                g2.monitor(group=123)
            self.assertEqual(g2.pressure_warn, 0)
            with patch.object(guard, "telemetry", return_value=(4, 0, 20, 0)), self.assertRaises(guard.Hold):
                g2.monitor(group=123)
        with patch.object(guard, "telemetry", return_value=(1, 0, 2, 0)), self.assertRaises(guard.Hold):
            g.monitor()

    def test_symlink_and_in_progress_git_operation_are_held(self):
        (self.repo / ".git/rebase-merge").mkdir()
        with self.assertRaises(guard.Failure):
            self.g.preview([self.repo])
        alias = self.home / "dev/link"
        alias.symlink_to(self.repo)
        with self.assertRaises(guard.Failure):
            self.g.preview([alias])
        self.assertFalse(any(c[0] == "trunk" for c in self.calls))


if __name__ == "__main__":
    unittest.main()
