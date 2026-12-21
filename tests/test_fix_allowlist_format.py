import json
import os

# Adjust the import path since the script is in adguard/scripts/
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, mock_open, patch

# Add the project root to sys.path so we can import the script
project_root = Path(__file__).resolve().parent.parent
sys.path.append(str(project_root))

from adguard.scripts.import_fix_allowlist_format import (  # noqa: E402
    extract_allowlist_domains_from_file,
    fix_allowlist_format,
    main,
)


class TestExtractAllowlistDomainsFromFile(unittest.TestCase):

    def test_valid_json_multiple_entries_do_1(self):
        json_data = json.dumps(
            {
                "rules": [
                    {"PK": "example.com", "action": {"do": 1}},
                    {"PK": "test.com", "action": {"do": 1}},
                ]
            }
        )
        with patch("builtins.open", mock_open(read_data=json_data)):
            result = extract_allowlist_domains_from_file("dummy.json")
        self.assertEqual(result, ["example.com", "test.com"])

    def test_valid_json_mix_do_values(self):
        json_data = json.dumps(
            {
                "rules": [
                    {"PK": "allow.com", "action": {"do": 1}},
                    {"PK": "block.com", "action": {"do": 0}},
                    {"PK": "null-do.com", "action": {"do": None}},
                ]
            }
        )
        with patch("builtins.open", mock_open(read_data=json_data)):
            result = extract_allowlist_domains_from_file("dummy.json")
        self.assertEqual(result, ["allow.com"])

    def test_valid_json_empty_rules_list(self):
        json_data = json.dumps({"rules": []})
        with patch("builtins.open", mock_open(read_data=json_data)):
            result = extract_allowlist_domains_from_file("dummy.json")
        self.assertEqual(result, [])

    def test_valid_json_no_rules_key(self):
        json_data = json.dumps({"other_key": "value"})
        with patch("builtins.open", mock_open(read_data=json_data)):
            result = extract_allowlist_domains_from_file("dummy.json")
        self.assertEqual(result, [])

    def test_entry_missing_pk_key(self):
        json_data = json.dumps(
            {
                "rules": [
                    {"action": {"do": 1}},  # Missing PK
                    {"PK": "valid.com", "action": {"do": 1}},
                ]
            }
        )
        with patch("builtins.open", mock_open(read_data=json_data)):
            result = extract_allowlist_domains_from_file("dummy.json")
        self.assertEqual(result, ["valid.com"])

    def test_entry_missing_action_key(self):
        json_data = json.dumps(
            {
                "rules": [
                    {"PK": "no-action.com"},
                    {"PK": "valid.com", "action": {"do": 1}},
                ]
            }
        )
        with patch("builtins.open", mock_open(read_data=json_data)):
            result = extract_allowlist_domains_from_file("dummy.json")
        self.assertEqual(result, ["valid.com"])

    def test_action_is_not_dict(self):
        json_data = json.dumps(
            {
                "rules": [
                    {"PK": "string-action.com", "action": "not-a-dict"},
                    {"PK": "list-action.com", "action": [{"do": 1}]},
                    {"PK": "valid.com", "action": {"do": 1}},
                ]
            }
        )
        with patch("builtins.open", mock_open(read_data=json_data)):
            result = extract_allowlist_domains_from_file("dummy.json")
        self.assertEqual(result, ["valid.com"])

    def test_file_not_found(self) -> None:
        # We don't mock open here, so it actually raises FileNotFoundError
        with self.assertLogs(level="WARNING") as logs:
            result = extract_allowlist_domains_from_file("nonexistent_file.json")
        self.assertEqual(result, [])
        self.assertIn("Error reading nonexistent_file.json", logs.output[0])

    def test_invalid_json_content(self) -> None:
        invalid_json = "this is not json"
        with (
            patch("builtins.open", mock_open(read_data=invalid_json)),
            self.assertLogs(level="WARNING") as logs,
        ):
            result = extract_allowlist_domains_from_file("dummy.json")
        self.assertEqual(result, [])
        self.assertIn("Error reading dummy.json", logs.output[0])

    def test_empty_file(self) -> None:
        with (
            patch("builtins.open", mock_open(read_data="")),
            self.assertLogs(level="WARNING") as logs,
        ):
            result = extract_allowlist_domains_from_file("dummy.json")
        self.assertEqual(result, [])
        self.assertIn("Error reading dummy.json", logs.output[0])

    def test_entry_where_do_is_not_1(self):
        json_data = json.dumps(
            {
                "rules": [
                    {"PK": "zero.com", "action": {"do": 0}},
                    {"PK": "two.com", "action": {"do": 2}},
                    {
                        "PK": "string.com",
                        "action": {"do": "1"},
                    },  # Assuming strict equality
                ]
            }
        )
        with patch("builtins.open", mock_open(read_data=json_data)):
            result = extract_allowlist_domains_from_file("dummy.json")
        self.assertEqual(result, [])

    @patch.object(fix_allowlist_format, "extract_allowlist_domains_from_file")
    @patch("builtins.open", new_callable=mock_open)
    def test_main_both_files_exist(
        self, mock_file: MagicMock, mock_extract: MagicMock
    ) -> None:
        with (
            patch.object(fix_allowlist_format, "environ") as mock_environ,
            patch.object(Path, "exists") as mock_exists,
            patch("builtins.print"),
        ):
            mock_environ.get.return_value = "/mock/dir"
            mock_exists.return_value = True
            mock_extract.side_effect = [
                ["bypass1.com", "bypass2.com"],
                ["tld1.com", "tld2.com"],
            ]

            fix_allowlist_format.main()

            mock_file.assert_called_once_with(
                Path("/mock/dir/Consolidated-Allowlist-Fixed.txt"),
                "w",
                encoding="utf-8",
            )
            handle = mock_file()
            handle.write.assert_any_call(
                "\n".join(
                    sorted(["bypass1.com", "bypass2.com", "tld1.com", "tld2.com"])
                )
                + "\n"
            )

    @patch.object(fix_allowlist_format, "extract_allowlist_domains_from_file")
    @patch("builtins.open", new_callable=mock_open)
    def test_main_files_not_exist(
        self, mock_file: MagicMock, mock_extract: MagicMock
    ) -> None:
        with (
            patch.object(fix_allowlist_format, "environ") as mock_environ,
            patch.object(Path, "exists") as mock_exists,
            patch("builtins.print"),
        ):
            mock_environ.get.return_value = "/mock/dir"
            mock_exists.return_value = False

            fix_allowlist_format.main()

            mock_file.assert_called_once_with(
                Path("/mock/dir/Consolidated-Allowlist-Fixed.txt"),
                "w",
                encoding="utf-8",
            )
            mock_extract.assert_not_called()

    # Integration Test
    def test_integration_with_tempfile(self):
        json_data = json.dumps({"rules": [{"PK": "temp.com", "action": {"do": 1}}]})

        with tempfile.NamedTemporaryFile(
            mode="w", delete=False, encoding="utf-8"
        ) as tf:
            tf.write(json_data)
            temp_path = tf.name

        try:
            result = extract_allowlist_domains_from_file(temp_path)
            self.assertEqual(result, ["temp.com"])
        finally:
            os.remove(temp_path)


