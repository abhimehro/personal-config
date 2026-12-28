import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import pr_lifecycle_config as config_validator  # noqa: E402
import pr_lifecycle_validation as validator  # noqa: E402
from pr_lifecycle_ledger import validate_transition_table  # noqa: E402
from sync_cursor_export_prompts import (  # noqa: E402
    PromptIncludeError,
    expand_prompt_source,
)


class TestPrLifecycleArtifacts(unittest.TestCase):
    def example(self):
        return validator.load_yaml(ROOT / "tasks/pr-lifecycle-ledger.example.yaml")

    def write_ledger(self, ledger):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        path = Path(temporary.name) / "runtime-ledger.yaml"
        path.write_text(yaml.safe_dump(ledger, sort_keys=False), encoding="utf-8")
        return path

    def approved_example(self, policy: str = "pr-lifecycle-v1.5") -> dict[str, Any]:
        ledger = copy.deepcopy(self.example())
        calibration = ledger["calibration"]
        calibration["status"] = "APPROVED"
        calibration["successful_run_count"] = 7
        calibration["policy_revision"] = policy
        calibration["invalidated_by_revision"] = None
        calibration["approved_by"] = "abhimehro"
        calibration["approved_at_utc"] = "2026-08-19T09:00:00Z"
        calibration["approval_evidence_urls"] = [
            "https://github.com/abhimehro/personal-config/pull/2026"
        ]
        for ordinal in range(1, 8):
            ledger["events"].append(
                {
                    "event_id": f"evt-calibration-v13-00{ordinal}",
                    "kind": "CALIBRATION",
                    "item_key": None,
                    "from_owner": "stage3",
                    "to_owner": "stage3",
                    "from_state": None,
                    "to_state": None,
                    "next_owner": "stage3",
                    "terminal_disposition": None,
                    "parent_event_id": None,
                    "expected_item_revision": 0,
                    "resulting_item_revision": 0,
                    "idempotency_key": f"__calibration__:evt-calibration-v13-00{ordinal}",
                    "status": "ACKNOWLEDGED",
                    "created_at_utc": f"2026-08-{12 + ordinal}T08:00:00Z",
                    "acknowledged_at_utc": f"2026-08-{12 + ordinal}T08:00:01Z",
                    "policy_revision": policy,
                    "successful": True,
                    "reason": "Complete report-only reconciliation.",
                }
            )
        return ledger

    def assert_invalid(self, ledger, message):
        with self.assertRaisesRegex(ValueError, message):
            validator.validate(self.write_ledger(ledger))

    def test_nonempty_example_and_source_exports_validate(self):
        validator.validate(
            ROOT / "tasks/pr-lifecycle-ledger.example.yaml",
            include_exports=True,
        )

    def test_validate_does_not_run_export_prompt_gate(self):
        with mock.patch.object(
            validator,
            "validate_exports_and_prompts",
            side_effect=AssertionError("export gate must not run during CAS"),
        ):
            validator.validate(self.write_ledger(self.example()))

    def test_validate_include_exports_invokes_prompt_gate(self):
        # fmt: off
        # Keep the `as gate` line wrapped under 79 chars: the export-authority
        # merge gate patches this exact line, so black must not rejoin it.
        with mock.patch.object(
            validator, "validate_exports_and_prompts"
        ) as gate:
            validator.validate(
                self.write_ledger(self.example()), include_exports=True
            )
            gate.assert_called_once()
        # fmt: on

    def test_export_validation_reports_prompt_include_errors(self):
        config = validator.load_yaml(ROOT / "tasks/pr-review-agent.config.yaml")
        with mock.patch.object(
            config_validator,
            "expand_prompt_includes",
            side_effect=PromptIncludeError("include missing: _shared.md"),
        ):
            with self.assertRaisesRegex(
                ValueError,
                r"daily-pr-review\.json: include missing: _shared\.md",
            ):
                config_validator.validate_exports_and_prompts(config)

    def test_main_pointer_cannot_be_used_as_runtime_ledger(self):
        with self.assertRaisesRegex(ValueError, "schema root"):
            validator.validate(ROOT / "tasks/pr-lifecycle-ledger.yaml")

    def test_active_pointer_selects_an_allowed_write_primitive(self):
        config = validator.load_yaml(ROOT / "tasks/pr-review-agent.config.yaml")
        pointer = validator.load_yaml(ROOT / "tasks/pr-lifecycle-ledger.yaml")
        validator.validate_bootstrap_pointer(pointer, config)

        pointer["runtime_ledger"]["selected_write_primitive"] = "unsupported"
        with self.assertRaisesRegex(ValueError, "unsupported primitive"):
            validator.validate_bootstrap_pointer(pointer, config)

    def test_validator_cli_requires_a_fetched_runtime_ledger_path(self):
        result = subprocess.run(
            [sys.executable, "scripts/validate_pr_lifecycle_artifacts.py"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("runtime_ledger", result.stderr)

    def test_duplicate_yaml_keys_fail_closed(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "duplicate.yaml"
            path.write_text(
                "schema_version: '1.1'\nschema_version: '1.1'\n", encoding="utf-8"
            )
            with self.assertRaisesRegex(ValueError, "duplicate YAML key"):
                validator.load_yaml(path)

    def test_terminal_item_requires_terminal_disposition_and_no_owner(self):
        ledger = self.example()
        ledger["items"][1]["current_owner"] = "stage1"
        self.assert_invalid(ledger, "lifecycle state and owner disagree")

    def test_nonterminal_item_requires_next_owner(self):
        ledger = self.example()
        ledger["items"][0]["next_owner"] = "none"
        self.assert_invalid(ledger, "nonterminal record requires next owner")

    def test_all_url_fields_reject_non_https_values(self):
        evidence = self.example()
        evidence["items"][0]["evidence_urls"] = ["http://example.test/evidence"]
        self.assert_invalid(evidence, "schema items.0.evidence_urls.0")

        provenance = self.example()
        provenance["stage2_work_items"][0]["provenance_urls"] = [
            "http://example.test/source"
        ]
        self.assert_invalid(provenance, "schema stage2_work_items.0.provenance_urls.0")

        approval = self.approved_example()
        approval["calibration"]["approval_evidence_urls"] = [
            "http://example.test/approval"
        ]
        self.assert_invalid(approval, "schema calibration.approval_evidence_urls.0")

    def test_calibration_approval_requires_seven_events(self):
        ledger = self.approved_example()
        ledger["calibration"]["successful_run_count"] = 6
        ledger["events"].pop()
        self.assert_invalid(ledger, "schema calibration.successful_run_count")

    def test_calibration_approval_passes_with_seven_current_events(self):
        validator.validate(self.write_ledger(self.approved_example()))

    def test_previous_policy_requires_calibration_reset(self):
        ledger = self.approved_example(policy="pr-lifecycle-v1.4")
        self.assert_invalid(ledger, "stale policy")

        ledger["calibration"].update(
            status="REPORT_ONLY",
            successful_run_count=0,
            policy_revision="pr-lifecycle-v1.5",
            invalidated_by_revision="pr-lifecycle-v1.5",
        )
        validator.validate(self.write_ledger(ledger))

    def test_event_projection_must_match_item_revision(self):
        ledger = self.example()
        ledger["items"][0]["revision"] = 2
        self.assert_invalid(ledger, "projection revision disagrees")

    def test_stage2_can_return_routine_results_to_stage1(self):
        for state in ("STAGE2_QUEUED", "STAGE2_ACTIVE"):
            validate_transition_table(
                {
                    "event_id": f"evt-test-{state.lower()}-stage1",
                    "from_state": state,
                    "to_state": "STAGE1_INTAKE",
                }
            )

    def test_acknowledgement_and_cancellation_do_not_increment_revision(self):
        validator.validate(self.write_ledger(self.example()))
        ledger = self.example()
        receipt = ledger["events"][1]
        receipt["kind"] = "CANCELLATION"
        receipt["status"] = "CANCELLED"
        validator.validate(self.write_ledger(ledger))

    def test_receipts_require_a_parent_transition(self):
        for kind, status in (
            ("ACKNOWLEDGEMENT", "ACKNOWLEDGED"),
            ("CANCELLATION", "CANCELLED"),
        ):
            ledger = self.example()
            ledger["events"][1]["kind"] = kind
            ledger["events"][1]["status"] = status
            ledger["events"][1]["parent_event_id"] = None
            self.assert_invalid(ledger, "parent_event_id")

    def test_in_place_handoff_status_mutation_is_not_a_receipt(self):
        ledger = self.example()
        ledger["events"][0]["status"] = "ACKNOWLEDGED"
        self.assert_invalid(ledger, "schema events.0.status")

    def test_terminal_item_requires_terminal_event(self):
        ledger = self.example()
        ledger["events"].pop(2)
        ledger["items"][1]["handoffs"] = []
        ledger["items"][1]["revision"] = 0
        self.assert_invalid(ledger, "terminal record requires terminal event")

    def test_stage2_command_requires_explicit_runtime_ledger_path(self):
        command = self.example()["stage2_work_items"][0]["required_test_command"]
        self.assertEqual(
            command,
            'python3 scripts/validate_pr_lifecycle_artifacts.py "$RUNTIME_LEDGER_PATH"',
        )

    def test_verified_zero_requires_authoritative_evidence(self):
        ledger = self.example()
        ledger["repository_merge_methods"][0]["required_checks_verified_zero"] = False
        self.assert_invalid(ledger, "empty checks require verified-zero proof")

    def test_legacy_config_keys_and_contract_drift_fail_closed(self):
        config = validator.load_yaml(ROOT / "tasks/pr-review-agent.config.yaml")
        config["merge_strategy"] = "squash"
        with self.assertRaisesRegex(ValueError, "legacy lifecycle keys"):
            validator.validate_config(config)

        config = validator.load_yaml(ROOT / "tasks/pr-review-agent.config.yaml")
        config["lifecycle"]["stages"]["stage1_review"]["schedule"] = "0 14 * * *"
        with self.assertRaisesRegex(ValueError, "approved contract"):
            validator.validate_config(config)

        config = validator.load_yaml(ROOT / "tasks/pr-review-agent.config.yaml")
        del config["repos"]
        with self.assertRaisesRegex(ValueError, "config.repos"):
            validator.validate_config(config)

    def test_active_config_requires_fetched_runtime_ledger_argument(self):
        config = validator.load_yaml(ROOT / "tasks/pr-review-agent.config.yaml")
        self.assertEqual(
            config["lifecycle"]["validation_command"],
            'python3 scripts/validate_pr_lifecycle_artifacts.py "$RUNTIME_LEDGER_PATH"',
        )
        self.assertNotEqual(
            config["lifecycle"]["validation_command"],
            "python3 scripts/validate_pr_lifecycle_artifacts.py",
        )
        config["lifecycle"][
            "validation_command"
        ] = "python3 scripts/validate_pr_lifecycle_artifacts.py"
        with self.assertRaisesRegex(
            ValueError, "must require fetched runtime ledger path"
        ):
            validator.validate_config(config)

    def test_unblock_config_accepts_optional_settings_and_minimum_expiry(self) -> None:
        config = validator.load_yaml(ROOT / "tasks/pr-review-agent.config.yaml")
        config["lifecycle"].pop("unblock")
        validator.validate_config(config)
        for settings in (
            None,
            {},
            {"advisory_checks": []},
            {
                "advisory_checks": ["CodeScene*", "review"],
                "trigger_expiry_days": 1,
                "lineage_stale_days": 1,
            },
        ):
            with self.subTest(settings=settings):
                config["lifecycle"]["unblock"] = settings
                validator.validate_config(config)

    def test_unblock_config_rejects_noninteger_expiry_and_blank_check_names(self):
        for field, invalid_values in (
            ("trigger_expiry_days", (True, False, -1, 1.5, "3")),
            ("lineage_stale_days", (True, False, -1, 1.5, "3")),
            ("advisory_checks", (["   "], [None], [1], {"review": True})),
        ):
            for value in invalid_values:
                with self.subTest(field=field, value=value):
                    with self.assertRaisesRegex(ValueError, field):
                        config_validator.validate_unblock_config({field: value})

    def test_unblock_config_requires_a_mapping(self):
        for value in ([], "enabled", True, 1):
            with self.subTest(value=value):
                with self.assertRaisesRegex(ValueError, "config.lifecycle.unblock"):
                    config_validator.validate_unblock_config(value)

    def test_rebalance_config_keys_are_allowed_but_unknown_keys_fail_closed(self):
        """Accept supported lifecycle settings and reject unknown configuration keys."""
        config = validator.load_yaml(ROOT / "tasks/pr-review-agent.config.yaml")
        lifecycle = config["lifecycle"]
        self.assertEqual(lifecycle["packet_expiry_close_days"], 7)
        self.assertEqual(lifecycle["stage2_intake"], "self_fed")
        self.assertFalse(lifecycle["lineage"]["open_as_draft"])
        self.assertEqual(lifecycle["unblock"]["trigger_expiry_days"], 3)
        self.assertEqual(lifecycle["unblock"]["lineage_stale_days"], 3)
        validator.validate_config(config)

        for field, invalid in (
            ("advisory_checks", ["", "review"]),
            ("advisory_checks", "review"),
            ("trigger_expiry_days", 0),
            ("lineage_stale_days", True),
        ):
            invalid_config = copy.deepcopy(config)
            invalid_config["lifecycle"]["unblock"][field] = invalid
            with self.subTest(field=field, invalid=invalid), self.assertRaises(
                ValueError
            ):
                validator.validate_config(invalid_config)

        lifecycle["unexpected_rebalance_option"] = True
        with self.assertRaisesRegex(ValueError, "unsupported fields"):
            validator.validate_config(config)

    def test_live_stage_prompts_require_runner_marker(self):
        contract = "Read docs/automated-pr-lifecycle.md first."
        config_validator.validate_prompt(
            contract + " Run scripts/pr_lifecycle_run.py --stage 1.",
            "daily-pr-review.md",
        )
        with self.assertRaisesRegex(ValueError, "runtime continuity marker"):
            config_validator.validate_prompt(contract, "daily-pr-review.md")

    def test_calibration_prompt_keeps_legacy_continuity_markers(self):
        calibration = " ".join(
            (
                "docs/automated-pr-lifecycle.md",
                "docs/pr-lifecycle-runtime-ledger.md",
                "Memory is enabled",
                "Dashboard-referenced MCP set",
                "ledger, run records, and lessons",
            )
        )
        config_validator.validate_prompt(
            calibration, "daily-pr-completion.calibration.md"
        )
        with self.assertRaisesRegex(ValueError, "runtime continuity marker"):
            config_validator.validate_prompt(
                "docs/automated-pr-lifecycle.md scripts/pr_lifecycle_run.py --stage 3",
                "daily-pr-completion.calibration.md",
            )

    def test_enabled_memory_is_required_for_all_cursor_exports(self):
        exports = ROOT / "docs/cursor-automations/exports"
        for path in sorted(exports.glob("*.json")):
            data = json.loads(path.read_text(encoding="utf-8"))
            self.assertTrue(data["memoryEnabled"], path.name)

    def test_stage_prompts_bootstrap_stage_runner(self):
        prompts = ROOT / "docs/cursor-automations/prompts"
        for name, stage in (
            ("daily-pr-review.md", "--stage 1"),
            ("daily-pr-salvage.md", "--stage 2"),
            ("daily-pr-completion.md", "--stage 3"),
        ):
            with self.subTest(name):
                text = (prompts / name).read_text(encoding="utf-8")
                self.assertIn("scripts/pr_lifecycle_run.py " + stage, text)
                self.assertIn("docs/automated-pr-lifecycle.md", text)
        calibration = (prompts / "daily-pr-completion.calibration.md").read_text(
            encoding="utf-8"
        )
        self.assertIn("Dashboard-referenced MCP set", calibration)
        self.assertIn("`gh`", calibration)

    def test_identity_policy_versions_hyphen_and_slash_prefixes(self):
        config = validator.load_yaml(ROOT / "tasks/pr-review-agent.config.yaml")
        prefixes = config["identity_classification"]["branch_prefixes"]
        for agent in ("jules", "bolt", "palette", "sentinel"):
            self.assertIn(f"{agent}/", prefixes)
            self.assertIn(f"{agent}-", prefixes)
        self.assertEqual(
            config["identity_classification"]["revision"],
            config["lifecycle"]["policy_inputs"]["identity_classification_revision"],
        )
        self.assertEqual(config["lifecycle"]["policy_revision"], "pr-lifecycle-v1.5")
        self.assertEqual(
            config["lifecycle"]["policy_inputs"]["prompt_revision"],
            "pr-lifecycle-v1.4",
        )

    def test_stage_prompts_name_role_based_tools(self):
        """Require stage prompts to name their role-specific command tools."""
        review = (
            ROOT / "docs/cursor-automations/prompts/daily-pr-review.md"
        ).read_text(encoding="utf-8")
        self.assertIn("pr_lifecycle_reconcile.py", review)
        self.assertIn("pr_lifecycle_unblock.py --apply --json", review)
        self.assertIn("pr_lifecycle_reconcile.py --apply --json", review)
        self.assertIn("pr_lifecycle_feed.py", review)
        self.assertIn("REVIEW.md", review)
        salvage = (
            ROOT / "docs/cursor-automations/prompts/daily-pr-salvage.md"
        ).read_text(encoding="utf-8")
        self.assertIn("pr_lifecycle_feed.py", salvage)
        self.assertIn("never merges", salvage)
        calibration = (
            ROOT / "docs/cursor-automations/prompts/daily-pr-completion.calibration.md"
        ).read_text(encoding="utf-8")
        self.assertIn("read-only", calibration)
        self.assertIn("pr-lifecycle-docs-", calibration)
        completion = (
            ROOT / "docs/cursor-automations/prompts/daily-pr-completion.md"
        ).read_text(encoding="utf-8")
        self.assertIn("REVIEW.md", completion)
        self.assertIn("advisory", completion)

    def test_authoritative_ruleset_reads_clear_pending_merge_method_holds(self):
        ledger = self.example()
        verified = ledger["repository_merge_methods"]
        self.assertTrue(
            all(entry["discovery_status"] == "VERIFIED" for entry in verified)
        )
        self.assertTrue(all(entry["hold_reason"] is None for entry in verified))
        self.assertTrue(
            all(entry["required_checks_verified_zero"] for entry in verified[1:6])
        )
        self.assertFalse(verified[6]["required_checks_verified_zero"])
        self.assertTrue(verified[6]["required_checks"])


class TestStagePromptBootstrap(unittest.TestCase):
    """Stage prompts are thin bootstraps that defer to pr_lifecycle_run plans."""

    def _prompt(self, name: str) -> str:
        return expand_prompt_source(ROOT / "docs/cursor-automations/prompts" / name)

    def test_review_prompt_stage1_runner_and_feed(self):
        review = self._prompt("daily-pr-review.md")
        self.assertIn("pr_lifecycle_run.py --stage 1", review)
        self.assertIn("emitted plan", review)
        self.assertIn("pr_lifecycle_feed.py", review)
        self.assertIn("pr_lifecycle_reconcile.py", review)

    def test_review_prompt_guardrails(self):
        review = self._prompt("daily-pr-review.md")
        self.assertIn("Calibration stays", review)
        self.assertIn("Schema-aware CAS", review)
        self.assertIn("force-push", review)
        self.assertIn("run record", review)

    def test_salvage_prompt_never_merges_and_empty_feed_stop(self):
        salvage = self._prompt("daily-pr-salvage.md")
        self.assertIn("never merges", salvage)
        self.assertIn("EMPTY_FEED_WITH_ELIGIBLE_STOCK", salvage)
        self.assertIn("LOGIC_STOP", salvage)
        self.assertIn("heal-forward", salvage)

    def test_completion_calibration_bounce_back(self):
        calibration = self._prompt("daily-pr-completion.calibration.md")
        self.assertIn("router", calibration)
        self.assertIn("back to Stage 1", " ".join(calibration.split()))
        self.assertIn("file-collision", calibration)

    def test_completion_prompt_stage3_and_bot_thread_advisory(self):
        completion = self._prompt("daily-pr-completion.md")
        self.assertIn("pr_lifecycle_run.py --stage 3", completion)
        self.assertIn("advisory", completion)
        self.assertIn("Codacy", completion)
        self.assertIn("REVIEW.md", completion)

    def test_lifecycle_contract_sha_match_exception(self):
        contract = (ROOT / "docs/automated-pr-lifecycle.md").read_text(encoding="utf-8")
        self.assertIn("SHA_MATCH skip applies only", contract)
        self.assertIn("canonical-pick", contract)
        self.assertIn("product-mutation", contract)
        self.assertIn("salvage only", contract)

    def test_lifecycle_contract_trunk_stale_vs_main(self):
        contract = (ROOT / "docs/automated-pr-lifecycle.md").read_text(encoding="utf-8")
        self.assertIn("Trunk queue: stale vs main", contract)
        self.assertIn("stale-vs-main", contract)
        self.assertIn("update_pull_request_branch", contract)
        self.assertNotIn(
            "cannot prepare a test branch (GitHub App or ruleset)",
            contract,
        )
        salvage_spec = (ROOT / "docs/automated-pr-salvage-agent.md").read_text(
            encoding="utf-8"
        )
        self.assertIn("stale-vs-main", salvage_spec)
        review_spec = (ROOT / "docs/automated-pr-review-agent.md").read_text(
            encoding="utf-8"
        )
        self.assertIn("stale-vs-main", review_spec)
        completion_spec = (ROOT / "docs/automated-pr-completion-agent.md").read_text(
            encoding="utf-8"
        )
        self.assertIn("stale-vs-main", completion_spec)
        copilot = (ROOT / ".github/copilot-instructions.md").read_text(encoding="utf-8")
        self.assertIn("stale-vs-main", copilot)
        cursor_rules = (ROOT / ".cursorrules").read_text(encoding="utf-8")
        self.assertIn("stale-vs-main", cursor_rules)
        contributing = (ROOT / "CONTRIBUTING.md").read_text(encoding="utf-8")
        self.assertIn("stale-vs-main", contributing)

    def test_policy_bump_preserves_prompt_and_taxonomy_input_revisions(self):
        config = validator.load_yaml(ROOT / "tasks/pr-review-agent.config.yaml")
        self.assertEqual(config["lifecycle"]["policy_revision"], "pr-lifecycle-v1.5")
        self.assertEqual(
            config["lifecycle"]["policy_inputs"]["prompt_revision"],
            "pr-lifecycle-v1.4",
        )
        self.assertEqual(
            config["lifecycle"]["policy_inputs"]["sensitive_path_taxonomy_revision"],
            "2026-08-19",
        )


if __name__ == "__main__":
    unittest.main()
