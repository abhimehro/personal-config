"""Tests for the Python setup commands in the Devin blueprint."""

import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[1]
BLUEPRINT = REPO / ".devin" / "blueprint.yaml"


class TestDevinBlueprint(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.documents = list(yaml.safe_load_all(BLUEPRINT.read_text()))

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.root = Path(self.temp_dir.name)
        self.home = self.root / "home folder"
        self.home.mkdir()
        self.envrc = self.root / "session envrc"
        self.envrc.write_text("# existing session settings\n")
        self.prefix = self.root / "brew prefix"
        self.mock_bin = self.root / "mock-bin"
        self.mock_bin.mkdir()
        self.python_calls = self.root / "python-calls"
        self.brew_calls = self.root / "brew-calls"
        self.pip_calls = self.root / "pip-calls"
        self.git_calls = self.root / "git-calls"
        self._executable(
            self.mock_bin / "git",
            '#!/bin/sh\nprintf "%s\\n" "$*" >> "$GIT_CALLS"\n',
        )
        self.fake_python = self.root / "fake-python3.12"
        self._executable(
            self.fake_python,
            '#!/bin/sh\nprintf "%s|%s|%s\\n" "$1" "$2" "$3" >> "$PYTHON_CALLS"\n',
        )
        self._executable(
            self.mock_bin / "brew",
            """#!/bin/sh
printf '%s\\n' "$*" >> "$BREW_CALLS"
case "$1" in
  --prefix) printf '%s\\n' "$BREW_PREFIX" ;;
  install)
    [ "${BREW_INSTALL_FAIL:-0}" = 0 ] || exit 1
    mkdir -p "$BREW_PREFIX/bin"
    cp "$FAKE_PYTHON" "$BREW_PREFIX/bin/python3.12" ;;
  *) exit 2 ;;
esac
""",
        )
        self.environment = {
            **os.environ,
            "HOME": str(self.home),
            "ENVRC": str(self.envrc),
            "PATH": f"{self.mock_bin}:{os.environ['PATH']}",
            "BREW_PREFIX": str(self.prefix),
            "FAKE_PYTHON": str(self.fake_python),
            "PYTHON_CALLS": str(self.python_calls),
            "BREW_CALLS": str(self.brew_calls),
            "PIP_CALLS": str(self.pip_calls),
            "GIT_CALLS": str(self.git_calls),
        }
        self.environment.pop("BASH_ENV", None)
        self.environment.pop("ENV", None)

    @staticmethod
    def _executable(path, content):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
        path.chmod(0o755)

    def _tokens(
        self, line: str, needle: str, document: int, skipped: list[str]
    ) -> list[str]:
        try:
            return shlex.split(line)
        except ValueError:
            skipped.append(line)
            if needle in line:
                self.fail(
                    f"unparseable maintenance line in document " f"{document}: {line!r}"
                )
            return []

    def _parse_maintenance(
        self, text: str, needle: str, document: int
    ) -> list[list[str]]:
        skipped: list[str] = []
        parsed = [
            self._tokens(line, needle, document, skipped)
            for line in text.splitlines()
            if not line.lstrip().startswith("#")
        ]
        self.assertEqual(
            skipped,
            [],
            f"unparseable maintenance lines in document " f"{document}: {skipped!r}",
        )
        return parsed

    def _run(self, command, **env):
        return subprocess.run(
            ["bash", "-c", command],
            cwd=REPO,
            env={**self.environment, **env},
            capture_output=True,
            text=True,
            check=False,
        )

    def _install_python(self):
        self._executable(
            self.prefix / "bin" / "python3.12", self.fake_python.read_text()
        )

    def test_platform_documents_keep_linux_default_and_macos_override(self):
        self.assertEqual(len(self.documents), 2)
        self.assertNotIn("runs-on", self.documents[0])
        self.assertEqual(self.documents[1]["runs-on"], "macos")

    def test_both_platforms_deinit_devin_handoff(self):
        expected = ["git", "submodule", "deinit", "-f", "devin-handoff"]
        for index, document in enumerate(self.documents):
            with self.subTest(document=index):
                parsed = self._parse_maintenance(
                    document["maintenance"], "submodule", index
                )
                self.assertTrue(
                    any(tokens[:5] == expected for tokens in parsed),
                    "maintenance must unregister devin-handoff so later "
                    "in-session pulls cannot fetch it",
                )

    def test_both_platforms_install_the_same_pinned_dependencies(self):
        def pip_line(text: str, document: int) -> list[str]:
            for tokens in self._parse_maintenance(text, "pip", document):
                if "install" not in tokens:
                    continue
                if any(t == "pip" or t.endswith("/pip") for t in tokens):
                    return tokens
            self.fail(
                f"no pip install line in maintenance block of document " f"{document}"
            )

        linux = pip_line(self.documents[0]["maintenance"], 0)
        linux = linux[1 : linux.index("||")]
        macos = pip_line(self.documents[1]["maintenance"], 1)
        self.assertEqual(linux[:4], ["python3.12", "-m", "pip", "install"])
        self.assertEqual(macos[:2], ["$HOME/.venv-pc/bin/pip", "install"])
        self.assertEqual(linux[4:-1], macos[2:])
        self.assertEqual(
            macos[2:],
            ["-r", "requirements.txt", "ruff==0.16.8", "bandit", "black", "radon"],
        )

    def test_existing_brew_python_creates_venv_and_preserves_envrc(self):
        self._install_python()
        result = self._run(self.documents[1]["initialize"])

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.brew_calls.read_text().splitlines(), ["--prefix"])
        self.assertEqual(
            self.python_calls.read_text().splitlines(),
            [f"-m|venv|{self.home / '.venv-pc'}"],
        )
        self.assertEqual(
            self.envrc.read_text(),
            f"# existing session settings\nPATH={self.home}/.venv-pc/bin:{self.environment['PATH']}\n",
        )

    def test_missing_brew_python_is_installed_and_repeated_setup_does_not_duplicate_path(
        self,
    ):
        for _ in range(2):
            result = self._run(self.documents[1]["initialize"])
            self.assertEqual(result.returncode, 0, result.stderr)

        self.assertEqual(
            self.brew_calls.read_text().splitlines(),
            ["--prefix", "install python@3.12", "--prefix"],
        )
        self.assertEqual(len(self.python_calls.read_text().splitlines()), 2)
        self.assertEqual(self.envrc.read_text().count(".venv-pc/bin"), 1)

    def test_initialize_creates_missing_envrc(self):
        self._install_python()
        self.envrc.unlink()

        result = self._run(self.documents[1]["initialize"])

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            self.envrc.read_text(),
            f"PATH={self.home}/.venv-pc/bin:{self.environment['PATH']}\n",
        )

    def test_brew_install_failure_stops_before_venv_or_envrc_changes(self):
        result = self._run(self.documents[1]["initialize"], BREW_INSTALL_FAIL="1")

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Failed to install Python 3.12", result.stdout)
        self.assertFalse(self.python_calls.exists())
        self.assertEqual(self.envrc.read_text(), "# existing session settings\n")

    def test_macos_maintenance_uses_venv_pip_and_propagates_failure(self):
        self._executable(
            self.home / ".venv-pc" / "bin" / "pip",
            '#!/bin/sh\nprintf "%s\\n" "$@" > "$PIP_CALLS"\nexit "${PIP_EXIT_CODE:-0}"\n',
        )
        for index, exit_code in enumerate((0, 7)):
            with self.subTest(exit_code=exit_code):
                result = self._run(
                    self.documents[1]["maintenance"], PIP_EXIT_CODE=str(exit_code)
                )
                self.assertEqual(result.returncode, exit_code, result.stderr)
                self.assertEqual(
                    self.pip_calls.read_text().splitlines(),
                    [
                        "install",
                        "-r",
                        "requirements.txt",
                        "ruff==0.16.8",
                        "bandit",
                        "black",
                        "radon",
                    ],
                )
                self.assertEqual(
                    self.git_calls.read_text().splitlines(),
                    ["submodule deinit -f devin-handoff"] * (index + 1),
                    "maintenance should unregister devin-handoff once per run",
                )

    def test_linux_setup_pins_python_312_before_running_shell_steps(self):
        steps = self.documents[0]["initialize"]
        first_shell_step = next(i for i, step in enumerate(steps) if "run" in step)
        actions = [
            (i, step)
            for i, step in enumerate(steps)
            if step.get("uses", "").startswith("github.com/actions/setup-python@")
        ]
        self.assertEqual(len(actions), 1)
        index, action = actions[0]
        self.assertLess(index, first_shell_step)
        self.assertRegex(
            action["uses"], r"^github\.com/actions/setup-python@[0-9a-f]{40}$"
        )
        self.assertEqual(action["with"]["python-version"], "3.12")

    def _linux_fixture(self):
        self.action_bin = self.root / "setup-python's \u0024toolcache" / "bin"
        self.action_bin.mkdir(parents=True)
        self.local_bin = self.root / "usr-local-bin"
        self.local_bin.mkdir()
        self.user_bin = self.root / "ubuntu-bin"
        self.sudo_calls = self.root / "sudo-calls"
        self.curl_calls = self.root / "curl-calls"
        for command in ("bash", "chmod", "grep", "ln", "mkdir"):
            (self.mock_bin / command).symlink_to(shutil.which(command))
        self._executable(
            self.mock_bin / "sudo",
            r"""#!/bin/sh
printf '%s\n' "$*" >> "$SUDO_CALLS"
case "$1" in
  apt-get) exit 0 ;;
  ln) [ "$4" = "$LOCAL_PYTHON" ] && exec "$@" ;;
  *) exit 1 ;;
esac
""",
        )
        self._executable(
            self.mock_bin / "curl",
            '#!/bin/sh\nprintf "%s\\n" "$*" >> "$CURL_CALLS"\n',
        )
        self._executable(self.mock_bin / "pipx", "#!/bin/sh\nexit 0\n")
        self.environment.update(
            ACTION_BIN=str(self.action_bin),
            TEST_PYTHON=sys.executable,
            SUDO_CALLS=str(self.sudo_calls),
            CURL_CALLS=str(self.curl_calls),
            LOCAL_PYTHON=str(self.local_bin / "python3.12"),
            BLUEPRINT_LOCAL_BIN=str(self.local_bin),
        )

    def _run_linux_initialize(self):
        # Redirect snapshot paths to the fixture before running the real shell block.
        script = "\n".join(
            step["run"] for step in self.documents[0]["initialize"] if "run" in step
        )
        script = script.replace("/home/ubuntu/bin", shlex.quote(str(self.user_bin)))
        script = script.replace("/usr/local/bin", shlex.quote(str(self.local_bin)))
        return self._run(script, PATH=f"{self.action_bin}:{self.mock_bin}")

    def test_linux_setup_persists_action_python_and_bootstraps_pip_as_user(self):
        self._linux_fixture()
        action_python = self.action_bin / "python3.12"
        self._executable(action_python, self.fake_python.read_text())
        self.user_bin.mkdir()
        local_python = self.local_bin / "python3.12"
        user_python = self.user_bin / "python3"
        for link in (local_python, user_python):
            link.symlink_to(self.root / "stale-toolcache" / "python3.12")

        result = self._run_linux_initialize()

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(local_python.readlink(), action_python)
        self.assertEqual(user_python.readlink(), action_python)
        self.assertEqual(self.python_calls.read_text(), "-m|ensurepip|--upgrade\n")
        update, install, link = self.sudo_calls.read_text().splitlines()
        self.assertEqual(update, "apt-get update")
        install_args = install.split()
        self.assertEqual(install_args[:3], ["apt-get", "install", "-y"])
        self.assertCountEqual(
            install_args[3:],
            [
                "python3-pip",
                "pipx",
                "graphviz",
                "rclone",
                "shellcheck",
                "openjdk-17-jre-headless",
            ],
        )
        self.assertEqual(link, f"ln -sf {action_python} {local_python}")

    def _linux_maintenance_fixture(self):
        self._linux_fixture()
        self.pipx_calls = self.root / "pipx-calls"
        self.environment["PIPX_CALLS"] = str(self.pipx_calls)
        self._executable(
            self.mock_bin / "pipx",
            '#!/bin/sh\nprintf "%s\\n" "$*" >> "$PIPX_CALLS"\n',
        )
        local_python = self.local_bin / "python3.12"
        local_python.symlink_to(self.action_bin / "python3.12")
        self._executable(
            self.action_bin / "python3.12",
            r"""#!/bin/sh
case "$1" in
  -c)
    case "$2" in
      *shlex*) exec "$TEST_PYTHON" "$@" ;;
      *os.access*) [ "${PREFIX_READ_ONLY:-0}" = 0 ] ;;
      *posix_user*) printf '%s\n' "$HOME/.local/bin" ;;
      *) printf '%s\n' "$ACTION_BIN" ;;
    esac
    ;;
  -m)
    "$FAKE_PYTHON" "$@"
    if [ "$2" = pip ]; then
      for scope do :; done
      printf '%s\n' "$scope|${PYTHONNOUSERSITE-}" >> "$PIP_CALLS"
      [ "${PIP_INSTALL_FAIL:-0}" = 0 ] || exit 7
      case "$scope" in
        --no-user) [ "${PREFIX_READ_ONLY:-0}" = 0 ] || exit 1; bin="$ACTION_BIN" ;;
        --user) bin="$HOME/.local/bin" ;;
        *) exit 1 ;;
      esac
      mkdir -p "$bin"
      for tool in ruff bandit black radon; do
        if [ "$scope" = --no-user ] && [ -z "$PYTHONNOUSERSITE" ] && [ -x "$HOME/.local/bin/$tool" ]; then
          continue
        fi
        if [ "$scope" = --user ] && [ "${PIP_REUSE_PREFIX:-0}" = 1 ] && [ -x "$ACTION_BIN/$tool" ]; then
          continue
        fi
        printf '#!/bin/sh\nexit 0\n' > "$bin/$tool"
        chmod +x "$bin/$tool"
      done
    fi
    ;;
esac
""",
        )
        # Maintenance can start without the action's PATH and with a competing Python.
        self._executable(self.mock_bin / "python3.12", "#!/bin/sh\nexit 73\n")
        self.linux_maintenance = self.documents[0]["maintenance"].replace(
            "/usr/local/bin", "${BLUEPRINT_LOCAL_BIN}"
        )

    def _run_linux_maintenance(self, *, unset_envrc=False, **env):
        script = self.linux_maintenance
        if unset_envrc:
            script = "unset ENVRC\n" + script
        return self._run(
            f"/bin/sh -c {shlex.quote(script)}", PATH=str(self.mock_bin), **env
        )

    def _envrc_path(self):
        path_values = [
            line.removeprefix("PATH=")
            for line in self.envrc.read_text().splitlines()
            if line.startswith("PATH=")
        ]
        self.assertEqual(len(path_values), 1)
        return path_values[0]

    def test_linux_maintenance_restores_tool_path_after_envrc_reset(self):
        self._linux_maintenance_fixture()
        tools = ("ruff", "bandit", "black", "radon")
        installed = dict.fromkeys(tools, 0)
        cases = (
            ("writable-prefix", 0, 0, {"ruff": 73}, {"ruff": 0}, "prefix"),
            ("reuse-prefix", 1, 1, installed, {}, "prefix"),
            ("install-as-user", 1, 0, installed, {}, "user"),
        )
        for name, read_only, reuse_prefix, prefix_tools, user_tools, expected in cases:
            with self.subTest(case=name):
                home = self.home / name
                # ACTION_BIN tells the simulator where the case's prefix tools live.
                bins = {"prefix": self.action_bin / name, "user": home / ".local/bin"}
                for bin_dir, initial_tools in (
                    (bins["prefix"], prefix_tools),
                    (bins["user"], user_tools),
                ):
                    for tool, exit_code in initial_tools.items():
                        self._executable(
                            bin_dir / tool, f"#!/bin/sh\nexit {exit_code}\n"
                        )
                # Keep the installed Python, but discard the parent build's ENVRC.
                self.envrc.write_text("")
                result = self._run_linux_maintenance(
                    HOME=str(home),
                    ACTION_BIN=str(bins["prefix"]),
                    PREFIX_READ_ONLY=str(read_only),
                    PIP_REUSE_PREFIX=str(reuse_prefix),
                    PYTHONNOUSERSITE="",
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                # Start over with only the PATH persisted in the new ENVRC.
                session = self._run(
                    """/bin/sh -ec 'for tool in ruff bandit black radon; do command -v "$tool"; done; ruff'""",
                    PATH=self._envrc_path(),
                    HOME=str(home),
                )
                self.assertEqual(session.returncode, 0, session.stderr)
                self.assertEqual(
                    session.stdout.splitlines(),
                    [str(bins[expected] / tool) for tool in tools],
                )
        self.assertEqual(
            self.python_calls.read_text().splitlines(), ["-m|pip|install"] * len(cases)
        )
        self.assertEqual(
            self.pip_calls.read_text().splitlines(),
            ["--no-user|1", "--user|", "--user|"],
        )

    def test_linux_maintenance_preserves_envrc_without_duplicating_path(self):
        self._linux_maintenance_fixture()
        original = self.envrc.read_text()

        first = self._run_linux_maintenance()
        self.assertEqual(first.returncode, 0, first.stderr)
        persisted = self.envrc.read_text()
        self.assertTrue(persisted.startswith(original))
        self.assertEqual(len(persisted.splitlines()), len(original.splitlines()) + 1)
        self.assertTrue(persisted.splitlines()[-1].startswith("PATH="))
        self.assertNotIn("export PATH=", persisted)
        self.assertNotIn("$PATH", persisted)

        second = self._run_linux_maintenance()
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertEqual(self.envrc.read_text(), persisted)

    def test_linux_maintenance_installs_tools_without_envrc(self):
        self._linux_maintenance_fixture()
        original = self.envrc.read_text()

        result = self._run_linux_maintenance(unset_envrc=True)

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(os.access(self.action_bin / "ruff", os.X_OK))
        self.assertIn("ensurepath", self.pipx_calls.read_text().splitlines())
        self.assertEqual(self.envrc.read_text(), original)

    def test_linux_maintenance_pip_failure_leaves_envrc_and_skips_pipx(self):
        self._linux_maintenance_fixture()
        original = self.envrc.read_text()

        result = self._run_linux_maintenance(PIP_INSTALL_FAIL="1")

        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.pip_calls.read_text().splitlines(), ["--no-user|1"])
        self.assertEqual(self.envrc.read_text(), original)
        self.assertFalse(self.pipx_calls.exists())

    def test_linux_maintenance_restores_tools_installed_in_both_locations(self):
        self._linux_maintenance_fixture()
        self.envrc.unlink()
        prefix_black = self.action_bin / "black"
        self._executable(prefix_black, "#!/bin/sh\nexit 0\n")

        result = self._run_linux_maintenance(
            PREFIX_READ_ONLY="1", PIP_REUSE_PREFIX="1", PYTHONNOUSERSITE=""
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        session = self._run(
            """/bin/sh -ec 'command -v ruff; command -v black'""",
            PATH=self._envrc_path(),
        )
        self.assertEqual(session.returncode, 0, session.stderr)
        self.assertEqual(
            session.stdout.splitlines(),
            [str(self.home / ".local/bin/ruff"), str(prefix_black)],
        )

    def test_linux_maintenance_stops_when_snapshot_python_cannot_run(self):
        self._linux_maintenance_fixture()
        original = self.envrc.read_text()
        # A stale snapshot link leaves only the competing, unusable Python.
        (self.action_bin / "python3.12").unlink()

        result = self._run_linux_maintenance()

        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.pip_calls.exists())
        self.assertEqual(self.envrc.read_text(), original)
        self.assertFalse(self.pipx_calls.exists())

    def test_linux_maintenance_stops_when_envrc_cannot_be_written(self):
        self._linux_maintenance_fixture()
        # A directory cannot be appended to, even when tests run as root.
        self.envrc.unlink()
        self.envrc.mkdir()

        result = self._run_linux_maintenance()

        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(os.access(self.action_bin / "ruff", os.X_OK))
        self.assertFalse(self.pipx_calls.exists())
        self.assertEqual(list(self.envrc.iterdir()), [])

    def test_linux_setup_stops_when_action_python_is_unavailable(self):
        self._linux_fixture()
        for non_executable in (False, True):
            with self.subTest(non_executable=non_executable):
                if non_executable:
                    (self.action_bin / "python3.12").write_text("#!/bin/sh\n")

                result = self._run_linux_initialize()

                self.assertNotEqual(result.returncode, 0)
                self.assertIn("python3.12 not found after setup-python", result.stderr)
                self.assertFalse((self.local_bin / "python3.12").is_symlink())
                self.assertFalse((self.user_bin / "python3").is_symlink())
                self.assertFalse(self.python_calls.exists())
                self.assertFalse(self.curl_calls.exists())
