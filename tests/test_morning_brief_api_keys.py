#!/usr/bin/env python3
"""Security tests for morning-brief API key validation.

Dummy credential-shaped values are assembled at runtime from fragments so this
file never contains a contiguous string that Gitleaks/GitGuardian would treat
as a live secret. Same pattern as tests/test_pre_commit_credential_scan.sh.
"""

from __future__ import annotations

import importlib.util
import os
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch


def _install_morning_brief_import_stubs() -> None:
    """CI runs unittest with stdlib only; stub pip deps so the module loads."""
    if "feedparser" not in sys.modules:
        feedparser = types.ModuleType("feedparser")
        feedparser.parse = lambda *_a, **_kw: types.SimpleNamespace(entries=[])
        sys.modules["feedparser"] = feedparser

    if "dotenv" not in sys.modules:
        dotenv = types.ModuleType("dotenv")
        dotenv.load_dotenv = lambda *_a, **_kw: None
        sys.modules["dotenv"] = dotenv

    if "requests" not in sys.modules:
        requests = types.ModuleType("requests")

        class _Session:
            pass

        requests.Session = _Session
        requests.utils = types.SimpleNamespace(quote=lambda s, safe="": s)
        sys.modules["requests"] = requests

    if "requests.adapters" not in sys.modules:
        adapters = types.ModuleType("requests.adapters")

        class HTTPAdapter:
            def __init__(self, *args, **kwargs) -> None:
                pass

        adapters.HTTPAdapter = HTTPAdapter
        sys.modules["requests.adapters"] = adapters

    sys.modules.setdefault("urllib3", types.ModuleType("urllib3"))
    sys.modules.setdefault("urllib3.util", types.ModuleType("urllib3.util"))
    if "urllib3.util.retry" not in sys.modules:
        retry_mod = types.ModuleType("urllib3.util.retry")

        class Retry:
            def __init__(self, *args, **kwargs) -> None:
                pass

        retry_mod.Retry = Retry
        sys.modules["urllib3.util.retry"] = retry_mod


_install_morning_brief_import_stubs()

_SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "morning-brief" / "morning-brief.py"
_SPEC = importlib.util.spec_from_file_location("morning_brief", _SCRIPT)
assert _SPEC is not None and _SPEC.loader is not None
mb = importlib.util.module_from_spec(_SPEC)
sys.modules["morning_brief"] = mb
_SPEC.loader.exec_module(mb)


def _dummy(prefix: str, body: str, suffix: str = "") -> str:
    """Build a self-describing dummy token without embedding it as one literal."""
    return f"{prefix}{body}{suffix}"


class TestValidateApiKey(unittest.TestCase):
    def test_valid_keys_pass(self) -> None:
        valid = [
            _dummy("lin", "_api_", "abcd" + "ef12" + "34567890"),
            _dummy("pplx_", "TEST_NOT_A_REAL_", "KEY1234567890"),
            "Token1234567890",
            _dummy("readwise_", "live_token_", "12345678"),
            _dummy("secret:", "key.123+456/", "789=foo_bar-baz"),
        ]
        for key in valid:
            with self.subTest(key=key):
                self.assertEqual(mb._validate_api_key(key), key)

    def test_whitespace_stripped(self) -> None:
        key = _dummy("pplx_", "TEST_NOT_A_REAL_", "KEY")
        self.assertEqual(mb._validate_api_key(f"   {key}   "), key)

    def test_empty_and_non_string(self) -> None:
        self.assertEqual(mb._validate_api_key(""), "")
        self.assertEqual(mb._validate_api_key("    "), "")
        self.assertEqual(mb._validate_api_key(None), "")
        self.assertEqual(mb._validate_api_key(123456789), "")
        self.assertEqual(mb._validate_api_key(["token"]), "")

    def test_crlf_injection_rejected(self) -> None:
        base = _dummy("valid_", "token_", "12345")
        for key in (
            f"{base}\r\nInjected-Header: evil",
            f"{base}\nInjected-Header: evil",
            f"{base}\rInjected-Header: evil",
        ):
            with self.subTest(key=repr(key)):
                self.assertEqual(mb._validate_api_key(key), "")

    def test_placeholder_rejected(self) -> None:
        placeholders = [
            "REPLACE_WITH_YOUR_PERPLEXITY_API_KEY",
            "replace_with_linear_token",
            "your_api_key_here",
            "none",
            "null",
            "dummy_api_key",
            "example_token",
            "<YOUR_API_KEY>",
            "*****************",
        ]
        for ph in placeholders:
            with self.subTest(ph=ph):
                self.assertEqual(mb._validate_api_key(ph), "")

    def test_invalid_chars_or_length_rejected(self) -> None:
        invalid = [
            "short",
            "token with spaces inside 123",
            "key_with_quotes'123456",
            'key_with_double_quotes"123456',
            "key_with_semicolon;123456",
            "key_with_backtick`123456",
            "a" * 513,
        ]
        for key in invalid:
            with self.subTest(key=key[:32]):
                self.assertEqual(mb._validate_api_key(key), "")


