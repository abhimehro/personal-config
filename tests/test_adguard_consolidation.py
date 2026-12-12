import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from adguard.scripts.controld_rules import extract_domains_from_rules

SCRIPTS = Path(__file__).resolve().parents[1] / "adguard" / "scripts"


def _read_domains(path: Path) -> list[str]:
    return [
        line
        for line in path.read_text(encoding="utf-8").splitlines()
        if line and not line.startswith(("#", "! "))
    ]


class TestDomainValidation(unittest.TestCase):
    def test_domain_boundaries(self) -> None:
        max_domain = ".".join(["x" * 63] * 3 + ["y" * 61])
        valid = [
            "3a.example",
            "UPPER-CASE.example",
            "xn--bcher-kva.example",
            max_domain,
        ]
        invalid = [
            "x" * 64 + ".example",
            max_domain + "y",
            "single-label",
            ".example.com",
            "example..com",
            "example.com.",
            "-a.example",
            "a-.example",
            "bad_label.example",
            "bücher.example",
            "*.example.com",
            "https://example.com",
            "example.com/path",
            "example.com:443",
            "example.com^$important",
            " example.com",
            "example.com\x00",
            "example.com\r\n@@injected.example",
            "192.0.2.1",
            "::1",
        ]
        rules = [{"PK": domain} for domain in valid + invalid]
        self.assertEqual(extract_domains_from_rules(rules), valid)

    def test_block_action_must_be_an_integer(self) -> None:
        rules = [
            {"PK": "bool.example", "action": {"do": False}},
            {"PK": "float.example", "action": {"do": 0.0}},
            {"PK": "block.example", "action": {"do": 0}},
        ]
        self.assertEqual(
            extract_domains_from_rules(rules, action_filter=0), ["block.example"]
        )

    def test_present_status_must_be_enabled_integer_in_all_action_modes(self) -> None:
        for action_filter in (0, 1, None):
            with self.subTest(action_filter=action_filter):
                do = 0 if action_filter is None else action_filter
                rules = [
                    {"PK": "omitted.example", "action": {"do": do}},
                    {"PK": "enabled.example", "action": {"do": do, "status": 1}},
                    {"PK": "disabled.example", "action": {"do": do, "status": 0}},
                    {"PK": "string-zero.example", "action": {"do": do, "status": "0"}},
                    {"PK": "null.example", "action": {"do": do, "status": None}},
                    {"PK": "boolean.example", "action": {"do": do, "status": True}},
                    {"PK": "float.example", "action": {"do": do, "status": 1.0}},
                ]
                self.assertEqual(
                    extract_domains_from_rules(rules, action_filter),
                    ["omitted.example", "enabled.example"],
                )


class TestConsolidationCommands(unittest.TestCase):
    def _write_inputs(self, directory: Path) -> None:
        inputs = {
            "CD-Microsoft-Tracker.json": b'{"rules":',
            "CD-Roku-Tracker.json": b'["rules"]',
            "CD-LG-webOS-Tracker.json": b'{"rules":{}}',
            "CD-Huawei-Tracker.json": b'{"rules": null}',
            "CD-No-Safesearch-Support.json": b"\xff",
            "CD-Amazon-Tracker.json": b"[" * 5000 + b"]" * 5000,
            "CD-Samsung-Tracker.json": b'{"rules": "not a list"}',
            "CD-Most-Abused-TLDs.json": b"null",
        }
        for name, data in inputs.items():
            (directory / name).write_bytes(data)

        mixed = [
            None,
            7,
            ["PK"],
            "PK",
            {"PK": ["unhashable.example"]},
            {"PK": {"nested": "unhashable.example"}},
            {"PK": True, "action": {"do": 1}},
            {"PK": "bad.example\n@@injected.example", "action": {"do": 1}},
            {"PK": "bad.example\n@@injected.example", "action": {"do": 0}},
        ]
        tracker = (
            mixed
            + [{"PK": "disabled.example", "action": {"do": 0, "status": 0}}]
            + [{"PK": "tracker.example", "action": {"do": 0}}] * 2
        )
        bypass = mixed + [
            {"PK": "wrong-action.example", "action": {"do": 0}},
            {"PK": "*.wildcard.example", "action": {"do": 1}},
            {"PK": "bool.example", "action": {"do": True}},
            {"PK": "float.example", "action": {"do": 1.0}},
            {"PK": "string.example", "action": {"do": "1"}},
            {"PK": "missing-action.example"},
            {"PK": "wrong-shape.example", "action": [{"do": 1}]},
            {"PK": "missing-do.example", "action": {}},
            {"PK": "disabled-allow.example", "action": {"do": 1, "status": 0}},
            {"PK": "allowed.example", "action": {"do": 1}},
        ]
        for name, rules in [
            ("CD-Apple-Tracker.json", tracker),
            ("CD-Control-D-Bypass.json", bypass),
        ]:
            (directory / name).write_text(
                json.dumps({"rules": rules}), encoding="utf-8"
            )

    def _run_generator(self, script: str) -> Path:
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        directory = Path(temp_dir.name)
        self._write_inputs(directory)
        result = subprocess.run(
            [sys.executable, str(SCRIPTS / script)],
            cwd=directory,
            env={"ADGUARD_LISTS_DIR": temp_dir.name, "PYTHONUTF8": "1"},
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(
            "CD-Most-Abused-TLDs.json: expected a JSON object with a rules array",
            result.stderr,
        )
        self.assertIn("CD-Control-D-Bypass.json: skipped 18 of 19 rules", result.stderr)
        return directory

    def _assert_text_lists(self, directory: Path) -> None:
        self.assertEqual(
            _read_domains(directory / "Consolidated-Allowlist.txt"),
            ["@@allowed.example"],
        )
        self.assertEqual(
            _read_domains(directory / "Consolidated-Denylist.txt"),
            ["tracker.example"],
        )

    def _assert_json_lists(self, directory: Path) -> None:
        for kind, pk, do in [
            ("Denylist", "tracker.example", 0),
            ("Allowlist", "allowed.example", 1),
        ]:
            path = directory / f"Consolidated-{kind}.json"
            data = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(
                data["rules"], [{"PK": pk, "action": {"do": do, "status": 1}}]
            )

    def test_full_generators_keep_valid_text_and_json_rules(self) -> None:
        for script in ("consolidate_adblock_lists.py", "create_consolidated_lists.py"):
            with self.subTest(script=script):
                directory = self._run_generator(script)
                self._assert_text_lists(directory)
                self._assert_json_lists(directory)

    def test_text_extractor_keeps_valid_rules(self) -> None:
        directory = self._run_generator("extract_domains.py")
        self._assert_text_lists(directory)

    def test_primary_generator_writes_anchored_filter(self) -> None:
        directory = self._run_generator("create_consolidated_lists.py")
        path = directory / "Consolidated-Denylist-Filter.txt"
        self.assertEqual(_read_domains(path), ["||tracker.example^"])

    def test_allowlist_fixer_keeps_valid_plain_domains(self) -> None:
        directory = self._run_generator("fix-allowlist-format.py")
        path = directory / "Consolidated-Allowlist-Fixed.txt"
        self.assertEqual(_read_domains(path), ["allowed.example"])
