"""Tests for reconcile apply guards: inventory abort, per-save cap, CAS replan."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import pr_lifecycle_reconcile as reconcile  # noqa: E402
import pr_lifecycle_reconcile_guards as guards  # noqa: E402
from pr_lifecycle_github_http import OPERATOR_CONFLICT, CasError  # noqa: E402

CONFIG = yaml.safe_load((ROOT / "tasks/pr-review-agent.config.yaml").read_text())


def _rows(action: str, prefix: str, count: int) -> list[dict[str, Any]]:
    """Build count plan rows with stable string ids."""
    return [{"action": action, "id": f"{prefix}{index}"} for index in range(count)]


def _row_ids(prefix: str, count: int) -> list[str]:
    """Ids prefix0 through prefix{count-1}."""
    return [f"{prefix}{index}" for index in range(count)]


def _ids_named(actions: list[dict[str, Any]], name: str) -> list[Any]:
    """Ids of rows whose action name matches."""
    return [row["id"] for row in actions if row["action"] == name]


def _plan(actions, inventory_failed=None):
    return (
        {
            "dry_run": False,
            "ledger_revision": 1,
            "action_count": len(actions),
            "actions": actions,
            "ingest_count": 0,
            "terminal_but_open_count": 0,
            "inventory_failed": inventory_failed or [],
        },
        {"items": [], "events": []},
        actions,
    )


class SelectBatchTest(unittest.TestCase):
    def test_terminal_first_and_cap_excludes_report_only(self):
        actions = [
            {"action": "INGEST_OPEN_PR", "id": 1},
            {"action": "REANCHOR_HEAD", "id": 2},
            {"action": "PATH_BACKFILL_FAILED", "id": 3},
            {"action": "TERMINAL_MERGED", "id": 4},
            {"action": "CLOSE_STALE", "id": 5},
            {"action": "TERMINAL_CLOSED", "id": 6},
        ]
        selected, deferred = guards.select_batch(actions, 3)
        self.assertEqual([a["id"] for a in selected], [3, 4, 6, 5])
        # Intake (id 1) sorts ahead of head-drift re-anchors (id 2).
        self.assertEqual([a["id"] for a in deferred], [1, 2])

    def test_ingest_sorts_ahead_of_real_head_drift(self):
        """New open-PR intake sorts ahead of a real head-drift re-anchor."""
        actions = [
            {"action": "REANCHOR_HEAD", "id": "drift"},
            {"action": "SHA_DRIFT_REINTAKE", "id": "reintake"},
            {"action": "INGEST_OPEN_PR", "id": "new"},
            {"action": "BACKFILL_PATHS", "id": "paths"},
        ]
        selected, deferred = guards.select_batch(actions, 10)
        self.assertEqual(
            [action["id"] for action in selected],
            ["new", "drift", "reintake", "paths"],
        )
        self.assertEqual(deferred, [])

    def test_reanchor_sorts_ahead_of_backfill_and_sentinel_hold(self):
        """A live head move is applied before companions that stamp the old row."""
        actions = [
            {"action": "BACKFILL_PATHS", "id": "paths"},
            {"action": "HOLD_SENTINEL_SECURITY", "id": "hold"},
            {"action": "REANCHOR_HEAD", "id": "drift"},
            {"action": "INGEST_OPEN_PR", "id": "new"},
        ]
        selected, deferred = guards.select_batch(actions, 10)
        self.assertEqual(
            [action["id"] for action in selected],
            ["new", "drift", "paths", "hold"],
        )
        self.assertEqual(deferred, [])

    def test_cap_keeps_reanchor_when_backfill_would_cross_the_boundary(self):
        """A one-slot cap saves the re-anchor and defers the path backfill."""
        actions = [
            {"action": "BACKFILL_PATHS", "id": "paths"},
            {"action": "HOLD_SENTINEL_SECURITY", "id": "hold"},
            {"action": "REANCHOR_HEAD", "id": "drift"},
        ]
        selected, deferred = guards.select_batch(actions, 1)
        self.assertEqual([action["id"] for action in selected], ["drift"])
        self.assertEqual([action["id"] for action in deferred], ["paths", "hold"])

    def test_drift_head_skips_do_not_consume_cap(self):
        """Report-only drift skips leave the apply cap for new open PRs."""
        # Real drift is listed first so a stable pre-sort would have filled the cap.
        selected, deferred = guards.select_batch(
            _rows("REANCHOR_HEAD", "r", 5)
            + _rows("DRIFT_HEAD_SKIPPED", "s", 60)
            + _rows("INGEST_OPEN_PR", "i", 60),
            60,
        )
        self.assertEqual(_ids_named(deferred, "REANCHOR_HEAD"), _row_ids("r", 5))
        self.assertEqual(_ids_named(selected, "INGEST_OPEN_PR"), _row_ids("i", 60))
        self.assertEqual(len(_ids_named(selected, "DRIFT_HEAD_SKIPPED")), 60)

    def test_real_head_drift_still_consumes_cap(self):
        """A real head re-anchor still consumes one apply-cap slot."""
        actions = [{"action": "REANCHOR_HEAD", "id": index} for index in range(61)]
        selected, deferred = guards.select_batch(actions, 60)
        self.assertEqual(len(selected), 60)
        self.assertEqual([action["id"] for action in deferred], [60])

    def test_cap_env_and_floor(self):
        with mock.patch.dict("os.environ", {"PR_LIFECYCLE_MAX_APPLY": "7"}):
            self.assertEqual(guards.max_apply_from_env(), 7)
        with mock.patch.dict("os.environ", {"PR_LIFECYCLE_MAX_APPLY": "x"}):
            self.assertEqual(guards.max_apply_from_env(), guards.DEFAULT_MAX_APPLY)
        self.assertEqual(guards.max_apply_from_env(0), 1)

    def test_backoff_grows(self):
        mid = lambda: 0.5  # noqa: E731
        self.assertEqual(guards.backoff_seconds(1, rng=mid), 20.0)
        self.assertEqual(guards.backoff_seconds(3, rng=mid), 80.0)


class RunReconcileGuardTest(unittest.TestCase):
    def _run(self, plans, commit_side_effect=None, **kw):
        out = {}
        with (
            mock.patch.object(reconcile, "load_yaml", return_value=CONFIG),
            mock.patch.object(reconcile, "_build_plan", side_effect=plans) as build,
            mock.patch.object(reconcile, "_apply_actions", return_value=[]) as apply_,
            mock.patch.object(reconcile, "_apply_ingest_actions", return_value=[]),
            mock.patch.object(reconcile, "dump_ledger", return_value="x: 1\n"),
            mock.patch.object(
                reconcile.cas, "run_commit", side_effect=commit_side_effect
            ) as commit,
            mock.patch.object(guards, "sleep") as sleep,
            mock.patch.object(
                reconcile, "_emit", side_effect=lambda p, _j: out.update(p)
            ),
        ):
            env = {"PR_LIFECYCLE_MAX_APPLY": str(kw.pop("max_apply", 60))}
            with mock.patch.dict("os.environ", env):
                rc = reconcile.run_reconcile(
                    apply=True, limit=None, json_out=True, **kw
                )
        return rc, out, build, apply_, commit, sleep

    def test_inventory_failure_aborts_before_mutation(self):
        failed = [{"action": "INVENTORY_FAILED", "repository": "a/b", "reason": "x"}]
        rc, out, _b, apply_, commit, _s = self._run(
            [_plan([{"action": "TERMINAL_CLOSED"}] + failed, failed)]
        )
        self.assertEqual(rc, guards.INVENTORY_ABORT_EXIT)
        self.assertEqual(out["aborted"], "INVENTORY_FAILED")
        apply_.assert_not_called()
        commit.assert_not_called()

    def test_new_prs_selected_when_drift_skips_fill_a_naive_cap(self):
        """A full cap of drift skips still selects every new open PR."""
        rc, out, _build, apply_, _commit, _sleep = self._run(
            [
                _plan(
                    _rows("REANCHOR_HEAD", "r", 5)
                    + _rows("DRIFT_HEAD_SKIPPED", "s", 60)
                    + _rows("INGEST_OPEN_PR", "i", 60)
                )
            ],
            commit_side_effect=[{"commit_sha": "c"}],
        )
        self.assertEqual(rc, 0)
        self.assertEqual(out["deferred_count"], 5)
        selected = apply_.call_args.args[1]
        self.assertEqual(_ids_named(selected, "INGEST_OPEN_PR"), _row_ids("i", 60))
        self.assertEqual(len(_ids_named(selected, "DRIFT_HEAD_SKIPPED")), 60)
        self.assertEqual(_ids_named(selected, "REANCHOR_HEAD"), [])

    def test_cap_defers_remainder(self):
        actions = [{"action": "TERMINAL_CLOSED"} for _ in range(5)]
        rc, out, _b, apply_, commit, _s = self._run(
            [_plan(actions)], commit_side_effect=[{"commit_sha": "c"}], max_apply=2
        )
        self.assertEqual(rc, 0)
        self.assertEqual(out["deferred_count"], 3)
        self.assertEqual(len(apply_.call_args.args[1]), 2)
        commit.assert_called_once()

    def test_conflict_replans_then_succeeds(self):
        conflict = CasError(OPERATOR_CONFLICT)
        rc, out, build, _a, commit, sleep = self._run(
            [_plan([]), _plan([])],
            commit_side_effect=[conflict, {"commit_sha": "c"}],
        )
        self.assertEqual(rc, 0)
        self.assertEqual(build.call_count, 2)
        self.assertEqual(commit.call_count, 2)
        self.assertEqual(out["cas_attempt"], 2)
        sleep.assert_called_once()

    def test_conflict_exhausted(self):
        conflict = CasError(OPERATOR_CONFLICT)
        rc, out, build, _a, _c, sleep = self._run(
            [_plan([]) for _ in range(3)], commit_side_effect=[conflict] * 3
        )
        self.assertEqual(rc, guards.CAS_CONFLICT_EXIT)
        self.assertEqual(out["aborted"], "CAS_CONFLICT_EXHAUSTED")
        self.assertEqual(build.call_count, 3)
        self.assertEqual(sleep.call_count, 2)

    def test_non_conflict_cas_error_propagates(self):
        with self.assertRaises(CasError):
            self._run([_plan([])], commit_side_effect=[CasError("OTHER")])


if __name__ == "__main__":
    unittest.main()
