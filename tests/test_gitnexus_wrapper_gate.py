"""Exercise the daily gate with a private HOME. Never contact SSH or GitNexus."""

import datetime as dt
import importlib.util
import json
import os
import socket
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

BIN = Path(__file__).resolve().parents[1] / "maintenance/bin"
WRAPPER = BIN / "gitnexus_auto_sync_once.sh"
SPEC = importlib.util.spec_from_file_location("repo_guard", BIN / "repo_maintenance_guard.py")
guard = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(guard)


class DailyGateTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir="/tmp")
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name).resolve()
        self.g = guard.Guard(home)
        self.g.monitor = Mock()
        self.events = []
        self.g.log = self.events.append
        self.watch = home / ".gitnexus/watch"
        self.watch.mkdir(parents=True)
        self.socket = self.g.socket
        self.socket.parent.mkdir()
        dummy = socket.socket(socket.AF_UNIX)
        self.addCleanup(dummy.close)
        dummy.bind(str(self.socket))  # passes is_socket; no listening agent
        self.calls = []
        self.g.run = self.tool
        self.active = False
        self.ssh_ready = False
        self.config = self.watch.parent / "watch_config.yml"
        self.config.write_text(
            "max_concurrency: 1\nsync_interval_minutes: 35791\nrepo_git_timeout: 1m\n"
            "analyze_timeout: 30m\nanalyze_failure_threshold: 3\nprojects:\n"
            + "".join(
                f"  - local_path: {home}/dev/.gitnexus-auto-sync\n"
                f"    branches: [{branch}]\n    overwrite_local_changes: false\n"
                f"    remote_urls:\n      - git@github.com:abhimehro/{name}.git\n"
                for name, branch in guard.MIRRORS.items()
            )
        )
        self.ledger = self.watch / "auto-sync-runs-20261204.json"
        self.g.index = Mock()
        self.g.update = Mock()

    def tool(self, args, **kw):
        self.calls.append((args, kw))
        if args == [str(self.g.cli), "--version"]:
            return guard.RC
        if args == [str(self.g.cli), "auto-sync", "status"]:
            return "state=running pid=42" if self.active else "state=stopped"
        if args == ["/usr/bin/ssh-add", "-l"]:
            return "synthetic identity"
        if args[0] == "/usr/bin/ssh":
            return "You've successfully authenticated" if self.ssh_ready else "private rejected banner"
        self.fail(f"unexpected subprocess: {args[0]}")

    def run_case(self, slot, *, manual=False):
        at = dt.datetime(2026, 12, 4, int(slot[:2]), int(slot[2:]), tzinfo=dt.UTC)
        with patch.object(guard, "now", return_value=at), self.g.locked():
            self.g.sync(manual)

    def test_satisfied_day_never_probes(self):
        original = '[{"outcome":"cycle-complete"}]'
        self.ledger.write_text(original)
        for slot in ("1230", "1400", "1600", "1607"):
            with self.subTest(slot=slot):
                self.run_case(slot)
                self.assertEqual(self.calls, [])
                self.g.monitor.assert_not_called()
                self.assertIn("already completed today", self.events[-1])
                self.assertEqual(self.ledger.read_text(), original)

    def test_real_wrapper_respects_ledger_before_any_tool(self):
        # A completed day must be an immediate no-op even if the CLI is absent.
        ledger = self.watch / f"auto-sync-runs-{guard.now():%Y%m%d}.json"
        ledger.write_text('[{"outcome":"cycle-complete"}]')
        out = subprocess.run(
            ["/bin/bash", str(WRAPPER)], env={"HOME": str(self.g.home), "PATH": "/usr/bin:/bin"},
            cwd=self.g.home, capture_output=True, text=True, timeout=8, check=False,
        )
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("already completed today", out.stdout)
        self.assertIn("wrapper_exit=0", out.stdout)

    def test_unsatisfied_retries_use_the_listed_agent(self):
        for slot, override in (("1400", "60"), ("1600", "75")):
            with self.subTest(slot=slot), patch.dict(os.environ, {"GITNEXUS_SSH_PROBE_TIMEOUT": override}):
                self.calls.clear()
                with self.assertRaises(guard.Hold):
                    self.run_case(slot)
                self.assertEqual(self.g.env["SSH_AUTH_SOCK"], str(self.socket))
                self.assertEqual(self.calls[-2], (["/usr/bin/ssh-add", "-l"], {"timeout": 5}))
                args, options = self.calls[-1]
                self.assertEqual(options["timeout"], int(override))
                self.assertEqual(args.count(f"IdentityAgent={self.socket}"), 1)
                self.assertIn("BatchMode=yes", args)
                self.assertIn("ConnectTimeout=5", args)
                self.assertIn("StrictHostKeyChecking=yes", args)
                self.assertEqual(args[args.index("-S") + 1], "none")
                self.assertEqual(json.loads(self.ledger.read_text())[-1]["outcome"], "ssh-unavailable-skip")
                self.assertNotIn("private rejected banner", str(self.events) + self.ledger.read_text())
                self.g.update.assert_not_called()

    def test_active_watcher_never_repairs(self):
        self.active = True
        with self.assertRaisesRegex(guard.Hold, "watcher already running"):
            self.run_case("1230")
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(self.calls[-1][0][1:], ["auto-sync", "status"])
        self.g.update.assert_not_called()
        self.g.index.assert_not_called()

    def test_rejects_unbounded_probe_timeouts(self):
        for invalid in ("0", "121", "1h", "-4", "3.5"):
            with self.subTest(invalid=invalid), patch.dict(os.environ, {"GITNEXUS_SSH_PROBE_TIMEOUT": invalid}):
                with self.assertRaisesRegex(guard.Failure, "GITNEXUS_SSH_PROBE_TIMEOUT"):
                    self.run_case("1400", manual=True)
                self.assertFalse(any(args[0].endswith(("ssh", "ssh-add")) for args, _ in self.calls))

    def test_exact_nine_mirrors_advance_once_without_a_watcher(self):
        self.ssh_ready = True
        self.run_case("1230")
        self.run_case("1400")
        self.assertEqual(self.g.update.call_count, 9)
        self.assertEqual(self.g.index.call_count, 9)
        self.assertIn(f"IdentityAgent={self.socket}", self.g.env["GIT_SSH_COMMAND"])
        self.assertNotIn("repoprompt-ce", str(self.g.update.call_args_list))
        self.assertEqual(json.loads(self.ledger.read_text())[0]["outcome"], "cycle-complete")
        self.assertFalse(any("start" in args for args, _ in self.calls))

    def test_retry_cap_and_partial_result_cannot_mark_complete(self):
        self.ssh_ready = True
        self.g.update.side_effect = [guard.Failure("dirty")] + [None] * 8
        with self.assertRaisesRegex(guard.Failure, "incomplete batch"):
            self.run_case("1230")
        self.assertEqual(self.g.index.call_count, 8)
        self.assertEqual(json.loads(self.ledger.read_text())[0]["outcome"], "cycle-failed")
        self.ledger.write_text(json.dumps([{"outcome": "cycle-failed"}] * 3))
        self.calls.clear()
        with self.assertRaisesRegex(guard.Hold, "daily retry limit"):
            self.run_case("1600")
        self.assertFalse(self.calls)

    def test_invalid_policy_never_contacts_github(self):
        original = self.config.read_text()
        for old, new in (("concurrency: 1", "concurrency: 2"), ("false", "true"),
                         ("personal-config.git", "repoprompt-ce.git"),
                         ("[master]", "[main]"), ("30m", "24h")):
            with self.subTest(change=new):
                self.config.write_text(original.replace(old, new))
                with self.assertRaises(guard.Hold):
                    self.run_case("1230", manual=True)
                self.assertFalse(self.calls)

    def test_corrupt_ledger_preserved(self):
        self.ledger.write_text("[bad-json")
        with self.assertRaises(guard.Failure):
            self.run_case("1400")
        self.assertEqual(self.ledger.read_text(), "[bad-json")
        self.assertFalse(self.calls)

    def test_preflight_hold_records_held_and_does_not_exhaust_failure_cap(self):
        self.g.monitor.side_effect = guard.Hold("load per core=1.50")
        for slot in ("1230", "1400", "1600"):
            with self.assertRaises(guard.Hold):
                self.run_case(slot)
        entries = json.loads(self.ledger.read_text())
        self.assertEqual([e["outcome"] for e in entries], ["held", "held", "held"])
        self.assertIn("load per core=1.50", entries[0]["detail"])
        # Still eligible for retry since 3 transient holds != 3 failures
        self.g.monitor.side_effect = None
        self.ssh_ready = True
        self.run_case("1604")
        entries = json.loads(self.ledger.read_text())
        self.assertEqual(entries[-1]["outcome"], "cycle-complete")

    def test_wake_window_accepts_scheduled_slots_and_skips_delayed_starts(self):
        self.ssh_ready = True
        for slot in ("1230", "1234", "1400", "1404", "1600", "1604"):
            with self.subTest(allowed=slot):
                self.ledger.unlink(missing_ok=True)
                self.calls.clear()
                self.g.update.reset_mock()
                self.g.index.reset_mock()
                self.run_case(slot)
                self.assertEqual(self.g.update.call_count, 9)
        for delayed in ("0900", "1229", "1235", "1359", "1405", "1559", "1605", "1800"):
            with self.subTest(delayed=delayed):
                self.ledger.unlink(missing_ok=True)
                self.calls.clear()
                self.g.monitor.reset_mock()
                self.g.update.reset_mock()
                self.run_case(delayed)
                self.assertEqual(self.calls, [])
                self.g.monitor.assert_not_called()
                self.g.update.assert_not_called()
                entry = json.loads(self.ledger.read_text())[-1]
                self.assertEqual(entry["outcome"], "wake-guard-skip")
        # Delayed skips do not consume the 3-failure retry cap
        self.ledger.write_text(json.dumps([{"outcome": "wake-guard-skip"}] * 6))
        self.calls.clear()
        self.run_case("1400")
        self.assertEqual(self.g.update.call_count, 9)
        # --manual bypasses the wake window
        self.calls.clear()
        self.g.update.reset_mock()
        self.run_case("1800", manual=True)
        self.assertEqual(self.g.update.call_count, 9)

    def test_mid_probe_hold_is_not_misclassified_as_ssh_unavailable(self):
        def hold_during_ssh(args, **kw):
            if args[0] == "/usr/bin/ssh":
                raise guard.Hold("competing trunk process detected (pgid=99)")
            return self.tool(args, **kw)
        self.g.run = hold_during_ssh
        with self.assertRaises(guard.Hold):
            self.run_case("1400")
        entry = json.loads(self.ledger.read_text())[-1]
        self.assertEqual(entry["outcome"], "held")
        self.assertNotIn("ssh", entry["outcome"])

    def test_ledger_temp_file_cleaned_on_replace_error(self):
        self.ssh_ready = True
        with patch.object(guard.os, "replace", side_effect=OSError("disk full")), \
                self.assertRaises(OSError):
            self.run_case("1230")
        leftovers = [p for p in self.watch.iterdir() if p.name.startswith("tmp")]
        self.assertEqual(leftovers, [])


if __name__ == "__main__":
    unittest.main()