class TestMain(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.temp_path = Path(self.temp_dir.name)
        self.env_patcher = patch.dict(
            os.environ, {"ADGUARD_LISTS_DIR": str(self.temp_path)}
        )
        self.env_patcher.start()

    def tearDown(self):
        self.env_patcher.stop()
        self.temp_dir.cleanup()

    def test_main_both_files_exist(self):
        bypass_data = {"rules": [{"PK": "bypass.com", "action": {"do": 1}}]}
        tld_data = {"rules": [{"PK": "tld.com", "action": {"do": 1}}]}

        with open(self.temp_path / "CD-Control-D-Bypass.json", "w") as f:
            json.dump(bypass_data, f)

        with open(self.temp_path / "CD-Most-Abused-TLDs.json", "w") as f:
            json.dump(tld_data, f)

        with patch("builtins.print"):
            main()

        out_file = self.temp_path / "Consolidated-Allowlist-Fixed.txt"
        self.assertTrue(out_file.exists())
        content = out_file.read_text()
        self.assertIn("bypass.com", content)
        self.assertIn("tld.com", content)

    def test_main_no_files_exist(self):
        with patch("builtins.print"):
            main()

        out_file = self.temp_path / "Consolidated-Allowlist-Fixed.txt"
        self.assertTrue(out_file.exists())
        content = out_file.read_text()
        self.assertNotIn("bypass.com", content)
        self.assertIn("# Total domains: 0", content)


if __name__ == "__main__":
    unittest.main()
