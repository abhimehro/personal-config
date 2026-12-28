"""Check static and generated LaunchAgents without loading jobs on the host."""

import os
import plistlib
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
AGENT_DIRS = ("launch-agents", "maintenance/launchd", "media-streaming/launchd")
STANDARD_JOBS = {
    "com.abhimehrotra.maint.screencapture-nag-remover",
    "com.speedybee.jellyfin",
    "com.speedybee.media.mount",
    "com.speedybee.media.server",
}


class UniqueKeys(dict[str, object]):
    """Reject duplicate plist keys instead of silently keeping the last value."""

    def __setitem__(self, key: str, value: object) -> None:
        if key in self:
            raise ValueError(f"duplicate plist key: {key}")
        super().__setitem__(key, value)


class LaunchAgentHardeningTests(unittest.TestCase):
    def assert_hardened(self, path: Path) -> None:
        """Check supported key types, values, and uniqueness."""
        with path.open("rb") as stream:
            agent = plistlib.load(stream, dict_type=UniqueKeys)
        self.assertEqual(agent["Label"], path.stem)
        self.assertEqual(agent["StandardInputPath"], "/dev/null")
        self.assertEqual(agent["ExitTimeOut"], 30)
        self.assertEqual(agent["ThrottleInterval"], 30)
        self.assertIs(agent["AbandonProcessGroup"], False)
        self.assertNotIn("TimeOut", agent)
        if path.stem in STANDARD_JOBS:
            self.assertNotIn("ProcessType", agent)
        else:
            self.assertEqual(agent["ProcessType"], "Background")

    def test_active_launchagents_have_compatible_policies(self) -> None:
        for directory in AGENT_DIRS:
            paths = sorted((ROOT / directory).glob("*.plist"))
            self.assertTrue(paths, directory)
            for path in paths:
                with self.subTest(path=path):
                    self.assert_hardened(path)

    def test_maintenance_installer_keeps_policy_when_regenerating(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            temp = Path(temp_dir)
            home = temp / "home"
            installer = temp / "maintenance" / "install.sh"
            installer.parent.mkdir()
            (installer.parent / "bin").mkdir()
            shutil.copyfile(ROOT / "maintenance/install.sh", installer)
            mock_bin = temp / "bin"
            mock_bin.mkdir()
            launchctl = mock_bin / "launchctl"
            launchctl.write_text(
                "#!/bin/sh\n"
                "if [ \"$1\" = bootstrap ]; then\n"
                "    printf '%s\\n' \"$3\" >>\"$BOOTSTRAP_LOG\"\n"
                "fi\n",
                encoding="utf-8",
            )
            launchctl.chmod(0o755)
            bootstrap_log = temp / "bootstrap.log"
            env = {
                "HOME": str(home),
                "PATH": f"{mock_bin}{os.pathsep}{os.defpath}",
                "BOOTSTRAP_LOG": str(bootstrap_log),
            }
            subprocess.run(
                ["bash", str(installer)],
                env=env,
                check=True,
                capture_output=True,
                timeout=30,
            )
            expected_names = {
                path.name for path in (ROOT / "maintenance/launchd").glob("*.plist")
            }
            generated = list((home / "Library/LaunchAgents").glob("*.plist"))
            self.assertCountEqual([path.name for path in generated], expected_names)
            self.assertCountEqual(
                bootstrap_log.read_text(encoding="utf-8").splitlines(),
                list(map(str, generated)),
            )
            for path in generated:
                with self.subTest(path=path):
                    self.assert_hardened(path)
                    self.assertEqual(
                        path.read_bytes(),
                        (installer.parent / "launchd" / path.name).read_bytes(),
                    )


if __name__ == "__main__":
    unittest.main()
