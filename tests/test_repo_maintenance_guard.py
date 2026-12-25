"""Guard regression tests. No network, personal checkout, or real analyzer."""

import importlib.util
import json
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
        uref = next(c for c in self.calls if "update-ref" in c)
        self.assertEqual(uref[-3:], ["refs/heads/main", TIP, HEAD])
        rt = next(c for c in self.calls if "read-tree" in c)
        self.assertEqual(rt[-4:], ["-m", "-u", HEAD, TIP])
        self.assertFalse(any(set(c) & {"checkout", "reset", "clean", "push", "--force"} for c in self.calls))

    def test_update_refuses_ignored_overwrite_and_repairs_stranded_gitnexusrc(self):
        mirror = self.mirror()
        def collides(args, **kw):
            if "diff-tree" in args:
                return "local.env\0"
            if "--ignored" in args:
                return "local.env\0"
            return self.fake(args, **kw)
        self.g.run = collides
        with self.assertRaisesRegex(guard.Failure, "ignored"):
            self.g.update(mirror, "main")
        self.assertFalse(any("update-ref" in c or "read-tree" in c for c in self.calls))

        # Stranded untracked .gitnexusrc tracked by origin/main moves to .git/stranded/
        self.calls.clear()
        self.g.watcher_stopped = True
        def stranded(args, **kw):
            if "status" in args and ".gitnexusrc" in args:
                return "?? .gitnexusrc"
            if "ls-tree" in args:
                return ".gitnexusrc"
            return self.fake(args, **kw)
        self.g.run = stranded
        self.g.update(mirror, "main")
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
            ("gitnexus-safe check", None),
            ("gitnexus analyze --help", None),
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

        # Mid-flight deadline expiration leaves proc.pid in writer.lock and skips stop_group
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
        with g2.locked(), patch.object(guard, "stop_group") as stop_mock:
            with self.assertRaises(guard.BatchTimeout):
                g2.run([sys.executable, "-IB", "-c", "import time; time.sleep(0.2)"], timeout=5)
            stop_mock.assert_not_called()
        self.assertTrue(proc_pid_seen)
        self.assertEqual(lock_file.read_text().strip(), str(proc_pid_seen[0]))
        time.sleep(0.3)
        lock_file.write_text("")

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
