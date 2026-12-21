"""Assertions against checked-in repository automation configuration."""

import unittest
from pathlib import Path

import yaml

CONFIG_PATH = (
    Path(__file__).resolve().parents[1] / ".github" / "repository-automation.yml"
)


class TestRepositoryAutomationConfig(unittest.TestCase):
    def test_workflow_updater_draft_pr_creation_disabled(self):
        """Draft PR reopen loop is paused while close_invalid_prs tag checks are fixed."""
        config = yaml.safe_load(CONFIG_PATH.read_text(encoding="utf-8"))
        workflow_updater = config.get("automation", {}).get("workflow_updater", {})
        self.assertFalse(workflow_updater.get("create_draft_pr", True))