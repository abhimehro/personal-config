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
        if line and not line.startswith("#")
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


class TestConsolidationCommands(unittest.TestCase):
    def _write_inputs(self, directory: Path) -> None:
        inputs = {
            "CD-Microsoft-Tracker.json": b'{"rules":',
            "CD-Roku-Tracker.json": b'["rules"]',
            "CD-LG-webOS-Tracker.json": b'{"rules":{}}',
            "CD-Huawei-Tracker.json": b'{"rules": null}',
            "CD-No-Safesearch-Support.json": b"\xff",
            "CD-Amazon-Tracker.json": b"[" * 5000 + b"]" * 5000,
            "CD-Most-Abused-TLDs.json": b'{"rules": "not a list"}',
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
        tracker = mixed + [{"PK": "tracker.example", "action": {"do": 0}}] * 2
        bypass = mixed + [
            {"PK": "wrong-action.example", "action": {"do": 0}},
            {"PK": "bool.example", "action": {"do": True}},
            {"PK": "float.example", "action": {"do": 1.0}},
            {"PK": "string.example", "action": {"do": "1"}},
            {"PK": "missing-action.example"},
            {"PK": "wrong-shape.example", "action": [{"do": 1}]},
            {"PK": "missing-do.example", "action": {}},
            {"PK": "allowed.example", "action": {"do": 1}},
        ]
        for name, rules in [
            ("CD-Apple-Tracker.json", tracker),
            ("CD-Control-D-Bypass.json", bypass),
        ]:
            (directory / name).write_text(
                json.dumps({"rules": rules}), encoding="utf-8"
            )

    def test_generators_skip_malformed_input_and_keep_valid_neighbors(self) -> None:
        for script, writes_json in [
            ("consolidate_adblock_lists.py", True),
            ("create_consolidated_lists.py", True),
            ("extract_domains.py", False),
            ("fix-allowlist-format.py", False),
        ]:
            with self.subTest(script=script), tempfile.TemporaryDirectory() as temp_dir:
                directory = Path(temp_dir)
                self._write_inputs(directory)
                result = subprocess.run(
                    [sys.executable, str(SCRIPTS / script)],
                    cwd=directory,
                    env={"ADGUARD_LISTS_DIR": temp_dir, "PYTHONUTF8": "1"},
                    capture_output=True,
                    text=True,
                    timeout=15,
                    check=False,
                )
                self.assertEqual(result.returncode, 0, result.stderr)

                if script == "fix-allowlist-format.py":
                    path = directory / "Consolidated-Allowlist-Fixed.txt"
                    self.assertEqual(_read_domains(path), ["allowed.example"])
                else:
                    self.assertEqual(
                        _read_domains(directory / "Consolidated-Allowlist.txt"),
                        ["@@allowed.example"],
                    )
                    self.assertEqual(
                        _read_domains(directory / "Consolidated-Denylist.txt"),
                        ["tracker.example"],
                    )

                if writes_json:
                    for kind, pk, do in [
                        ("Denylist", "tracker.example", 0),
                        ("Allowlist", "allowed.example", 1),
                    ]:
                        path = directory / f"Consolidated-{kind}.json"
                        data = json.loads(path.read_text(encoding="utf-8"))
                        self.assertEqual(
                            data["rules"],
                            [{"PK": pk, "action": {"do": do, "status": 1}}],
                        )
