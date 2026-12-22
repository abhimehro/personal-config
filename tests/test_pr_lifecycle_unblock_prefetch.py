"""Unit tests for comment prefetching during a repository unblock scan."""

from __future__ import annotations

import json
import subprocess
import unittest
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Lock
from typing import Any
from unittest import mock

from tests.pr_lifecycle_helpers import (
    UNBLOCK_CONFIG,
    UNBLOCK_REPO,
    UNBLOCK_SETTINGS,
    make_unblock_pr,
    unblock,
)


def _conflicting_pr(number: int, **overrides: object) -> dict[str, Any]:
    return make_unblock_pr(
        number=number,
        url=f"https://github.com/{UNBLOCK_REPO}/pull/{number}",
        author={"login": "dependabot[bot]", "type": "Bot"},
        mergeable="CONFLICTING",
        **overrides,
    )


def _scan(
    prs: list[dict[str, Any]],
    run: Callable[..., subprocess.CompletedProcess[str]],
    *,
    exclusions: frozenset[tuple[str | None, int]] = frozenset(),
) -> tuple[list[dict[str, Any]], int]:
    spec = unblock._ScanSpec(
        repo=UNBLOCK_REPO,
        prs=prs,
        ledger={"items": []},
        policy=unblock.identity_policy_from_config(UNBLOCK_CONFIG),
        settings=UNBLOCK_SETTINGS,
        exclusions=exclusions,
    )
    return unblock._scan_repo(spec, run=run)


def _comments_response(
    cmd: list[str], **_kwargs: object
) -> subprocess.CompletedProcess[str]:
    number = cmd[-1].split("/")[-2]
    payload = [[{"user": {"login": "reviewer"}, "body": f"history for {number}"}]]
    return subprocess.CompletedProcess(cmd, 0, json.dumps(payload), "")


class UnblockCommentPrefetchTests(unittest.TestCase):
    def test_prefetches_in_parallel_before_routing_in_input_order(self) -> None:
        complete = _conflicting_pr(5)
        first = _conflicting_pr(9, commentsTotalCount=1)
        excluded = _conflicting_pr(7, commentsTotalCount=1)
        second = _conflicting_pr(2, commentsTotalCount=1)
        endpoints = [
            f"repos/{UNBLOCK_REPO}/issues/{number}/comments" for number in (9, 2)
        ]
        arrived = Barrier(2, timeout=5)
        requested = []
        lock = Lock()

        def run(cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
            self.assertIn(cmd[-1], endpoints)
            with lock:
                requested.append(cmd[-1])
            # Both requests must be in flight together. Bound the wait so a
            # regression to serial fetching fails promptly.
            arrived.wait()
            return _comments_response(cmd)

        route_pr = unblock.route_pr

        def route_after_prefetch(
            pr: dict[str, Any], args: unblock._RouteArgs
        ) -> list[dict[str, Any]]:
            for fetched_pr in (first, second):
                self.assertEqual(
                    [comment["body"] for comment in fetched_pr["comments"]],
                    [f"history for {fetched_pr['number']}"],
                )
            return route_pr(pr, args)

        with mock.patch.object(unblock, "route_pr", side_effect=route_after_prefetch):
            actions, fetched = _scan(
                [complete, first, excluded, second],
                run,
                exclusions=frozenset({(UNBLOCK_REPO, 7)}),
            )

        self.assertCountEqual(requested, endpoints)
        self.assertEqual(fetched, 2)
        self.assertEqual([action["pr"] for action in actions], [5, 9, 2])

    def test_worker_cap_still_allows_every_eligible_pr_to_be_fetched(self) -> None:
        prs = [_conflicting_pr(n, commentsTotalCount=1) for n in range(1, 10)]
        with mock.patch.object(
            unblock.concurrent.futures, "ThreadPoolExecutor", wraps=ThreadPoolExecutor
        ) as executor:
            actions, fetched = _scan(prs, _comments_response)

        executor.assert_called_once_with(max_workers=8)
        self.assertEqual(fetched, 9)
        self.assertEqual(
            [pr["comments"][0]["body"] for pr in prs],
            [f"history for {n}" for n in range(1, 10)],
        )
        self.assertEqual([action["pr"] for action in actions], list(range(1, 10)))

    def test_no_fetch_still_normalizes_comments_and_flags_invalid_count(self) -> None:
        complete = _conflicting_pr(1, comments=None)
        invalid = _conflicting_pr(2, comments="malformed", commentsTotalCount=True)
        run = mock.Mock()

        with mock.patch.object(
            unblock.concurrent.futures, "ThreadPoolExecutor"
        ) as pool:
            actions, fetched = _scan([complete, invalid], run)

        pool.assert_not_called()
        run.assert_not_called()
        self.assertEqual(fetched, 0)
        self.assertEqual(complete["comments"], [])
        self.assertEqual(invalid["comments"], [])
        self.assertTrue(invalid["comments_incomplete"])
        self.assertEqual(
            [(action["pr"], action["action"]) for action in actions],
            [(1, "TRIGGER"), (2, "TRIGGER_SKIPPED")],
        )

    def test_failed_fetch_does_not_retry_or_block_other_prs(self) -> None:
        failed = _conflicting_pr(1, commentsTotalCount=1)
        complete = _conflicting_pr(2, commentsTotalCount=1)
        requested = []
        lock = Lock()

        def run(cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
            with lock:
                requested.append(cmd[-1])
            if cmd[-1] == f"repos/{UNBLOCK_REPO}/issues/1/comments":
                return subprocess.CompletedProcess(cmd, 1, "", "rate limited")
            return _comments_response(cmd)

        actions, fetched = _scan([failed, complete], run)

        self.assertCountEqual(
            requested,
            [f"repos/{UNBLOCK_REPO}/issues/{n}/comments" for n in (1, 2)],
        )
        self.assertEqual(fetched, 2)
        self.assertTrue(failed["comments_incomplete"])
        self.assertEqual(
            [(action["pr"], action["action"]) for action in actions],
            [(1, "TRIGGER_SKIPPED"), (2, "TRIGGER")],
        )

    def test_unexpected_worker_error_propagates_before_any_routing(self) -> None:
        prs = [_conflicting_pr(n, commentsTotalCount=1) for n in (1, 2)]

        def run(cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
            if cmd[-1] == f"repos/{UNBLOCK_REPO}/issues/2/comments":
                raise RuntimeError("unexpected runner failure")
            return _comments_response(cmd)

        with mock.patch.object(unblock, "route_pr") as route:
            with self.assertRaisesRegex(RuntimeError, "unexpected runner failure"):
                _scan(prs, run)

        route.assert_not_called()


if __name__ == "__main__":
    unittest.main()
