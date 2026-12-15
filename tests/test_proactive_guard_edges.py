"""Regression cases for the hook's shell and workspace dispatch boundaries."""

import io
import json
import os
from unittest.mock import patch

from tests import test_proactive_guard as base

guard = base.guard


class HookPublishingRegressions(base.GuardFixture):
    """Run the hook with JSON payloads; never execute the command strings."""

    def run_hook(self, command: str, *, sweep: bool = True) -> dict[str, str]:
        marker = "[PROACTIVE-SWEEP] audit" if sweep else ""
        return self.pretool(
            json.dumps(
                {
                    "lastUserInput": marker,
                    "cwd": str(self.home),
                    "toolCall": {
                        "name": "run_command",
                        "args": {"CommandLine": command},
                    },
                }
            )
        )

    def test_timing_prefix_does_not_allow_merge_in_either_sweep_mode(self) -> None:
        for draft_enabled in ("0", "1"):
            env = {
                "AGY_PROACTIVE_ALLOW_DRAFT_PR": draft_enabled,
                "AGY_PROACTIVE_LENS": "bolt",
            }
            with patch.dict(os.environ, env):
                self._check_timed_merges(draft_enabled == "1")

    def _check_timed_merges(self, draft_enabled: bool) -> None:
        decision = "allow" if draft_enabled else "deny"
        self.assertEqual(
            self.run_hook("time gh pr create --draft")["decision"], decision
        )
        expected = {
            "decision": "deny",
            "reason": "Blocked autonomous PR merge during proactive sweep.",
        }
        for prefix in ("time", "time -p"):
            with self.subTest(prefix=prefix, draft_enabled=draft_enabled):
                self.assertEqual(self.run_hook(f"{prefix} gh pr merge 42"), expected)

    def test_unquoted_heredoc_is_executable_only_for_the_receiving_shell(self) -> None:
        heredoc = " <<EOF\ngh pr merge 42\nEOF"
        self.assertEqual(self.run_hook("cat" + heredoc), {"decision": "allow"})
        self.assertEqual(
            self.run_hook("bash" + heredoc),
            {
                "decision": "deny",
                "reason": "Blocked autonomous PR merge during proactive sweep.",
            },
        )

    def test_implicit_and_clustered_force_reach_the_protected_push_guard(self) -> None:
        env = {"AGY_PROACTIVE_ALLOW_DRAFT_PR": "1", "AGY_PROACTIVE_LENS": "bolt"}
        self._check_protected_pushes(sweep=False)
        with patch.dict(os.environ, env):
            self.assertEqual(
                self.run_hook("git push origin feature"), {"decision": "allow"}
            )
            self._check_protected_pushes(sweep=True)

    def _check_protected_pushes(self, *, sweep: bool) -> None:
        expected = {
            "decision": "deny",
            "reason": "Blocked force-push or +refspec push to protected branch.",
        }
        for command in ("git push --mirror origin", "git push -uf origin main"):
            with self.subTest(command=command, sweep=sweep):
                self.assertEqual(self.run_hook(command, sweep=sweep), expected)


