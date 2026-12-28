"""Regression tests for reviewed Gitleaks exceptions."""

import unittest
from pathlib import Path

IGNORE_FILE = Path(__file__).resolve().parents[1] / ".gitleaksignore"
RULE = "personal-config-generic-secret"

# Keep the reviewed exceptions independent of the live ignore file. Changing
# a commit, file, rule, or line requires reviewing that finding separately.
REVIEWED_FINDINGS = (
    ("c0f4a2dcca0a96e8c182c07cbccdc4216ab74af1", ".grok/god-mode/godmode.py", (408,)),
    ("bb7309b5fdc811d19378bfe780a55d7e08ab1be5", ".grok/god-mode/godmode.py", (395,)),
    (
        "7ab6079e031bf1d173e9d93080dda7f9ea5b704c",
        "maintenance/bin/gitnexus_auto_sync_once.sh",
        (67, 70),
    ),
    (
        "4add3025e7e7427b5365a5f3ec5a6c6421487dd6",
        "configs/.config/fish/functions/codex-op.fish",
        (1, 11),
    ),
    ("66c3b919bfaa21a332bfe5c4c3f2ad59225b1d5d", ".codex/hooks.json", (9,)),
    (
        "66c3b919bfaa21a332bfe5c4c3f2ad59225b1d5d",
        ".agents/skills/cua-driver/MACOS.md",
        (462,),
    ),
    (
        "360b63b7949ef18e0d0c55fc5e608c6ccec79613",
        ".cursor/skills/cua-driver/MACOS.md",
        (478,),
    ),
    (
        "23411aedeb1ca23dd682b8033f04baa300dc90fb",
        "maintenance/bin/repo_maintenance_guard.py",
        (156,),
    ),
    (
        "76c6220b437e7903744259e16e17210a8d5787d7",
        "maintenance/bin/repo_maintenance_guard.py",
        (551,),
    ),
)
REVIEWED_FINGERPRINTS = {
    f"{commit}:{path}:{RULE}:{line}"
    for commit, path, lines in REVIEWED_FINDINGS
    for line in lines
}


class TestGitleaksIgnore(unittest.TestCase):
    def setUp(self) -> None:
        lines = IGNORE_FILE.read_text(encoding="utf-8").splitlines()
        self.entries = [
            line for raw in lines if (line := raw.strip()) and not line.startswith("#")
        ]

    def test_all_reviewed_findings_are_ignored(self) -> None:
        self.assertEqual(REVIEWED_FINGERPRINTS.difference(self.entries), set())

    def test_no_unreviewed_or_commitless_exceptions(self) -> None:
        self.assertEqual(set(self.entries) - REVIEWED_FINGERPRINTS, set())

    def test_no_duplicate_fingerprints(self) -> None:
        self.assertEqual(len(self.entries), len(set(self.entries)))
