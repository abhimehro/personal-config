"""Verify that the platform-specific test lock mirrors the shared pins."""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def read_pins(path: Path) -> dict[str, str]:
    """Read exact pins, excluding comments and wheel hashes."""
    pins: dict[str, str] = {}
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        entry = line.partition("#")[0].strip().removesuffix("\\").strip()
        if not entry or entry.startswith("--hash=sha256:"):
            continue
        match = re.fullmatch(r"([A-Za-z0-9_.-]+)==([A-Za-z0-9_.!+-]+)", entry)
        if not match:
            raise ValueError(f"{path.name}:{number}: expected a name==version pin")
        name, version = match.groups()
        name = re.sub(r"[-_.]+", "-", name).lower()
        if name in pins:
            raise ValueError(f"{path.name}:{number}: duplicate pin for {name}")
        pins[name] = version
    return pins


class DependencyPinsTest(unittest.TestCase):
    def test_hash_lock_matches_shared_requirements(self) -> None:
        self.assertDictEqual(
            read_pins(ROOT / "requirements.txt"),
            read_pins(ROOT / "requirements-ci-tests.txt"),
        )