class DispatchBoundaries(base.GuardFixture):
    def test_two_primary_workspaces_are_both_checked(self) -> None:
        payload = {
            "lastUserInput": "[PROACTIVE-SWEEP] audit",
            "workspacePaths": [str(self.home / f"dev/{repo}") for repo in ("a", "b")],
        }
        for name, args in (
            ("write_file", {"Path": "README.md"}),
            ("run_command", {"CommandLine": "printf x > README.md"}),
        ):
            payload["toolCall"] = {"name": name, "args": args}
            self.assertEqual(self.pretool(json.dumps(payload))["decision"], "deny")

    def test_mixed_workspaces_cannot_hide_relative_writes(self) -> None:
        primary = self.home / "dev/example"
        worktree = guard._worktrees_dir() / "candidate"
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

    def test_unguarded_events_do_not_validate_argument_shapes(self) -> None:
        tools = (
            {"name": "list_dir"},
            {"name": "list_dir", "args": {"Path": "."}},
            {"name": "view_file", "args": None},
            {"name": "browser_view", "args": []},
            {"name": "mcp_example_read", "args": "provider payload"},
        )
        for tool in tools:
            payload = {
                "conversationId": None,
                "lastUserInput": None,
                "workspacePaths": None,
                "cwd": None,
                "toolCall": tool,
            }
            with self.subTest(tool=tool):
                self.assertEqual(
                    self.pretool(json.dumps(payload)), {"decision": "allow"}
                )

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
        self.assertIsNone(run("cat <<'EOF';\nhello\nEOF", session, primary))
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
            "time -p gh pr merge 1",
            "timeout 5 gh pr merge 1",
            "xargs gh pr merge",
            "echo 1 | xargs gh pr merge",
            "nice gh pr create",
            "nohup gh issue create",
            "nice -n 5 gh pr merge 1",
            "ionice -c 3 gh pr merge 1",
            "xargs gh pr merge <<< 1",
            "timeout 5 git push origin feat",
            "stdbuf -oL git push origin feat",
            "setsid gh pr create --draft",
            "watch -n 3 'gh pr merge 1'",
        ):
            with self.subTest(command=command):
                payload = {
                    "lastUserInput": "[PROACTIVE-SWEEP] audit",
                    "toolCall": {
                        "name": "run_command",
                        "args": {"CommandLine": command},
                    },
                }
                self.assertEqual(self.pretool(json.dumps(payload))["decision"], "deny")
        self.assertIsNone(run("nohup gh pr view 1", session))
        self.assertIsNone(run("time -p git status", session, self.home / "dev/example"))
        self.assertIsNotNone(run("nohup git push --force origin main", self.session()))

    def test_explicit_commands_behind_unlisted_wrappers_are_inspected(self) -> None:
        local_only = self.session(lastUserInput="[PROACTIVE-SWEEP] audit")
        run = guard.policy.evaluate_run_command
        for command in (
            "flock /tmp/x.lock gh pr merge 1",
            "taskset -c 0 gh pr merge 1",
            "timeout 30 bash -c 'echo ready; gh pr merge 1'",
            "flock /tmp/x.lock zsh -c 'gh pr merge 1'",
            "flock /tmp/x.lock sh <<'EOF'\ngh pr merge 1\nEOF",
        ):
            with self.subTest(command=command):
                self.assertEqual(
                    run(command, local_only),
                    "Blocked autonomous PR merge during proactive sweep.",
                )
        self.assertIsNotNone(
            run("chrt -f 10 git push --force origin main", self.session())
        )
        self.assertIsNone(run("flock /tmp/x.lock gh pr view 1", local_only))
        self.assertIsNone(run("printf '%s' git push --force origin main", local_only))

    def test_shell_options_with_operands_do_not_hide_inline_scripts(self) -> None:
        session = self.session(lastUserInput="[PROACTIVE-SWEEP] audit")
        for options in ("-o pipefail", "+o history", "-eo pipefail", "--rcfile rc"):
            with self.subTest(options=options):
                self.assertEqual(
                    guard.policy.evaluate_run_command(
                        f"bash {options} -c 'git push origin HEAD'", session
                    ),
                    guard.policy.LOCAL_ONLY_DENIAL,
                )

    def test_shell_stdin_is_inspected_but_literal_cat_data_is_not(self) -> None:
        session = self.session(lastUserInput="[PROACTIVE-SWEEP] audit")
        run = guard.policy.evaluate_run_command
        for command in (
            "bash <<'EOF'\ngit push origin HEAD\nEOF\n",
            "bash <<< 'git push origin HEAD'",
        ):
            with self.subTest(command=command):
                self.assertEqual(run(command, session), guard.policy.LOCAL_ONLY_DENIAL)
        self.assertIsNone(run("cat <<'EOF'\ngit push origin HEAD\nEOF\n", session))
        body = " <<'EOF'\ngh pr merge 42\nEOF"
        for shell in ("bash", "sh", "zsh"):
            with self.subTest(shell=shell):
                self.assertEqual(
                    run(shell + body, session),
                    "Blocked autonomous PR merge during proactive sweep.",
                )
        self.assertIsNone(run("cat" + body, session, self.home / "dev/example"))

    def test_arithmetic_is_data_but_nested_expansions_are_checked(self) -> None:
        session = self.session(lastUserInput="[PROACTIVE-SWEEP] audit")
        primary = self.home / "dev/example"
        run = guard.policy.evaluate_run_command
        for command in ("echo $((1+2))", "x=$((1+2))", 'echo "$(((1+2) << 1))"'):
            with self.subTest(command=command):
                self.assertIsNone(run(command, session, primary))
        for expansion in ("$(gh pr merge 1)", "`gh pr merge 1`"):
            with self.subTest(expansion=expansion):
                self.assertEqual(
                    run(f'echo "$((1 + ({expansion})))"', session, primary),
                    guard.policy.PRIMARY_DENIAL,
                )
                self.assertEqual(
                    run(f"x=$((1 + {expansion}))", session, self.home),
                    "Blocked autonomous PR merge during proactive sweep.",
                )

    def test_line_continuations_do_not_hide_expansions(self) -> None:
        session = self.session(lastUserInput="[PROACTIVE-SWEEP] audit")
        run = guard.policy.evaluate_run_command
        continuation = "\\\n"
        for command in (
            f"cat <<E{continuation}OF\n$(gh pr merge 1)\nEOF",
            f'echo "${continuation}(gh pr merge 1)"',
        ):
            with self.subTest(command=command):
                self.assertEqual(
                    run(command, session),
                    "Blocked autonomous PR merge during proactive sweep.",
                )

    def test_loop_headers_are_structural_but_expansion_and_body_run(self) -> None:
        session = self.session(lastUserInput="[PROACTIVE-SWEEP] audit")
        primary = self.home / "dev/example"
        run = guard.policy.evaluate_run_command
        self.assertIsNone(
            run('for f in README.md; do cat "$f"; done', session, primary)
        )
        self.assertIsNone(run('for f; do cat "$f"; done', session, primary))
        self.assertEqual(
            run('for f in README.md; do echo a > "$f"; done', session, primary),
            guard.policy.PRIMARY_DENIAL,
        )
        self.assertEqual(
            run('for f in $(gh pr merge 1); do cat "$f"; done', session),
            "Blocked autonomous PR merge during proactive sweep.",
        )

    def test_interactive_push_guard_handles_mirror_and_short_clusters(self) -> None:
        session = self.session()
        run = guard.policy.evaluate_run_command
        for command in (
            "git push --mirror origin",
            "git push -uf origin main",
            "git push -vf origin main",
            "git push -fu origin main",
            "time -p git push -fu origin main",
            "git push -ufo server-flag origin refs/heads/trunk",
        ):
            with self.subTest(command=command):
                self.assertIsNotNone(run(command, session))
        for command in (
            "git push -uf origin feature",
            "git push -uof origin main",
            "git push -uo -f origin main",
            "git push --push-option --mirror origin main",
        ):
            with self.subTest(command=command):
                self.assertIsNone(run(command, session))

    def test_gh_api_short_clusters_do_not_pass_as_read_options(self) -> None:
        session = self.session(lastUserInput="[PROACTIVE-SWEEP] audit")
        run = guard.policy.evaluate_run_command
        prefix = "gh api repos/o/r/issues "
        for options in ("-iXPOST", "-iX PATCH", "-if title=x", "-iF title=x"):
            with self.subTest(options=options):
                self.assertEqual(
                    run(prefix + options, session), guard.policy.LOCAL_ONLY_DENIAL
                )
        for options in ("-i -XGET", "--method HEAD", "-q '.[].title' --paginate"):
            with self.subTest(options=options):
                self.assertIsNone(run(prefix + options, session))

    def test_unresolved_candidate_cannot_inherit_a_publishing_lens(self) -> None:
        context = {"conversationId": "move-to-unresolved"}
        worktrees = guard._worktrees_dir()
        with patch.dict(os.environ, {"AGY_PROACTIVE_ALLOW_DRAFT_PR": "1"}):
            with patch.dict(os.environ, {"AGY_PROACTIVE_LENS": "bolt"}):
                initial = self.session(**context, cwd=str(worktrees))
                self.assertTrue(initial.can_publish_drafts)
            moved = self.session(**context, cwd=str(worktrees / "uncatalogued"))
            self.assertFalse(moved.can_publish_drafts)
            later = self.session(**context)
            self.assertFalse(later.can_publish_drafts)
