"""Knowable head-drift skips for reconcile planning."""

from __future__ import annotations

from typing import Any

from pr_lifecycle_support import SHA_RE

DRIFT_ACTIONS = frozenset({"SHA_DRIFT_REINTAKE", "REANCHOR_HEAD"})

# Public helpers are imported by pr_lifecycle_reconcile. Listing them here
# keeps file-local unused-function scans aligned with that cross-module use.
__all__ = [
    "DRIFT_ACTIONS",
    "anchor_blocked",
    "anchor_key_conflict",
    "as_drift_skip",
    "changed_head_skip",
    "drift_skip_reason",
    "ledger_keys",
]


def ledger_keys(items: list[Any]) -> set[str]:
    """Item keys already present, including terminal rows that still occupy a key."""
    keys: set[str] = set()
    for item in items:
        if isinstance(item, dict) and isinstance(item.get("key"), str):
            keys.add(item["key"])
    return keys


def anchor_key_conflict(
    item: dict[str, Any], live_head: str, taken_keys: set[str]
) -> bool:
    """True when repo#pr@live_head is incomplete or already occupied."""
    repository = item.get("repository")
    pr_number = item.get("pr")
    if not repository or pr_number is None:
        return True
    new_key = f"{repository}#{pr_number}@{live_head}"
    return new_key in taken_keys and new_key != item.get("key")


def changed_head_skip(
    item: dict[str, Any], action: dict[str, Any], taken_keys: set[str]
) -> str | None:
    """Skip reason for a moved live head. None when that head stays put."""
    live_head = str(action.get("live_head_sha") or "")
    if not live_head or live_head == item.get("head_sha"):
        return None
    if SHA_RE.fullmatch(live_head) is None:
        return "anchor_invalid_head"
    if anchor_key_conflict(item, live_head, taken_keys):
        return "anchor_key_taken"
    return None


def anchor_blocked(item: dict[str, Any], action: dict[str, Any]) -> bool:
    """Sticky security and non-bot head moves stay on their recorded anchor."""
    # REVIEW_SECURITY and human-authored packets are not silently re-intaken.
    if action.get("action") not in DRIFT_ACTIONS:
        return False
    if item.get("guardrail_outcome") == "REVIEW_SECURITY":
        return True
    return item.get("author_type") != "BOT"


def drift_skip_reason(
    item: dict[str, Any],
    action: dict[str, Any],
    taken_keys: set[str],
) -> str | None:
    """Return the apply-time skip this drift action would hit, if knowable now."""
    # Mirrors _prepare_live_head. A base-only update stays a real mutation
    # and returns None so it still consumes the cap. Sticky anchors are
    # reported even when the live head matches the recorded head.
    if action.get("action") not in DRIFT_ACTIONS:
        return None
    if anchor_blocked(item, action):
        return "sticky_anchor"
    return changed_head_skip(item, action, taken_keys)


def as_drift_skip(action: dict[str, Any], reason: str) -> dict[str, Any]:
    """Rewrite a knowable drift non-mutation into a report-only plan entry."""
    # Apply still refuses sticky, invalid, and taken anchors. Planning the
    # skip up front keeps those recurring no-ops out of the per-save cap.
    return {
        "action": "DRIFT_HEAD_SKIPPED",
        "key": action.get("key"),
        "reason": reason,
        "planned_action": action.get("action"),
        "planned_reason": action.get("reason"),
        "live_head_sha": action.get("live_head_sha"),
        "live_base_sha": action.get("live_base_sha"),
    }
