"""Regression cases for the hook's shell and workspace dispatch boundaries."""

import io
import json
from unittest.mock import patch

from tests import test_proactive_guard as base

guard = base.guard


class DispatchBoundaries(base.GuardFixture):
    def test_mixed_workspaces_cannot_hide_relative_writes(self) -> None:
        primary = self.home / "dev/example"
        worktree = guard.policy.worktrees_dir() / "candidate"
        context = {"workspacePaths": [f"file://{worktree}", str(primary)]}
        calls = (
            {"name": "edit_file", "args": {"Path": "app.py"}},
            {"name": "run_command", "args": {"CommandLine": "printf x > app.py"}},
        )
        for call in calls:
            with self.subTest(call=call):
                payload = {**context, "toolCall": call}
                self.assertEqual(
                    self.pretool(json.dumps(payload)),
                    {"decision": "deny", "reason": guard.policy.PRIMARY_DENIAL},
                )
                payload["cwd"] = str(worktree)
                self.assertEqual(self.pretool(json.dumps(payload))["decision"], "allow")

    def test_unguarded_events_can_omit_optional_protojson_fields(self) -> None:
        for tool in ({"name": "view_file"}, {"name": "view_file", "args": None}):
            payload = {
                "conversationId": None,
                "lastUserInput": None,
                "workspacePaths": None,
                "cwd": None,
                "toolCall": tool,
            }
            self.assertEqual(self.pretool(json.dumps(payload)), {"decision": "allow"})

    def test_dispatch_lookup_or_attribute_failure_still_returns_denial(self) -> None:
        payload = {"toolCall": {"name": "run_command", "args": {"CommandLine": "pwd"}}}
        for exc in (KeyError("sample"), IndexError("sample"), AttributeError("sample")):
            with (
                self.subTest(exc=exc),
                patch.object(guard.sys, "stdin", io.StringIO(json.dumps(payload))),
                patch.object(guard.sys, "stdout", io.StringIO()) as output,
                patch.object(guard, "handle_tool_call", side_effect=exc),
            ):
                self.assertEqual(guard.main(), 0)
                self.assertEqual(json.loads(output.getvalue())["decision"], "deny")

    def test_heredoc_after_semicolon_is_data_but_expansion_is_checked(self) -> None:
        session = self.session(lastUserInput="[PROACTIVE-SWEEP] audit")
        primary = self.home / "dev/example"
        run = guard.policy.evaluate_run_command
        self.assertIsNone(run("cat <<'EOF';\nhello\nEOF\n", session, primary))
        self.assertEqual(
            run("cat <<EOF;\n$(gh pr merge 1)\nEOF\n", session, self.home),
            "Blocked autonomous PR merge during proactive sweep.",
        )
        path = primary / "app.py"
        self.assertEqual(
            run(f"python3 - <<'PY';\nPath('{path}').touch()\nPY\n", session, self.home),
            guard.policy.PRIMARY_DENIAL,
        )

    def test_forwarding_wrappers_preserve_git_and_github_policy(self) -> None:
        session = self.session(lastUserInput="[PROACTIVE-SWEEP] audit")
        run = guard.policy.evaluate_run_command
        for command in (
            "nohup gh pr merge 1",
            "time gh pr merge 1",
            "nice -n 5 gh pr merge 1",
            "ionice -c 3 gh pr merge 1",
            "xargs gh pr merge <<< 1",
            "timeout 5 git push origin feat",
            "stdbuf -oL git push origin feat",
            "setsid gh pr create --draft",
            "watch -n 3 'gh pr merge 1'",
        ):
            with self.subTest(command=command):
                self.assertIsNotNone(run(command, session))
        self.assertIsNone(run("nohup gh pr view 1", session))
        self.assertIsNotNone(run("nohup git push --force origin main", self.session()))
