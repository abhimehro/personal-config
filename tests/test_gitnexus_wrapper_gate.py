"""Exercise the scheduled wrapper against a private HOME. No live SSH or GitNexus."""

import json
import socket
import subprocess
import tempfile
import unittest
from pathlib import Path

WRAPPER = Path(__file__).resolve().parents[1] / "maintenance/bin/gitnexus_auto_sync_once.sh"
# BASH_ENV supplies functions even though the launchd wrapper resets PATH.
# Refuse every transport; record attempts, not just successful connections.
STUBS = r"""
date() {
    case "$1" in
        +%H%M) echo "$SLOT";;
        +%Y%m%d) echo 20261204;;
        *) command date "$@";;
    esac
}
timeout() {
    printf '%s\n' "$*" >> "$TRACE"
    shift
    case "$1" in
        env) return 0;;  # synthetic ssh-add -l
        ssh) if [[ $WATCHER_ACTIVE == 1 ]]; then echo "You've successfully authenticated"; return 1; fi
             printf '%s\n' "Permission denied (publickey)." >&2; return 255;;
        *) return 99;;
    esac
}
ssh() { echo unexpected-ssh >> "$TRACE"; return 99; }
ssh-add() { echo unexpected-list >> "$TRACE"; return 99; }
"""

class DailyGateTest(unittest.TestCase):
    def run_case(self, slot, outcome, *, active=False, timeout=None, expected_rc=0):
        with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
            home = Path(tmp)
            watch = home / ".gitnexus/watch"
            watch.mkdir(parents=True)
            ledger = watch / "auto-sync-runs-20261204.json"
            initial = json.dumps([{"outcome": outcome}])
            ledger.write_text(initial)
            stub = home / "stubs"
            stub.write_text(STUBS)
            trace = home / "trace"
            trace.touch()
            sock = home / ".ssh/1password-agent.sock"
            sock.parent.mkdir()
            cli = "/usr/bin/false"
            if active:
                (watch.parent / "watch_config.yml").write_text(
                    "max_concurrency: 1\nsync_interval_minutes: 35791\n"
                )
                root = home / "dev/.gitnexus-auto-sync/github.com/abhimehro"
                for name in ("personal-config", "ctrld-sync", "Seatek_Analysis"):
                    repo = root / name
                    repo.mkdir(parents=True)
                    (repo / ".gitnexusrc").write_text('{"embeddings":true}')
                fake_cli = home / "fake-gitnexus"
                fake_cli.write_text('#!/bin/sh\necho "cli $*" >> "$TRACE"\n'
                                    '[ "$*" = "auto-sync status" ] || exit 99\necho state=running\n')
                fake_cli.chmod(0o700)
                cli = str(fake_cli)
                repair = home / "Library/Maintenance/bin/gitnexus_clone_repair.sh"
                repair.parent.mkdir(parents=True)
                repair.write_text('#!/bin/sh\necho repair >> "$TRACE"\n')
                repair.chmod(0o700)
            with socket.socket(socket.AF_UNIX) as dummy:
                dummy.bind(str(sock))  # passes -S; no listening agent exists
                result = subprocess.run(
                    ["/bin/bash", str(WRAPPER)],
                    env={
                        "HOME": tmp, "SLOT": slot, "TRACE": str(trace),
                        "BASH_ENV": str(stub), "GITNEXUS_BIN": cli,
                        "WATCHER_ACTIVE": str(int(active)),
                        **({"GITNEXUS_SSH_PROBE_TIMEOUT": timeout} if timeout is not None else {}),
                        "GITNEXUS_AUTO_SYNC_SSH_WAIT_SECONDS": "0",
                    },
                    capture_output=True, text=True, timeout=10, check=False,
                )
            self.assertEqual(result.returncode, expected_rc, result.stdout + result.stderr)
            return result.stdout, trace.read_text().splitlines(), ledger.read_text() == initial, str(sock)

    def test_satisfied_day_never_probes(self):
        for slot in ("1230", "1400", "1600", "1607"):
            with self.subTest(slot=slot):
                out, calls, unchanged, _ = self.run_case(slot, "cycle-complete")
                self.assertEqual(calls, [], "a satisfied day reached the SSH path")
                self.assertIn("already completed today", out)
                self.assertIn("wrapper_exit=0", out)
                self.assertTrue(unchanged)

    def test_unsatisfied_retries_use_the_listed_agent(self):
        for slot, override in (("1400", None), ("1600", "75")):
            with self.subTest(slot=slot):
                out, calls, _, sock = self.run_case(slot, "ssh-unavailable-skip", timeout=override)
                self.assertEqual(len(calls), 2, calls)
                self.assertEqual(calls[0], f"5 env SSH_AUTH_SOCK={sock} ssh-add -l")
                self.assertEqual(calls[1].count("IdentityAgent="), 1)
                self.assertIn(f"IdentityAgent={sock} ", calls[1])
                self.assertTrue(calls[1].startswith(f"{override or 60} ssh "), calls[1])
                self.assertIn("ConnectTimeout=5", calls[1])
                self.assertIn("BatchMode=yes", calls[1])
                self.assertIn(" -S none ", calls[1])
                self.assertIn("SKIPPED: SSH authentication", out)
                self.assertNotIn("Wake-triggered start", out)

    def test_active_watcher_never_repairs(self):
        out, calls, _, _ = self.run_case("1230", "cycle-failed", active=True, expected_rc=1)
        self.assertIn("cli auto-sync status", calls)
        self.assertIn("watcher already running", out)
        self.assertNotIn("repair", calls)
        self.assertNotIn("cli auto-sync stop", calls)

    def test_rejects_unbounded_probe_timeouts(self):
        for invalid in ("0", "121", "1h"):
            with self.subTest(invalid=invalid):
                out, calls, _, _ = self.run_case("1400", "cycle-failed", timeout=invalid, expected_rc=64)
                self.assertIn("GITNEXUS_SSH_PROBE_TIMEOUT", out)
                self.assertFalse(calls)


if __name__ == "__main__":
    unittest.main()