class TestPerplexityClientValidation(unittest.TestCase):
    def test_valid_key_enables_client(self) -> None:
        key = _dummy("pplx_", "TEST_NOT_A_REAL_", "KEY")
        client = mb.PerplexityClient(key)
        self.assertTrue(client.enabled)
        self.assertEqual(client.api_key, key)

    def test_crlf_rejected(self) -> None:
        bad = mb.PerplexityClient(_dummy("pplx-", "12345", "\r\nEvil: true"))
        self.assertFalse(bad.enabled)
        self.assertEqual(bad.api_key, "")

    def test_blank_rejected(self) -> None:
        empty = mb.PerplexityClient("   ")
        self.assertFalse(empty.enabled)
        self.assertEqual(empty.api_key, "")


class TestAppConfigKeyLoading(unittest.TestCase):
    def test_fallback_env_keys(self) -> None:
        readwise = _dummy("readwise_", "valid_token_", "12345")
        pplx = _dummy("pplx-", "valid-token-", "from-fallback")
        linear = _dummy("lin", "_api_", "valid_token_fallback")
        env = {
            "READWISE_TOKEN": readwise,
            "PPLX_API_KEY": pplx,
            "LINEAR_TOKEN": linear,
        }
        for k in ("PERPLEXITY_API_KEY", "LINEAR_API_KEY", "READWISE_API_KEY"):
            os.environ.pop(k, None)

        with patch.dict(os.environ, env, clear=False):
            config = mb.AppConfig.load(argv=["--dry-run"])
            self.assertEqual(config.readwise_token, readwise)
            self.assertEqual(config.perplexity_api_key, pplx)
            self.assertEqual(config.linear_api_key, linear)

    def test_primary_precedence(self) -> None:
        env = {
            "READWISE_TOKEN": _dummy("readwise_", "primary_", "12345"),
            "READWISE_API_KEY": _dummy("readwise_", "fallback_", "12345"),
            "PERPLEXITY_API_KEY": _dummy("pplx_", "TEST_NOT_A_REAL_", "KEY_2"),
            "PPLX_API_KEY": _dummy("pplx-", "fallback-", "12345678"),
            "LINEAR_API_KEY": _dummy("lin_", "TEST_NOT_A_REAL_", "KEY"),
            "LINEAR_TOKEN": _dummy("lin", "_api_", "fallback_12345"),
        }
        with patch.dict(os.environ, env, clear=False):
            config = mb.AppConfig.load(argv=["--dry-run"])
            self.assertEqual(config.readwise_token, env["READWISE_TOKEN"])
            self.assertEqual(config.perplexity_api_key, env["PERPLEXITY_API_KEY"])
            self.assertEqual(config.linear_api_key, env["LINEAR_API_KEY"])

    def test_malformed_keys_filtered(self) -> None:
        env = {
            "READWISE_TOKEN": _dummy("valid_", "readwise_token_", "12345"),
            "PERPLEXITY_API_KEY": "pplx-invalid\r\nHeader: inject",
            "LINEAR_API_KEY": "REPLACE_WITH_YOUR_KEY",
        }
        with patch.dict(os.environ, env, clear=False):
            config = mb.AppConfig.load(argv=["--dry-run"])
            self.assertEqual(config.readwise_token, env["READWISE_TOKEN"])
            self.assertEqual(config.perplexity_api_key, "")
            self.assertEqual(config.linear_api_key, "")


if __name__ == "__main__":
    unittest.main()
