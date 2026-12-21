"""Regressions for expected command failures in the strict-mode migration."""

import json
import os
from pathlib import Path
import plistlib
import shutil
import signal
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
MEDIA = Path("media-streaming/scripts")
VPN = Path("windscribe-controld")


class TestStrictModeScriptRegressions(unittest.TestCase):
    def setUp(self) -> None:
        self.sandbox = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home = self.sandbox / "home"
        self.home.mkdir()
        self.bin = self.sandbox / "bin"
        self.bin.mkdir()
        self.calls = self.sandbox / "calls"
        self.env = {
            "HOME": str(self.home),
            "PATH": os.pathsep.join((str(self.bin), os.environ["PATH"])),
            "CALLS": str(self.calls),
            "LC_ALL": "C",
        }
        self.script_stdin = ""
        self.expect_status = 0
        self.script_root = ROOT

    def mock(self, name: str, body: str) -> None:
        path = self.bin / name
        path.write_text("#!/bin/bash\n" + body + "\n", encoding="utf-8")
        path.chmod(0o755)

    def run_script(self, path: str | Path, *args: str) -> str:
        result = subprocess.run(
            ["bash", str(self.script_root / path), *args],
            cwd=self.sandbox,
            env=self.env,
            input=self.script_stdin,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=10,
        )
        self.assertEqual(
            result.returncode, self.expect_status, result.stdout + result.stderr
        )
        return result.stdout

    def test_background_sample_reports_failure_but_exits_successfully(self) -> None:
        self.mock("cat", 'printf "reported %s\n" "$1"')
        output = self.run_script("run_bg.sh")
        self.assertEqual(output, "reported out.log\n")

    def test_sync_sample_propagates_sigterm_status(self) -> None:
        self.expect_status = 128 + signal.SIGTERM
        self.run_script("run_sync.sh")

    def test_setup_gdrive_handles_eof_and_preserves_create_failure(self) -> None:
        self.mock("rclone", 'printf "%s\\n" "$*" >> "$CALLS"\nexit 7')
        self.expect_status = 7
        self.run_script(MEDIA / "setup-gdrive.sh")
        self.assertEqual(
            self.calls.read_text().splitlines(),
            ["config create gdrive drive config_is_local false"],
        )

    def test_failed_reconnect_rechecks_drive_and_only_deletes_with_consent(self) -> None:
        self.mock(
            "rclone",
            'printf "%s\\n" "$*" >> "$CALLS"\n'
            'case "$1" in\n'
            'listremotes) echo "gdrive:" ;;\n'
            'about) exit 1 ;;\n'
            'config) [[ "$2" == delete ]] ;;\n'
            '*) exit 99 ;;\n'
            'esac',
        )
        for stdin, deletion in (("", False), ("\ny\n", True)):
            with self.subTest(stdin=stdin):
                self.calls.write_text("")
                self.script_stdin = stdin
                output = self.run_script(MEDIA / "fix-gdrive.sh")
                self.assertIn("Reconnect failed", output)
                expected = ["listremotes", "about gdrive:", "config reconnect gdrive:", "about gdrive:"]
                if deletion:
                    expected.append("config delete gdrive")
                    self.assertIn("Old gdrive remote deleted", output)
                self.assertEqual(self.calls.read_text().splitlines(), expected)

    def media_library_fixture(self, *, webdav_target: bool) -> tuple[Path, Path]:
        script = MEDIA / "setup-media-library.sh"
        (self.sandbox / MEDIA).mkdir(parents=True)
        shutil.copyfile(ROOT / script, self.sandbox / script)
        target = self.sandbox / MEDIA / "start-media-server-fast.sh"
        if webdav_target:
            target.touch()
        self.mock(
            "rclone",
            'printf "%s\\n" "$*" >> "$CALLS"\n'
            'case "$*" in\n'
            'listremotes) echo "gdrive:" ;;\n'
            '"about gdrive:") exit 0 ;;\n'
            '"config"|"mkdir gdrive:Media") exit 1 ;;\n'
            'mkdir*) exit 0 ;;\n'
            '*) exit 99 ;;\n'
            'esac',
        )
        self.mock("ipconfig", "exit 1")
        return script, target

    def test_media_library_continues_after_optional_setup_failures(self) -> None:
        script, target = self.media_library_fixture(webdav_target=True)
        self.script_stdin = "y\n"
        self.script_root = self.sandbox
        output = self.run_script(script)
        calls = self.calls.read_text().splitlines()
        self.assertIn("config", calls)
        self.assertLess(calls.index("mkdir gdrive:Media"), calls.index("mkdir gdrive:Media/4K"))
        self.assertIn("Both Google Drive and OneDrive remotes needed for union", output)
        self.assertIn("Setup Complete", output)
        self.assertIn("http://localhost:8088", output)
        self.assertEqual((self.home / target.name).resolve(strict=True), target)

    def test_media_library_missing_webdav_target_still_fails(self) -> None:
        script, target = self.media_library_fixture(webdav_target=False)
        self.script_stdin = "y\n"
        self.expect_status = 1
        self.script_root = self.sandbox
        output = self.run_script(script)
        self.assertIn(f"Missing: {target}", output)
        self.assertNotIn("Setup Complete", output)
        self.assertFalse((self.home / target.name).is_symlink())

    def test_appstore_watchdog_clears_stale_state_when_process_is_absent(self) -> None:
        self.mock("pgrep", "exit 1")
        state = self.home / "Library/Application Support/appstoreagent-watchdog/paused_since"
        state.parent.mkdir(parents=True)
        state.write_text("123\n")
        output = self.run_script("scripts/appstoreagent-watchdog.sh")
        self.assertIn("not currently running", output)
        self.assertFalse(state.exists())

    def test_appstore_watchdog_survives_process_exiting_before_ps(self) -> None:
        self.mock("pgrep", "echo 123")
        self.mock("ps", "exit 1")
        output = self.run_script("scripts/appstoreagent-watchdog.sh")
        self.assertIn("Could not read CPU usage for pid 123", output)

    def test_network_watch_recovers_with_no_services_or_one_refusing_change(self) -> None:
        self.mock("lsof", "exit 1")
        self.mock("dig", '[[ -f "$CALLS" ]]')
        self.mock("scutil", "exit 0")
        self.mock(
            "sudo",
            'printf "%s\\n" "$*" >> "$CALLS"\n'
            '[[ "$*" != "networksetup -setdnsservers Wi-Fi Empty" ]]',
        )
        # Exit from the shell's second recovery cycle to bound the KeepAlive loop.
        startup = self.sandbox / "mock-sleep"
        startup.write_text(
            'sleep() { if [[ "$1" == 3 && -f "$CALLS" ]]; then exit 23; fi; }\n'
        )
        self.env["BASH_ENV"] = str(startup)
        log = self.home / "Public/Scripts/controld_monitor.log"

        for services in (False, True):
            with self.subTest(services=services):
                self.calls.unlink(missing_ok=True)
                log.unlink(missing_ok=True)
                self.mock(
                    "networksetup",
                    'echo "An asterisk denotes a disabled service"\n'
                    + ('printf "%s\\n" "Wi-Fi" "USB Ethernet"' if services else ":"),
                )
                self.expect_status = 23
                self.run_script("configs/bin/ctrld-network-watch.sh")
                expected = ["dscacheutil -flushcache", "killall -HUP mDNSResponder", "ctrld service restart"]
                if services:
                    expected = [
                        "networksetup -setdnsservers Wi-Fi Empty",
                        "networksetup -setdnsservers USB Ethernet Empty",
                        *expected,
                        "networksetup -setdnsservers Wi-Fi 127.0.0.1",
                        "networksetup -setdnsservers USB Ethernet 127.0.0.1",
                    ]
                else:
                    self.assertIn("No network services found", log.read_text(encoding="utf-8"))
                self.assertEqual(self.calls.read_text().splitlines(), expected)
                self.assertIn("ctrld recovered", log.read_text(encoding="utf-8"))

    def test_report_watchdog_skips_missing_or_malformed_samples_and_keeps_scanning(self) -> None:
        # This watchdog resets PATH. Bash functions mock the two process probes
        # without modifying the script or inspecting any processes on the host.
        startup = self.sandbox / "mock-functions"
        startup.write_text(
            """pgrep() {
    [[ ${*: -1} == ReportCrash ]] || return 1
    printf '%s\\n' 101 102 103 104
}
ps() {
    case "$2:$4" in
        102:etime=*) echo 'bad:59 0.0 501' ;;
        103:etime=*) echo '10:00 0.0 501' ;;
        104:etime=*) echo '10:09 0.0 501' ;;
        *) return 1 ;;
    esac
}
""",
            encoding="utf-8",
        )
        self.env["BASH_ENV"] = str(startup)
        output = self.run_script("scripts/report-daemons-watchdog.sh")
        alerts = [line for line in output.splitlines() if "STUCK_REPORTER" in line]
        self.assertEqual(len(alerts), 1, output)
        self.assertIn("pid=104 elapsed_sec=609", alerts[0])
        self.assertTrue(output.rstrip().endswith("done"), output)

    def test_terminal_doctor_reports_warning_after_failed_system_lookups(self) -> None:
        self.env["USER"] = "fixture-user"
        self.mock("dscl", "exit 1")
        self.mock("ps", "exit 1")
        launcher = """case "$1:${2:-}" in
    --self-test:)
        printf '%s\\n' 'PWD=/fixture/dev/abhimehro' 'PYTHONUNBUFFERED=1' \
            'PAGER=cat' 'stdout-mark' 'bashrc=loaded'
        echo stderr-mark >&2
        ;;
    -c:git*) echo fixture-commit ;;
    -c:*) printf 'M-%s' "${2##* }" ;;
esac"""
        for name in ("agent-bash", "agent-zsh"):
            self.mock(name, launcher)
        self.expect_status = 1
        output = self.run_script("configs/bin/agent-term-doctor", "--json")
        summary = json.loads(output)
        self.assertEqual(summary["status"], "warn")
        self.assertEqual(summary["failures"], 0)
        log = Path(summary["log"]).read_text(encoding="utf-8")
        self.assertIn("could not read login shell", log)
        self.assertIn("parent_comm=unknown", log)

    def _init_hook_repo(self) -> tuple[Path, Path]:
        self.env.update(
            GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_TEMPLATE_DIR=""
        )
        subprocess.run(
            ["git", "init", "-q"],
            cwd=self.sandbox,
            env=self.env,
            check=True,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=10,
        )
        message = self.sandbox / "message"
        staged = self.sandbox / "staged note"
        return message, staged

    def _hook_targets(
        self, message: Path
    ) -> tuple[tuple[str, tuple[str, ...]], ...]:
        return (
            ("scripts/cursor_cloud_agent_commit_msg.sh", (str(message),)),
            ("scripts/cursor_cloud_agent_pre_commit.sh", ()),
        )

    def test_commit_hooks_allow_an_unset_secret_list(self) -> None:
        message, _staged = self._init_hook_repo()
        for hook, args in self._hook_targets(message):
            with self.subTest(hook=hook):
                self.assertEqual(self.run_script(hook, *args), "")

    def test_commit_hooks_allow_text_that_is_not_the_secret(self) -> None:
        message, staged = self._init_hook_repo()
        self.env["CLOUD_AGENT_INJECTED_SECRET_NAMES"] = "FIXTURE_VALUE"
        self.env["FIXTURE_VALUE"] = "placeholder-for-regression-test"
        for file in (message, staged):
            file.write_text("First line\nordinary text\n" + "padding\n" * 12000)
        subprocess.run(
            ["git", "add", "--", staged.name],
            cwd=self.sandbox,
            env=self.env,
            check=True,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=10,
        )
        for hook, args in self._hook_targets(message):
            with self.subTest(hook=hook):
                output = self.run_script(hook, *args)
                self.assertNotIn("placeholder-for-regression-test", output)

    def test_commit_hooks_block_a_synthetic_secret(self) -> None:
        message, staged = self._init_hook_repo()
        value = "placeholder-for-regression-test"
        self.env["CLOUD_AGENT_INJECTED_SECRET_NAMES"] = "FIXTURE_VALUE"
        self.env["FIXTURE_VALUE"] = value
        # A long tail lets an early grep match close the pipeline before the
        # upstream process finishes writing. The hook still has to block.
        for file in (message, staged):
            file.write_text("First line\n" + value + "\n" + "padding\n" * 12000)
        subprocess.run(
            ["git", "add", "--", staged.name],
            cwd=self.sandbox,
            env=self.env,
            check=True,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=10,
        )
        self.expect_status = 1
        for hook, args in self._hook_targets(message):
            with self.subTest(hook=hook):
                output = self.run_script(hook, *args)
                self.assertNotIn(value, output)
                self.assertIn("COMMIT BLOCKED", output)
                self.assertIn("FIXTURE_VALUE", output)
                self.assertIn("Line:    2", output)

    def test_hermes_status_survives_launchctl_output_without_status_keys(self) -> None:
        self.mock("launchctl", 'echo "no status keys"')
        output = self.run_script("raycast-scripts/hermes-status.sh")
        self.assertIn("process: not running", output)

    def test_ipv6_status_completes_with_no_network_services(self) -> None:
        self.env["TMPDIR"] = str(self.sandbox)
        self.mock(
            "networksetup",
            'if [[ "$*" == -listallnetworkservices ]]; then\n'
            '  echo "An asterisk denotes a disabled service"\n'
            'else\n'
            '  printf "%s\\n" "$*" >> "$CALLS"\n'
            '  exit 99\n'
            'fi',
        )
        self.mock("ifconfig", "exit 1")
        output = self.run_script("scripts/macos/ipv6-manager.sh", "status")
        self.assertIn("Current IPv6 configuration:", output)
        self.assertIn("No global IPv6 addresses found", output)
        self.assertFalse(self.calls.exists(), "An empty service list triggered a query")

    def test_arcade_burst_monitor_records_burst_when_process_lookups_fail(self) -> None:
        script = Path("scripts/arcade-burst-monitor.sh")
        source = (ROOT / script).read_text(encoding="utf-8")
        self.script_root = self.sandbox
        target = self.sandbox / script
        target.parent.mkdir()
        target.write_text(
            source.replace('LOG_BIN="/usr/bin/log"', 'LOG_BIN="$MOCK_BIN/unified-log"'),
            encoding="utf-8",
        )
        self.env.update(MOCK_BIN=str(self.bin), TMPDIR=str(self.sandbox))
        self.mock("unified-log", 'printf "Calling launch handler (%s)\\n" {1..60}')
        self.mock("date", 'if [[ "$1" == +%s ]]; then echo 3600; else echo now; fi')
        self.mock(
            "pgrep", '[[ "${*: -1}" == appstoreagent ]] || exit 1\nprintf "%s\\n" 123 456'
        )
        self.mock("ps", 'printf "%s\\n" "$*" >> "$CALLS"; exit 1')
        output = self.run_script(script)
        self.assertIn("BURST START", output)
        self.assertIn("dasd n/a | appstoreagent n/a", output)
        self.assertEqual(self.calls.read_text().splitlines(), ["-p 123 -o %cpu="])
        state = self.home / "Library/Application Support/arcade-burst-monitor"
        self.assertEqual((state / "last_check").read_text().strip(), "3600")

    def test_surgical_cleanup_previews_each_item_and_cancels_on_eof(self) -> None:
        junk = [self.home / name for name in ("first.log", "second.log")]
        for path in junk:
            path.touch()
        output = self.run_script("scripts/macos/SURGICAL_CLEANUP.sh")
        for path in junk:
            self.assertIn(str(path), output)
            self.assertTrue(path.is_file())
        self.assertIn("Cleanup cancelled.", output)
        self.assertFalse((self.home / "Desktop").exists())

    def test_surgical_cleanup_counts_removals_and_warns_about_leftovers(self) -> None:
        removable = self.home / "deleted.log"
        leftover = self.home / "leftover.log"
        for path in (removable, leftover):
            path.touch()
        self.mock(
            "rm", '[[ "${*: -1}" != "$HOME/leftover.log" ]] || exit 1\n'
            'exec /bin/rm "$@"',
        )
        self.script_stdin = "y\n"
        output = self.run_script("scripts/macos/SURGICAL_CLEANUP.sh")
        self.assertIn("Removing: deleted.log", output)
        self.assertFalse(removable.exists())
        self.assertTrue(leftover.exists())
        self.assertIn("Some junk items may remain", output)
        self.assertNotIn("All junk successfully removed!", output)

    def test_vpn_setup_detects_an_early_tunnel_in_long_ifconfig_output(self) -> None:
        # More than a pipe buffer: an early-exiting reader can kill the producer.
        self.mock(
            "ifconfig",
            'printf "%s\\n" "utun0: flags=1" "    inet 192.0.2.10"\n'
            'printf "%s\\n" "en0: flags=1"\n'
            'printf "    inet6 2001:db8::%s\\n" {1..12000}',
        )
        self.mock("sudo", 'printf "%s\\n" "$*" >> "$CALLS"')
        self.mock("dig", "exit 0")
        self.mock("scutil", 'printf "%s\\n" "resolver #1" "  nameserver[0] : 127.0.0.1"')
        output = self.run_script(VPN / "windscribe-controld-setup.sh")
        self.assertIn("SUCCESS!", output)
        self.assertIn(
            "networksetup -setdnsservers Wi-Fi 127.0.0.1", self.calls.read_text().splitlines()
        )

    def test_vpn_setup_reports_missing_primary_nameserver(self) -> None:
        self.mock("ifconfig", 'printf "%s\\n" "utun0: flags=1" "    inet 192.0.2.10"')
        self.mock("sudo", "exit 0")
        self.mock("scutil", 'echo "resolver #1"')
        self.mock("dig", 'echo "unexpected dig" >> "$CALLS"; exit 99')
        self.expect_status = 1
        output = self.run_script(VPN / "windscribe-controld-setup.sh")
        self.assertIn("System is NOT using Control D", output)
        self.assertIn("Setup verification failed", output)
        self.assertFalse(self.calls.exists())

    def test_vpn_diagnostic_finishes_when_lookups_fail_or_fields_are_missing(self) -> None:
        self.mock("pgrep", "exit 0")
        self.mock("dig", "exit 1")
        self.mock("ifconfig", 'printf "%s\\n" "utun0: flags=1" "    inet 192.0.2.10"')
        for curl_body, location in (
            ("exit 1", "Could not check location"),
            ("""echo '{"city": "Fixture City"}'""", "VPN location: Fixture City"),
        ):
            with self.subTest(location=location):
                self.mock("curl", curl_body)
                output = self.run_script(VPN / "test-vpn-integration.sh")
                self.assertIn("VPN interface: CONNECTED", output)
                self.assertIn("Normal DNS: FAILED", output)
                self.assertIn(location, output)
                self.assertIn("Integration Test Summary:", output)

    def test_vpn_verification_reports_lookup_errors_and_still_detects_tunnel(self) -> None:
        self.mock("pgrep", "exit 0")
        self.mock("sudo", 'echo "ctrld 123 user 4u IPv4 0 0t0 TCP *:53 (LISTEN)"')
        self.mock("scutil", "exit 1")
        self.mock("dig", '[[ "$1" == google.com ]] || exit 1\necho 192.0.2.20')
        self.mock(
            "ifconfig", 'echo "utun0: flags=1"\nprintf "en%s: flags=1\\n" {1..12000}'
        )
        output = self.run_script(VPN / "verify-integration.sh")
        self.assertIn("System DNS not configured for Control D", output)
        self.assertIn("Normal sites resolve correctly", output)
        self.assertIn("VPN tunnel interface detected", output)
        self.assertIn("Verification Complete", output)

    def screen_capture_fixture(self) -> Path:
        script = Path("maintenance/bin/screencapture_nag_remover.sh")
        source = (ROOT / script).read_text(encoding="utf-8")
        self.script_root = self.sandbox
        target = self.sandbox / script
        target.parent.mkdir(parents=True)
        # Redirect hardcoded macOS tools in the disposable copy before execution.
        for tool in (
            "/bin/date", "/bin/launchctl", "/usr/bin/sw_vers", "/usr/bin/defaults",
            "/usr/bin/killall", "/usr/bin/mdfind", "/usr/bin/open", "/usr/bin/sqlite3",
        ):
            name = Path(tool).name
            source = source.replace(tool, f'"$MOCK_BIN/{name}"')
            self.mock(name, "exit 99")
        target.write_text(source, encoding="utf-8")
        self.env["MOCK_BIN"] = str(self.bin)
        self.mock("date", 'echo "2126-01-01 00:00:00 +0000"')
        self.mock("sw_vers", 'echo "15.1"')
        return script

    def test_screen_capture_add_keeps_write_status_when_daemons_are_missing(self) -> None:
        script = self.screen_capture_fixture()
        plist_dir = self.home / "Library/Group Containers/group.com.apple.replayd"
        plist_dir.mkdir(parents=True)
        self.mock("mdfind", "exit 1")
        self.mock("killall", 'printf "bounce:%s\\n" "$*" >> "$CALLS"; exit 1')
        for write_status in (0, 7):
            with self.subTest(write_status=write_status):
                self.calls.unlink(missing_ok=True)
                self.mock(
                    "defaults",
                    f'printf "write:%s:%s:%s\\n" "$1" "$3" "$4" >> "$CALLS"\n'
                    f"exit {write_status}",
                )
                self.expect_status = write_status
                self.run_script(script, "--add", "test.example.app")
                expected = ["write:write:test.example.app:-dict"]
                if write_status == 0:
                    expected += ["bounce:-HUP replayd", "bounce:-u  cfprefsd"]
                self.assertEqual(self.calls.read_text().splitlines(), expected)

    def test_screen_capture_install_rejects_missing_or_invalid_access_count(self) -> None:
        script = self.screen_capture_fixture()
        agent = self.home / "Library/LaunchAgents/screencapture-nag-remover.plist"
        agent.parent.mkdir(parents=True)
        self.mock("sleep", "exit 0")
        self.mock("open", 'printf "opened settings\\n" >> "$CALLS"')
        self.mock(
            "launchctl", 'printf "%s\\n" "$1" >> "$CALLS"\n'
            'if [[ "$1" == bootout ]]; then exit 3; fi',
        )
        for query in ("exit 0", "echo bad", "echo 00", "echo 1; exit 1"):
            with self.subTest(query=query):
                self.calls.unlink(missing_ok=True)
                self.mock("sqlite3", query)
                self.expect_status = 1
                self.run_script(script, "--install")
                self.assertFalse(agent.exists())
                self.assertEqual(self.calls.read_text().splitlines(), ["bootout", "opened settings"])

        self.calls.unlink()
        self.mock("sqlite3", "echo 1")
        self.expect_status = 0
        self.assertIn("installed screencapture-nag-remover LaunchAgent", self.run_script(script, "--install"))
        self.assertEqual(self.calls.read_text().splitlines(), ["bootout", "bootstrap"])
        self.assertEqual(plistlib.loads(agent.read_bytes())["Label"], "screencapture-nag-remover.agent")
        self.assertEqual(agent.stat().st_mode & 0o777, 0o644)


if __name__ == "__main__":
    unittest.main()
