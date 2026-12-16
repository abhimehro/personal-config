"""Unit tests for pr_lifecycle_reconcile classification (no network)."""

from __future__ import annotations

import sys
import types
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from tests.pr_lifecycle_helpers import (
    load_reconcile_with_stubs,
    reconcile_item,
)

reconcile = load_reconcile_with_stubs()

NOW = datetime(2026, 9, 21, 18, 0, tzinfo=timezone.utc)


def _item(**overrides):
    return reconcile_item(now=NOW, **overrides)


_OPEN_LIVE = {"state": "OPEN", "headRefOid": "a" * 40}
_DEFAULT = object()


def _classify(item_overrides=None, live=_DEFAULT):
    overrides = {"guardrail_outcome": "NOT_RUN"}
    overrides.update(item_overrides or {})
    return reconcile.classify_item(
        _item(**overrides),
        _OPEN_LIVE if live is _DEFAULT else live,
        policy=reconcile.StalePolicy(expiry_days=7, now=NOW),
    )


class ClassifyItemTests(unittest.TestCase):
    def test_evidence_backed_live_states_go_terminal(self):
        cases = (
            (
                {"lifecycle_state": "STAGE1_INTAKE"},
                {
                    "state": "MERGED",
                    "headRefOid": "a" * 40,
                    "mergedBy": {"login": "someuser"},
                },
                "TERMINAL_MERGED",
                "MERGED_ROUTINE",
            ),
            (
                {"lifecycle_state": "STAGE2_QUEUED"},
                {
                    "state": "CLOSED",
                    "headRefOid": "a" * 40,
                    "labels": [{"name": "duplicate"}],
                },
                "TERMINAL_CLOSED",
                "CLOSED_DUPLICATE",
            ),
        )
        for overrides, live, action_name, disposition in cases:
            with self.subTest(action_name=action_name):
                action = _classify(overrides, live)
                self.assertEqual(action["action"], action_name)
                self.assertEqual(action["disposition"], disposition)

    def test_sha_drift_reintake(self):
        action = _classify(
            {"lifecycle_state": "STAGE2_QUEUED"},
            {"state": "OPEN", "headRefOid": "c" * 40},
        )
        self.assertEqual(action["action"], "SHA_DRIFT_REINTAKE")
        self.assertEqual(action["to_state"], "STAGE1_INTAKE")

    def test_stale_waiting_human_bot(self):
        action = _classify()
        self.assertEqual(action["action"], "CLOSE_STALE")
        self.assertEqual(action["disposition"], "CLOSED_STALE")

    def test_review_security_not_stale_closed(self):
        self.assertIsNone(_classify({"guardrail_outcome": "REVIEW_SECURITY"}))

    def test_fresh_waiting_human_not_stale(self):
        stamp = (NOW - timedelta(days=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.assertIsNone(_classify({"updated_at_utc": stamp}))

    def test_terminal_item_is_ignored_even_when_lookup_failed(self):
        self.assertIsNone(_classify({"lifecycle_state": "TERMINAL"}, None))

    def test_lookup_failure_is_reported_without_mutation_fields(self):
        action = _classify({"lifecycle_state": "STAGE1_INTAKE"}, None)
        self.assertEqual(action["action"], "LIVE_LOOKUP_FAILED")
        self.assertNotIn("to_state", action)

    def test_live_terminal_state_takes_precedence_over_sha_drift(self):
        action = _classify(
            {"lifecycle_state": "STAGE2_QUEUED"},
            {
                "state": "merged",
                "headRefOid": "c" * 40,
                "mergedBy": {"login": "someuser"},
            },
        )
        self.assertEqual(action["action"], "TERMINAL_MERGED")

    def test_sha_comparison_is_case_insensitive(self):
        action = _classify(
            {
                "lifecycle_state": "STAGE2_QUEUED",
                "head_sha": "abcdef" * 6 + "abcd",
            },
            {"state": "OPEN", "headRefOid": "ABCDEF" * 6 + "ABCD"},
        )
        self.assertIsNone(action)

    def test_stale_cutoff_is_exclusive(self):
        stamp = (NOW - timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.assertIsNone(_classify({"updated_at_utc": stamp}))

    def test_merged_stage3_owned_is_bounded_completion(self):
        for overrides in (
            {"lifecycle_state": "STAGE3_RECONCILIATION"},
            {"lifecycle_state": "STAGE2_QUEUED", "current_owner": "stage3"},
        ):
            with self.subTest(overrides=overrides):
                action = _classify(
                    overrides,
                    {
                        "state": "MERGED",
                        "headRefOid": "a" * 40,
                        "mergedBy": {"login": "someuser"},
                    },
                )
                self.assertEqual(action["disposition"], "MERGED_BOUNDED_COMPLETION")

    def test_merged_without_merger_evidence_routes_to_stage3_pending(self):
        action = _classify(
            {"lifecycle_state": "WAITING_HUMAN"},
            {"state": "MERGED", "headRefOid": "a" * 40},
        )
        self.assertEqual(action["action"], "TERMINAL_PENDING")
        self.assertEqual(action["to_state"], "STAGE3_RECONCILIATION")
        self.assertIsNone(action["disposition"])
        self.assertEqual(action["observed_state"], "MERGED")

    def test_closed_label_dispositions(self):
        cases = (
            ("duplicate", "CLOSED_DUPLICATE"),
            ("superseded", "CLOSED_SUPERSEDED"),
            ("stale-auto-closed", "CLOSED_STALE"),
            ("wontfix", "HUMAN_REJECTED"),
            ("declined", "HUMAN_REJECTED"),
        )
        for label, expected in cases:
            with self.subTest(label=label):
                action = _classify(
                    {"lifecycle_state": "STAGE2_QUEUED"},
                    {
                        "state": "CLOSED",
                        "headRefOid": "a" * 40,
                        "labels": [{"name": label}],
                    },
                )
                self.assertEqual(action["action"], "TERMINAL_CLOSED")
                self.assertEqual(action["disposition"], expected)

    def test_closed_without_evidence_is_closed_noop(self):
        """Record an unlabeled closed PR as CLOSED_NOOP without Stage 3 escalation."""
        for labels in (None, [], [{"name": "enhancement"}]):
            with self.subTest(labels=labels):
                live = {"state": "CLOSED", "headRefOid": "a" * 40}
                if labels is not None:
                    live["labels"] = labels
                action = _classify({"lifecycle_state": "STAGE1_INTAKE"}, live)
                self.assertEqual(action["action"], "TERMINAL_CLOSED")
                self.assertEqual(action["to_state"], "TERMINAL")
                self.assertEqual(action["disposition"], "CLOSED_NOOP")
                self.assertEqual(
                    action["evidence"],
                    {
                        "labels": [
                            label["name"]
                            for label in labels or []
                            if isinstance(label, dict)
                        ]
                    },
                )

    def test_closed_stage3_item_is_terminal_closed(self):
        """Finalize an already closed Stage 3 item as CLOSED_NOOP."""
        action = _classify(
            {"lifecycle_state": "STAGE3_RECONCILIATION"},
            {"state": "CLOSED", "headRefOid": "a" * 40},
        )
        self.assertEqual(action["action"], "TERMINAL_CLOSED")
        self.assertEqual(action["to_state"], "TERMINAL")
        self.assertEqual(action["disposition"], "CLOSED_NOOP")

    def test_prior_closed_observation_marker_does_not_prevent_terminal_close(self):
        """Finalize a closed PR even if an earlier observation marker is present."""
        action = _classify(
            {
                "lifecycle_state": "STAGE3_RECONCILIATION",
                "next_action": "Observed CLOSED unclassified: no label",
            },
            {"state": "CLOSED", "headRefOid": "a" * 40},
        )
        self.assertEqual(action["action"], "TERMINAL_CLOSED")
        self.assertEqual(action["disposition"], "CLOSED_NOOP")

    def test_closed_security_item_without_label_is_closed_unreviewed(self) -> None:
        """An unlabeled closed security hold was never reviewed → CLOSED_UNREVIEWED."""
        action = _classify(
            {
                "lifecycle_state": "STAGE3_RECONCILIATION",
                "next_action": "Stage 3 classification required.",
                "guardrail_outcome": "REVIEW_SECURITY",
            },
            {"state": "CLOSED", "headRefOid": "c" * 40},
        )
        self.assertEqual(action["action"], "TERMINAL_CLOSED")
        self.assertEqual(action["to_state"], "TERMINAL")
        self.assertEqual(action["disposition"], "CLOSED_UNREVIEWED")

    def test_closed_observed_marker_security_item_sweeps_to_unreviewed(self) -> None:
        """Sweep a stuck 'Observed CLOSED unclassified' security item to terminal."""
        action = _classify(
            {
                "lifecycle_state": "STAGE3_RECONCILIATION",
                "next_action": "Observed CLOSED unclassified: no disposition-bearing label",
                "guardrail_outcome": "REVIEW_SECURITY",
            },
            {"state": "CLOSED", "headRefOid": "c" * 40},
        )
        self.assertEqual(action["action"], "TERMINAL_CLOSED")
        self.assertEqual(action["disposition"], "CLOSED_UNREVIEWED")

    def test_unlabeled_closed_human_pr_is_bookkeeping_despite_sha_drift(self):
        action = _classify(
            {"author_type": "HUMAN", "guardrail_outcome": "NOT_RUN"},
            {"state": "CLOSED", "headRefOid": "c" * 40, "labels": []},
        )
        self.assertEqual(action["action"], "TERMINAL_CLOSED")
        self.assertEqual(action["disposition"], "CLOSED_NOOP")
        self.assertEqual(action["to_state"], "TERMINAL")

    def test_unlabeled_closed_security_pr_is_closed_unreviewed(self):
        action = _classify(
            {
                "guardrail_outcome": "REVIEW_SECURITY",
                "lifecycle_state": "STAGE1_INTAKE",
                "current_owner": "stage1",
                "next_owner": "stage1",
            },
            {"state": "CLOSED", "headRefOid": "c" * 40, "labels": []},
        )
        self.assertEqual(action["action"], "TERMINAL_CLOSED")
        self.assertEqual(action["to_state"], "TERMINAL")
        self.assertEqual(action["disposition"], "CLOSED_UNREVIEWED")

    def test_closed_state_with_merged_at_is_not_closed_unreviewed(self):
        """mergedAt is authoritative: a CLOSED PR that merged is not unreviewed."""
        action = _classify(
            {
                "guardrail_outcome": "REVIEW_SECURITY",
                "lifecycle_state": "STAGE1_INTAKE",
                "current_owner": "stage1",
                "next_owner": "stage1",
            },
            {
                "state": "CLOSED",
                "mergedAt": "2026-10-01T00:00:00Z",
                "headRefOid": "c" * 40,
                "labels": [],
            },
        )
        self.assertEqual(action["action"], "TERMINAL_PENDING")
        self.assertNotEqual(action.get("disposition"), "CLOSED_UNREVIEWED")

    def test_stale_close_requires_parseable_bot_packet(self):
        cases = (
            {"author_type": "HUMAN"},
            {"lifecycle_state": "STAGE2_QUEUED"},
            {"updated_at_utc": "not-a-timestamp"},
            {"updated_at_utc": "2026-09-01T00:00:00+00:00"},
        )
        for overrides in cases:
            with self.subTest(overrides=overrides):
                self.assertIsNone(_classify(overrides))


def _transition_effect(event, projected):
    projected.update(
        revision=event["resulting_item_revision"],
        lifecycle_state=event["to_state"],
        current_owner=event["to_owner"],
        next_owner=event["next_owner"],
        terminal_disposition=event["terminal_disposition"],
    )
    projected["handoffs"].append(event["event_id"])


def _apply_with_mocks(ledger, item, action):
    with (
        mock.patch.object(
            reconcile.ledger_mod, "apply_transition", side_effect=_transition_effect
        ),
        mock.patch.object(reconcile, "_event_id", return_value="evt-fixed"),
    ):
        with mock.patch.object(reconcile, "_utc_now", return_value=NOW):
            return reconcile.apply_action_to_ledger(ledger, item, action)


class ReconcileHelpersTests(unittest.TestCase):
    def test_collect_actions_skips_invalid_and_terminal_items_and_honors_limit(self):
        ledger = {
            "items": [
                "invalid",
                _item(key="terminal", lifecycle_state="TERMINAL"),
                _item(key="first", lifecycle_state="STAGE1_INTAKE"),
                _item(key="second", lifecycle_state="STAGE2_QUEUED", pr=98),
            ]
        }
        live = {"state": "CLOSED", "headRefOid": "a" * 40}
        with mock.patch.object(reconcile, "_gh_pr_view", return_value=live) as view:
            actions = reconcile.collect_actions(
                ledger,
                {"lifecycle": {"packet_expiry_close_days": 7}},
                now=NOW,
                limit=1,
            )
        self.assertEqual([action["key"] for action in actions], ["first"])
        view.assert_called_once_with("abhimehro/personal-config", 99)

    def test_items_without_identity_are_not_deduped(self):
        """Items lacking repository/pr keep the per-item path (Octopus)."""
        ledger = {
            "items": [
                _item(key="a", repository=None, pr=None),
                _item(key="b", repository=None, pr=None),
            ]
        }
        actions, losers = reconcile._duplicate_terminal_actions(ledger["items"])
        self.assertEqual(actions, [])
        self.assertEqual(losers, set())

    def test_duplicate_items_terminate_stale_copy_once(self):
        """Two nonterminal items for one PR: stale copy → CLOSED_DUPLICATE."""
        ledger = {
            "items": [
                _item(
                    key="repo#1@new",
                    lifecycle_state="WAITING_HUMAN",
                    current_owner="human",
                    revision=3,
                    pr=42,
                ),
                _item(
                    key="repo#1@old",
                    lifecycle_state="STAGE1_INTAKE",
                    revision=1,
                    pr=42,
                ),
                _item(key="repo#2@only", lifecycle_state="STAGE1_INTAKE", pr=43),
            ]
        }
        config = {"lifecycle": {"packet_expiry_close_days": 7}}
        open_live = {"state": "OPEN", "headRefOid": "a" * 40}
        with mock.patch.object(reconcile, "_gh_pr_view", return_value=open_live):
            actions = reconcile.collect_actions(ledger, config, now=NOW)
        dup = [a for a in actions if a["action"] == "TERMINAL_DUPLICATE"]
        self.assertEqual([a["key"] for a in dup], ["repo#1@old"])
        self.assertEqual(dup[0]["to_state"], "TERMINAL")
        self.assertEqual(dup[0]["disposition"], "CLOSED_DUPLICATE")
        self.assertNotIn(
            "repo#1@old",
            [a["key"] for a in actions if a["action"] != "TERMINAL_DUPLICATE"],
        )
        # Idempotent: once the loser is TERMINAL the next collect emits nothing.
        ledger["items"][1]["lifecycle_state"] = "TERMINAL"
        with mock.patch.object(reconcile, "_gh_pr_view", return_value=open_live):
            again = reconcile.collect_actions(ledger, config, now=NOW)
        self.assertEqual([a for a in again if a["action"] == "TERMINAL_DUPLICATE"], [])

    def test_build_transition_event_preserves_revision_and_owner_contract(self):
        action = {
            "to_state": "TERMINAL",
            "disposition": "CLOSED_NOOP",
            "reason": "closed upstream",
        }
        with mock.patch.object(reconcile, "_event_id", return_value="evt-fixed"):
            with mock.patch.object(reconcile, "_utc_now", return_value=NOW):
                event = reconcile.build_transition_event(
                    _item(lifecycle_state="STAGE2_QUEUED", current_owner="stage2"),
                    action,
                    kind="TERMINAL",
                )
        self.assertEqual(event["event_id"], "evt-fixed")
        self.assertEqual(event["expected_item_revision"], 1)
        self.assertEqual(event["resulting_item_revision"], 2)
        self.assertEqual(event["to_owner"], "none")
        self.assertEqual(event["next_owner"], "none")
        self.assertEqual(event["created_at_utc"], "2026-09-21T18:00:00Z")

    def test_apply_sha_drift_action_updates_projection_and_records_event(self):
        ledger = {"ledger_revision": 4, "events": []}
        item = _item(lifecycle_state="STAGE2_QUEUED", current_owner="stage2")
        action = {
            "action": "SHA_DRIFT_REINTAKE",
            "to_state": "STAGE1_INTAKE",
            "disposition": None,
            "reason": "head changed",
            "live_head_sha": "c" * 40,
        }
        old_key = item["key"]
        prior = {
            "event_id": "evt-prior",
            "item_key": old_key,
            "idempotency_key": f"{old_key}:evt-prior",
        }
        ledger["events"] = [prior]
        ledger["stage2_work_items"] = [{"source_item_key": old_key}]
        event = _apply_with_mocks(ledger, item, action)
        live_head = "c" * 40
        self.assertEqual(item["revision"], 2)
        self.assertTrue(item["key"].endswith(live_head))
        self.assertEqual(item["head_sha"], live_head)
        self.assertEqual(prior["item_key"], item["key"])
        self.assertEqual(prior["idempotency_key"], f"{item['key']}:evt-prior")
        self.assertEqual(ledger["stage2_work_items"][0]["source_item_key"], item["key"])
        self.assertEqual(event["item_key"], item["key"])
        self.assertEqual(item["lifecycle_state"], "STAGE1_INTAKE")
        self.assertEqual(item["current_owner"], "stage1")
        self.assertEqual(item["handoffs"], ["evt-fixed"])
        self.assertIn(live_head, item["next_action"])
        self.assertEqual(ledger["ledger_revision"], 5)
        self.assertIs(ledger["events"][1], event)

    def test_apply_terminal_pending_handoffs_to_stage3_with_marker(self):
        """Handoff an unclassified terminal observation to Stage 3 with its marker."""
        ledger = {"ledger_revision": 4, "events": []}
        item = _item(lifecycle_state="WAITING_HUMAN", current_owner="human")
        action = {
            "action": "TERMINAL_PENDING",
            "to_state": "STAGE3_RECONCILIATION",
            "disposition": None,
            "observed_state": "MERGED",
            "reason": "closed without classifying evidence",
        }
        event = _apply_with_mocks(ledger, item, action)
        self.assertEqual(event["kind"], "HANDOFF")
        self.assertEqual(item["lifecycle_state"], "STAGE3_RECONCILIATION")
        self.assertEqual(item["current_owner"], "stage3")
        self.assertIsNone(item["terminal_disposition"])
        self.assertIn("Observed MERGED unclassified", item["next_action"])
        self.assertEqual(ledger["events"], [event])

    def test_apply_terminal_observed_notes_in_place_without_event(self):
        ledger = {"ledger_revision": 4, "events": []}
        item = _item(lifecycle_state="STAGE3_RECONCILIATION", current_owner="stage3")
        action = {
            "action": "TERMINAL_OBSERVED",
            "observed_state": "MERGED",
            "reason": "Observed MERGED unclassified: mergedBy unavailable",
        }
        with mock.patch.object(reconcile, "_utc_now", return_value=NOW):
            result = reconcile.apply_action_to_ledger(ledger, item, action)
        self.assertIsNone(result["event_id"])
        self.assertEqual(item["revision"], 1)
        self.assertEqual(item["lifecycle_state"], "STAGE3_RECONCILIATION")
        self.assertIn("Observed MERGED unclassified", item["next_action"])
        self.assertEqual(ledger["events"], [])
        self.assertEqual(ledger["ledger_revision"], 5)

    def test_reanchor_rekeys_without_revision_bump(self):
        ledger = {"ledger_revision": 4, "events": [], "items": []}
        item = _item(lifecycle_state="STAGE1_INTAKE", current_owner="stage1")
        ledger["items"].append(item)
        action = {
            "action": "REANCHOR_HEAD",
            "live_head_sha": "d" * 40,
            "live_base_sha": "e" * 40,
        }
        with mock.patch.object(reconcile, "_utc_now", return_value=NOW):
            result = reconcile.apply_action_to_ledger(ledger, item, action)
        self.assertIsNone(result["event_id"])
        self.assertEqual(item["revision"], 1)
        self.assertEqual(item["head_sha"], "d" * 40)
        self.assertTrue(item["key"].endswith("d" * 40))
        self.assertEqual(item["base_sha"], "e" * 40)
        self.assertEqual(ledger["events"], [])
        self.assertEqual(ledger["ledger_revision"], 5)

    def test_apply_one_skips_sticky_and_taken_anchors(self):
        sticky = _item(
            pr=101,
            key="abhimehro/personal-config#101@" + "a" * 40,
            guardrail_outcome="REVIEW_SECURITY",
            author_type="BOT",
        )
        human = _item(
            pr=102,
            key="abhimehro/personal-config#102@" + "a" * 40,
            author_type="HUMAN",
            guardrail_outcome="HOLD_EVIDENCE",
        )
        occupied_head = "f" * 40
        mover = _item(
            pr=103,
            key="abhimehro/personal-config#103@" + "a" * 40,
            lifecycle_state="STAGE1_INTAKE",
            current_owner="stage1",
        )
        occupant = _item(
            pr=103,
            key=f"abhimehro/personal-config#103@{occupied_head}",
            head_sha=occupied_head,
        )
        ledger = {
            "ledger_revision": 4,
            "events": [],
            "items": [sticky, human, mover, occupant],
        }
        items_by_key = {item["key"]: item for item in ledger["items"]}
        sticky_action = {
            "action": "SHA_DRIFT_REINTAKE",
            "key": sticky["key"],
            "to_state": "STAGE1_INTAKE",
            "live_head_sha": "1" * 40,
        }
        human_action = {
            "action": "REANCHOR_HEAD",
            "key": human["key"],
            "live_head_sha": "2" * 40,
        }
        taken_action = {
            "action": "REANCHOR_HEAD",
            "key": mover["key"],
            "live_head_sha": occupied_head,
        }
        self.assertIsNone(reconcile._apply_one(ledger, sticky_action, items_by_key))
        self.assertEqual(sticky_action["skipped"], "sticky_anchor")
        self.assertTrue(sticky["key"].endswith("a" * 40))
        self.assertIsNone(reconcile._apply_one(ledger, human_action, items_by_key))
        self.assertEqual(human_action["skipped"], "sticky_anchor")
        self.assertIsNone(reconcile._apply_one(ledger, taken_action, items_by_key))
        self.assertEqual(taken_action["skipped"], "anchor_key_taken")
        self.assertEqual(mover["head_sha"], "a" * 40)

    def test_gh_pr_view_handles_success_bad_json_and_command_failure(self):
        # Success path uses two gh calls: pr view --json (no baseRefOid) then
        # REST api for base.sha, mapped into payload["baseRefOid"].
        # Fail closed (None) if either call fails.
        view_ok = types.SimpleNamespace(
            returncode=0,
            stdout='{"state": "OPEN", "headRefOid": "abc"}',
        )
        base_ok = types.SimpleNamespace(returncode=0, stdout="def456\n")
        with mock.patch.object(
            reconcile.subprocess, "run", side_effect=[view_ok, base_ok]
        ) as run:
            payload = reconcile._gh_pr_view("owner/repo", 7)
            self.assertEqual(payload["headRefOid"], "abc")
            self.assertEqual(payload["baseRefOid"], "def456")
            self.assertEqual(run.call_count, 2)
            self.assertNotIn("baseRefOid", run.call_args_list[0].args[0][6])
            self.assertIn("repos/owner/repo/pulls/7", run.call_args_list[1].args[0])

        # View fails (returncode / bad json / non-dict) → None
        for completed in (
            types.SimpleNamespace(returncode=1, stdout=""),
            types.SimpleNamespace(returncode=0, stdout="not-json"),
            types.SimpleNamespace(returncode=0, stdout="[]"),
        ):
            with (
                self.subTest(completed=completed),
                mock.patch.object(reconcile.subprocess, "run", return_value=completed),
            ):
                self.assertIsNone(reconcile._gh_pr_view("owner/repo", 7))

        with mock.patch.object(reconcile.subprocess, "run", side_effect=OSError):
            self.assertIsNone(reconcile._gh_pr_view("owner/repo", 7))

        # Base REST fails / empty → fail closed None (view already succeeded)
        base_fail = types.SimpleNamespace(returncode=1, stdout="")
        base_empty = types.SimpleNamespace(returncode=0, stdout="\n")
        for base_resp in (base_fail, base_empty):
            with (
                self.subTest(base=base_resp),
                mock.patch.object(
                    reconcile.subprocess,
                    "run",
                    side_effect=[view_ok, base_resp],
                ),
            ):
                self.assertIsNone(reconcile._gh_pr_view("owner/repo", 7))

        with mock.patch.object(
            reconcile.subprocess,
            "run",
            side_effect=[view_ok, OSError("boom")],
        ):
            self.assertIsNone(reconcile._gh_pr_view("owner/repo", 7))

    def test_close_stale_github_validates_identity_and_runs_all_steps(self):
        self.assertEqual(
            reconcile._close_stale_github({}),
            (["skip github close: missing repository/pr"], False),
        )
        completed = [
            types.SimpleNamespace(returncode=0),
            types.SimpleNamespace(returncode=1),
            types.SimpleNamespace(returncode=2),
        ]
        live = {"state": "OPEN", "headRefOid": "a" * 40}
        with (
            mock.patch.object(reconcile, "_gh_pr_view", return_value=live),
            mock.patch.object(
                reconcile.subprocess, "run", side_effect=completed
            ) as command,
        ):
            steps, confirmed = reconcile._close_stale_github(
                {"repository": "owner/repo", "pr": 7, "head_sha": "a" * 40}
            )
        self.assertEqual(steps, ["comment exit=0", "label exit=1", "close exit=2"])
        self.assertFalse(confirmed)
        self.assertEqual(
            [call.args[0][2] for call in command.call_args_list],
            ["comment", "edit", "close"],
        )


class DriftHeadSkipTests(unittest.TestCase):
    """Knowable drift non-mutations are planned as report-only skips."""

    def _collect(self, items, live):
        with mock.patch.object(reconcile, "_gh_pr_view", return_value=live):
            return reconcile.collect_actions(
                {"items": items}, {"lifecycle": {}}, now=NOW
            )

    def test_sticky_and_invalid_heads_do_not_plan_a_capped_reanchor(self):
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
