"""Exercise the Bash strict-mode check against a disposable Git index."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

import yaml


ROOT = Path(__file__).resolve().parents[1]
CHECKER = Path("tests/test_bash_strict_mode.sh")
EXCEPTIONS = Path("tests/bash_strict_mode_exceptions.txt")
BASH = "#!/bin/bash\n"
STRICT = BASH + "set -euo pipefail\n"


class TestBashStrictMode(unittest.TestCase):
    def setUp(self) -> None:
        self.repo = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        # Keep the fixture independent of a caller's Git repo, hooks and shell setup.
        self.env = {
            "PATH": os.environ["PATH"],
            "HOME": str(self.repo),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_TEMPLATE_DIR": "",
            "LC_ALL": "C",
        }
        self.run_command("git", "init", "-q", check=True)
        (self.repo / CHECKER.parent).mkdir()
        shutil.copyfile(ROOT / CHECKER, self.repo / CHECKER)
        self.write(EXCEPTIONS, "# path<TAB>reason\n", tracked=False)
        self.write("strict-baseline", STRICT)

    def run_command(
        self, *args: str, check: bool = False
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            args, cwd=self.repo, env=self.env, stdin=subprocess.DEVNULL,
            capture_output=True, text=True, timeout=10, check=check,
        )

    def write(self, path: str | Path, contents: str, *, tracked: bool = True) -> None:
        file = self.repo / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(contents.encode("utf-8"))
        if tracked:
            self.run_command("git", "add", "--", str(path), check=True)

    def assert_check(self, exit_code: int, *messages: str) -> str:
        result = self.run_command("bash", str(CHECKER))
        self.assertEqual(result.returncode, exit_code, result.stdout + result.stderr)
        for message in messages:
            self.assertIn(message, result.stdout)
        self.assertEqual(result.stderr, "")
        return result.stdout

    def test_scan_uses_git_and_shebang_not_extension_or_executable_bit(self) -> None:
        self.write("bin/needs strict mode", "#!/usr/bin/env bash\n")
        self.write("env-s", "#!/usr/bin/env -S bash -x\n")
        self.write("not-bash.sh", "#!/bin/sh\n")
        self.write("zsh-script", "#!/bin/zsh\n")
        self.write("late-shebang", "# header\n" + BASH)
        self.write("untracked", BASH, tracked=False)
        self.write("deleted", BASH)
        (self.repo / "deleted").unlink()

        output = self.assert_check(
            1, "scanned 3 bash scripts", "missing strict mode: bin/needs strict mode",
            "missing strict mode: env-s", "2 failing check(s)",
        )
        self.assertNotIn("missing strict mode: deleted", output)

    def test_exclusions_match_components_and_specific_vendor_or_sourced_paths(self) -> None:
        for path in (
            "nested/lib/helper", "libs/helper", "archive/helper", "nested/archived/helper",
            "configs/.config/mole/helper", "nested/mole.vendor/helper",
            "configs/op/plugins.sh", "github-copilot.sh",
        ):
            self.write(path, BASH)
        self.write("library/helper", BASH)
        self.write("configs/op/plugins-local.sh", BASH)
        self.assert_check(
            1, "scanned 3 bash scripts", "missing strict mode: library/helper",
            "missing strict mode: configs/op/plugins-local.sh", "2 failing check(s)",
        )

    def test_preamble_limits_and_option_changes(self) -> None:
        self.write("line-80", BASH + "\n" * 78 + "set -euo pipefail")
        self.write("line-81", BASH + "\n" * 79 + "set -euo pipefail\n")
        self.write("crlf", BASH.replace("\n", "\r\n") + "\tset -euo pipefail # note\r\n")
        self.write("before-function", STRICT + "function work {\n set +u\n}\n")
        self.write("after-function", BASH + "function work { :; }\nset -euo pipefail\n")
        self.write("disabled-nounset", STRICT + "set +u\n")
        self.write("disabled-pipefail", STRICT + "set +o pipefail\n")
        self.write("restored-flags", STRICT + "set +uo pipefail\nset -u -o pipefail\n")
        self.write("operand-flags", BASH + "set -- -euo pipefail\n")

        self.assert_check(
            1, "missing strict mode: line-81", "missing strict mode: after-function",
            "missing strict mode: disabled-nounset", "missing strict mode: disabled-pipefail",
            "missing strict mode: operand-flags", "5 failing check(s)",
        )

    def test_valid_exception_skips_only_the_named_script(self) -> None:
        self.write("legacy helper", BASH)
        self.write(EXCEPTIONS, "# comment\r\n\r\nlegacy helper\tLegacy exit status")
        self.assert_check(0, "scanned 1 bash scripts", "PASS: bash strict mode")
        self.write("other/legacy helper", BASH)
        self.assert_check(1, "missing strict mode: other/legacy helper", "1 failing check(s)")

    def test_invalid_exception_records_fail_with_actionable_diagnostics(self) -> None:
        self.write("legacy", BASH)
        self.write("archive/retired", BASH)
        self.write("posix.sh", "#!/bin/sh\n")
        self.write("now-strict", STRICT)
        self.write(
            EXCEPTIONS,
            "legacy\tLegacy exit status\nlegacy\tDuplicate\n"
            "no-delimiter\nno-reason\t\nmissing\tGone\n"
            "archive/retired\tRetired\nposix.sh\tPOSIX\nnow-strict\tStale\n",
        )
        self.assert_check(
            1, "duplicate exception: legacy",
            "exception needs a tab and a reason: no-delimiter",
            "exception needs a tab and a reason: no-reason",
            "exception path is missing: missing",
            "exception is out of scope (exclude it in the checker instead): archive/retired",
            "exception is not a bash script: posix.sh",
            "exception already has strict mode; remove it: now-strict",
            "7 failing check(s)",
        )

    def test_missing_exception_file_fails(self) -> None:
        (self.repo / EXCEPTIONS).unlink()
        self.assert_check(1, f"missing {self.repo / EXCEPTIONS}")

    def test_nested_blocks_do_not_enable_strict_mode(self) -> None:
        nested = (
            "for item in sample; do\n"
            "  if false; then\n"
            "    :\n"
            "  fi\n"
            "  set -euo pipefail\n"
            "done\n"
        )
        self.write("only-in-loop", BASH + nested)
        self.write("after-loop", BASH + nested + "set -euo pipefail\n")
        self.assert_check(1, "missing strict mode: only-in-loop", "1 failing check(s)")

    def test_line_continuations_respect_the_physical_line_limit(self) -> None:
        continued_set = "set -eu " + "\\" + "\n  -o pipefail\n"
        self.write("completed-on-line-80", BASH + "\n" * 77 + continued_set)
        self.write("completed-on-line-81", BASH + "\n" * 78 + continued_set)
        self.assert_check(
            1, "missing strict mode: completed-on-line-81", "1 failing check(s)"
        )

    def test_scanning_does_not_execute_tracked_script_contents(self) -> None:
        self.write("side-effect", STRICT + "printf ran > checker-ran-script\n")
        self.assert_check(0, "scanned 2 bash scripts", "PASS: bash strict mode")
        self.assertFalse((self.repo / "checker-ran-script").exists())

    def test_empty_scan_fails_instead_of_passing_vacuously(self) -> None:
        (self.repo / "strict-baseline").unlink()
        self.assert_check(1, "scanned zero bash scripts")


class TestBashStrictModeWorkflow(unittest.TestCase):
    def test_pull_request_paths_include_extensionless_entrypoints(self) -> None:
        path = ROOT / ".github/workflows/code-quality.yml"
        workflow = yaml.load(path.read_text(encoding="utf-8"), Loader=yaml.BaseLoader)
        paths = workflow["on"]["pull_request"]["paths"]
        expected = {"configs/bin/**", "mock_bin/**", "mybin/**", "media-streaming/scripts/**", "pr-recap"}
        self.assertFalse(expected.difference(paths), f"Missing filters: {expected.difference(paths)}")


if __name__ == "__main__":
    unittest.main()
