"""Stage 1 plans knowable drifted-head skips as report-only actions."""

from __future__ import annotations

import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from tests.pr_lifecycle_helpers import (  # noqa: E402
    load_reconcile_with_stubs,
    reconcile_item,
)

reconcile = load_reconcile_with_stubs()

NOW = datetime(2026, 9, 21, 18, 0, tzinfo=timezone.utc)


def _item(**overrides):
    """Ledger item fixture at the shared reconcile clock."""
    return reconcile_item(now=NOW, **overrides)


class DriftHeadSkipTests(unittest.TestCase):
    """Knowable drift non-mutations are planned as report-only skips."""

    def _collect(self, items, live):
        """Plan actions for items against one patched live PR view."""
        with mock.patch.object(reconcile, "_gh_pr_view", return_value=live):
            return reconcile.collect_actions(
                {"items": items}, {"lifecycle": {}}, now=NOW
            )

    def test_sticky_and_invalid_heads_do_not_plan_a_capped_reanchor(self):
        """Human, security, and invalid heads are planned as drift skips."""
        live_head = "c" * 40
        human = _item(
            author_type="HUMAN",
            lifecycle_state="STAGE1_INTAKE",
            guardrail_outcome="NOT_RUN",
            changed_paths=["README.md"],
            current_owner="stage1",
        )
        invalid = _item(
            pr=100,
            key="abhimehro/personal-config#100@" + "a" * 40,
            lifecycle_state="STAGE1_INTAKE",
            guardrail_outcome="NOT_RUN",
            changed_paths=["README.md"],
            current_owner="stage1",
        )
        review = _item(
            pr=101,
            key="abhimehro/personal-config#101@" + "a" * 40,
            lifecycle_state="STAGE2_QUEUED",
            guardrail_outcome="REVIEW_SECURITY",
            changed_paths=["README.md"],
        )
        actions = self._collect(
            [human, review],
            {
                "state": "OPEN",
                "headRefOid": live_head,
                "baseRefOid": "b" * 40,
            },
        )
        invalid_actions = self._collect(
            [invalid],
            {"state": "OPEN", "headRefOid": "not-a-sha", "baseRefOid": "b" * 40},
        )
        human_action = actions[0]
        review_action = actions[1]
        self.assertEqual(human_action["action"], "DRIFT_HEAD_SKIPPED")
        self.assertEqual(human_action["reason"], "sticky_anchor")
        self.assertEqual(human_action["planned_action"], "REANCHOR_HEAD")
        self.assertEqual(review_action["action"], "DRIFT_HEAD_SKIPPED")
        self.assertEqual(review_action["reason"], "sticky_anchor")
        self.assertEqual(review_action["planned_action"], "SHA_DRIFT_REINTAKE")
        self.assertEqual(invalid_actions[0]["action"], "DRIFT_HEAD_SKIPPED")
        self.assertEqual(invalid_actions[0]["reason"], "anchor_invalid_head")
        self.assertIn("DRIFT_HEAD_SKIPPED", reconcile.guards.REPORT_ONLY_ACTIONS)

    def test_taken_key_is_a_skip_and_bot_drift_still_reanchors(self):
        """A taken live-head key is a skip, and a free bot drift still re-anchors."""
        live_head = "d" * 40
        occupant = _item(
            lifecycle_state="TERMINAL",
            head_sha=live_head,
            key=f"abhimehro/personal-config#7@{live_head}",
            pr=7,
            changed_paths=["README.md"],
        )
        mover = _item(
            pr=7,
            key="abhimehro/personal-config#7@" + "a" * 40,
            head_sha="a" * 40,
            lifecycle_state="STAGE1_INTAKE",
            guardrail_outcome="NOT_RUN",
            changed_paths=["README.md"],
            current_owner="stage1",
        )
        fresh = _item(
            pr=8,
            key="abhimehro/personal-config#8@" + "a" * 40,
            lifecycle_state="STAGE1_INTAKE",
            guardrail_outcome="NOT_RUN",
            changed_paths=["README.md"],
            current_owner="stage1",
        )
        actions = self._collect(
            [occupant, mover, fresh],
            {"state": "OPEN", "headRefOid": live_head, "baseRefOid": "b" * 40},
        )
        by_pr = {}
        for action in actions:
            pr_number = str(action.get("key", "")).split("#", 1)[-1].split("@", 1)[0]
            by_pr[pr_number] = action
        # Terminal occupant is not planned. Mover collides with its key.
        self.assertNotIn(occupant["key"], [action.get("key") for action in actions])
        self.assertEqual(by_pr["7"]["action"], "DRIFT_HEAD_SKIPPED")
        self.assertEqual(by_pr["7"]["reason"], "anchor_key_taken")
        self.assertEqual(by_pr["8"]["action"], "REANCHOR_HEAD")
        self.assertNotIn("consumes_apply_cap", by_pr["8"])

    def test_bot_base_only_drift_remains_a_real_reanchor(self):
        """A bot whose head matches and whose base moved stays a real re-anchor."""
        item = _item(
            lifecycle_state="STAGE1_INTAKE",
            guardrail_outcome="NOT_RUN",
            changed_paths=["README.md"],
            current_owner="stage1",
        )
        actions = self._collect(
            [item],
            {"state": "OPEN", "headRefOid": "a" * 40, "baseRefOid": "e" * 40},
        )
        self.assertEqual([action["action"] for action in actions], ["REANCHOR_HEAD"])


if __name__ == "__main__":
    unittest.main()
