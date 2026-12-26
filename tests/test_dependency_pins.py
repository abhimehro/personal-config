"""Verify the CI wheel locks before installing third-party dependencies."""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def read_pins(path: Path, *, hashed: bool = False) -> dict[str, str]:
    """Require exact pins and, for CI locks, a SHA-256 digest per wheel."""
    pins: dict[str, str] = {}
    pattern = r"([A-Za-z0-9_.-]+)==([A-Za-z0-9_.!+-]+)"
    if hashed:
        pattern += r"\s+--hash=sha256:[0-9a-f]{64}"
    contents = path.read_text(encoding="utf-8").replace("\\\n", " ")
    for number, line in enumerate(contents.splitlines(), 1):
        entry = line.partition("#")[0].strip()
        if not entry:
            continue
        match = re.fullmatch(pattern, entry)
        if not match:
            raise ValueError(f"{path.name}: invalid pin or hash at entry {number}")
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
            read_pins(ROOT / "requirements-ci-tests.txt", hashed=True),
        )

    def test_automation_locks_cover_shared_requirements_once(self) -> None:
        pins = [
            pin
            for group in ("yaml", "schema", "http")
            for pin in read_pins(
                ROOT / f"requirements-ci-{group}.txt", hashed=True
            ).items()
        ]
        self.assertCountEqual(pins, read_pins(ROOT / "requirements.txt").items())

    def test_quality_locks_match_tool_constraints(self) -> None:
        constraints = read_pins(ROOT / "requirements-ci.txt")
        for group in ("lint", "radon"):
            pins = read_pins(ROOT / f"requirements-ci-{group}.txt", hashed=True)
            self.assertTrue(pins)
            self.assertDictEqual(pins, {name: constraints[name] for name in pins})
