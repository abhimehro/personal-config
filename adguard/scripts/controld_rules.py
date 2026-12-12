"""Read Control D rule exports for AdGuard's domain lists."""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path

logger = logging.getLogger(__name__)

READ_FAILED = object()
CUSTOM_FILTER_FILENAME = "Consolidated-Denylist-Filter.txt"

_LABEL = r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
_DOMAIN = re.compile(rf"(?:{_LABEL}\.)+{_LABEL}")


def load_json_file(filepath: str | Path) -> object:
    """Parse UTF-8 JSON, returning READ_FAILED when reading or decoding fails."""
    try:
        with open(filepath, "r", encoding="utf-8") as source:
            return json.load(source)
    except (OSError, ValueError, RecursionError) as error:
        # ValueError covers invalid UTF-8, invalid JSON, and oversized JSON integers.
        logger.warning("Error reading %s (%s)", filepath, type(error).__name__)
        return READ_FAILED


def rules_from_data(data: object, filepath: str | Path) -> list[object]:
    """Return rules only from a JSON object with a rules array."""
    # A read failure was already logged; decoded JSON null still needs validation.
    if data is READ_FAILED:
        return []
    if isinstance(data, dict):
        rules = data.get("rules")
        if isinstance(rules, list):
            return rules
    logger.warning("Ignoring %s: expected a JSON object with a rules array", filepath)
    return []


def is_plain_domain(domain: str) -> bool:
    """Accept dotted ASCII hostnames (including IDN A-labels), not IP literals."""
    return (
        len(domain) <= 253
        and _DOMAIN.fullmatch(domain) is not None
        and not domain.rsplit(".", 1)[-1].isdigit()
    )


def _matches_action(action: object, expected: int | None) -> bool:
    if not isinstance(action, dict):
        return expected is None
    status = action.get("status", 1)
    # Do not activate a disabled or malformed status; older exports omit it.
    if type(status) is not int or status != 1:
        return False
    code = action.get("do")
    # JSON booleans and floats compare equal to 0 or 1 in Python.
    return expected is None or (type(code) is int and code == expected)


def _domain_for_rule(rule: object, action_filter: int | None) -> str | None:
    if not isinstance(rule, dict):
        return None
    domain = rule.get("PK")
    # SECURITY: Only literal domains may reach the writers, never rule syntax.
    if not isinstance(domain, str) or not is_plain_domain(domain):
        return None
    if not _matches_action(rule.get("action"), action_filter):
        return None
    return domain


def extract_domains_from_rules(
    rules: list[object],
    action_filter: int | None = None,
    *,
    source: str | Path | None = None,
) -> list[str]:
    """Keep valid domains in order and report how many rules were skipped."""
    domains = [
        domain
        for rule in rules
        if (domain := _domain_for_rule(rule, action_filter)) is not None
    ]
    skipped = len(rules) - len(domains)
    if source is not None and skipped:
        logger.warning(
            "%s: skipped %d of %d rules (malformed, disabled, non-literal, or outside the selected action)",
            source,
            skipped,
            len(rules),
        )
    return domains


def extract_domains_from_file(
    filepath: str | Path, action_filter: int | None = None
) -> list[str]:
    """Read the domains from one file, ignoring malformed input."""
    rules = rules_from_data(load_json_file(filepath), filepath)
    return extract_domains_from_rules(rules, action_filter, source=filepath)
