"""Focused regression tests for the Antigravity proactive migration."""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
GUARD = ROOT / "configs/antigravity/hooks/proactive-guard.py"
WORKTREE = ROOT / "scripts/proactive-worktree.sh"
CTL = ROOT / "scripts/antigravity-proactive-ctl.sh"
SYNC = ROOT / "scripts/sync_all_configs.sh"
spec = importlib.util.spec_from_file_location("proactive_guard", GUARD)
guard = importlib.util.module_from_spec(spec)
with patch.object(sys, "path", [str(GUARD.parent), *sys.path]):
    spec.loader.exec_module(guard)


class GuardBoundaries(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        self.env = patch.dict(os.environ, {"HOME": str(self.home)}, clear=True)
        self.env.start()
        self.addCleanup(self.env.stop)
        self.clock = patch.object(guard.time, "time", return_value=100_000)
        self.clock.start()
        self.addCleanup(self.clock.stop)

    def session(self, **payload: object) -> guard.policy.SessionPolicy:
        return guard._session_policy(payload)

    def lease(self, repo: str = "example", expires: object = 100_001) -> None:
        path = guard.policy.reports_dir() / ".sentinel-post-merge-lease.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"repo_name": repo, "expires_at": expires}))

    def pretool(self, payload: str | bytes) -> dict[str, str]:
        result = subprocess.run(
            [sys.executable, str(GUARD)],
            input=payload.encode() if isinstance(payload, str) else payload,
            capture_output=True,
            check=True,
            timeout=10,
        )
        self.assertEqual(result.stderr, b"")
        return json.loads(result.stdout)

    def test_malformed_hook_input_emits_explicit_denial(self) -> None:
        valid_call = {"name": "run_command", "args": {"CommandLine": "git status"}}
        cases = [
            "",
            b"\xff",
            '{"toolCall":',
            "[]",
            "null",
            "{}",
            '{"toolCall":[]}',
            '{"toolCall":{"name":false,"args":{}}}',
            '{"toolCall":{"name":"run_command","args":null}}',
            '{"toolCall":{"name":"run_command","args":{"CommandLine":[]}}}',
            '{"toolCall":{"name":"write_file","args":{"Path":17}}}',
            '{"toolCall":{"name":"write_file","args":{}}}',
            '{"toolCall":{"name":"run_command","args":{"CommandLine":""}}}',
            '{"toolCall":{"name":"run_command","args":{"CommandLine":"pwd","BypassSandbox":"true"}}}',
            '{"toolCall":{"name":"edit_file","args":{"Path":"a","path":"b"}}}',
            '{"toolCall":{"name":"run_command","args":{"CommandLine":"x","CommandLine":"y"}}}',
            json.dumps({"toolCall": valid_call, "workspacePaths": [None]}),
            json.dumps({"toolCall": valid_call, "cwd": True}),
            json.dumps({"toolCall": valid_call, "conversationId": []}),
            json.dumps({"toolCall": valid_call, "lastUserInput": 1}),
            json.dumps({"toolCall": valid_call, "stepIdx": float("nan")}),
        ]
        for payload in cases:
            with self.subTest(payload=payload):
                self.assertEqual(
                    self.pretool(payload),
                    {"decision": "deny", "reason": guard.INVALID_PAYLOAD},
                )
        self.assertEqual(
            self.pretool(json.dumps({"toolCall": valid_call})), {"decision": "allow"}
        )

    def test_conversation_registry_expires_after_one_day(self) -> None:
        registry = guard.policy.reports_dir() / ".sweep-conversations.json"
        registry.parent.mkdir(parents=True)
        registry.write_text(json.dumps({"fresh": 13_601, "expired": 13_600}))
        self.assertTrue(self.session(conversationId="fresh").is_proactive)
        self.assertFalse(self.session(conversationId="expired").is_proactive)
        self.assertFalse(self.session(conversationId="unknown").is_proactive)

    def test_workspace_must_be_inside_worktree_root(self) -> None:
        root = guard.policy.worktrees_dir()
        for workspace, expected in [
            (root / "child", True),
            (Path(str(root) + "-other"), False),
        ]:
            with self.subTest(workspace=workspace):
                self.assertEqual(
                    self.session(workspacePaths=[f"file://{workspace}"]).is_proactive,
                    expected,
                )

    def test_lease_expiry_and_repository_boundary(self) -> None:
        target = self.home / "dev/example/.jules/sentinel.md"
        for expires, repo, expected in [
            (100_001, "example", True),
            (100_000, "example", False),
            (100_001, "example-other", False),
            (100_001, "../example", False),
            (float("inf"), "example", False),
            ({"invalid": True}, "example", False),
        ]:
            with self.subTest(expires=expires, repo=repo):
                self.lease(repo, expires)
                self.assertEqual(
                    guard.policy._has_valid_sentinel_lease(target), expected
                )

    def test_lease_rejects_suffix_match_and_symlink_escape(self) -> None:
        self.lease()
        repo = self.home / "dev/example"
        target = repo / ".jules/sentinel.md"
        outside = self.home / "other/example/.jules"
        outside.mkdir(parents=True)
        repo.mkdir(parents=True)
        self.assertFalse(
            guard.policy._has_valid_sentinel_lease(outside / "sentinel.md")
        )
        (repo / ".jules").symlink_to(outside, target_is_directory=True)
        self.assertFalse(guard.policy._has_valid_sentinel_lease(target))

        # Nor can a symlink at the repository root transfer the lease.
        alternate = repo.with_name("alternate")
        alternate.symlink_to(repo, target_is_directory=True)
        self.lease("alternate")
        self.assertFalse(
            guard.policy._has_valid_sentinel_lease(alternate / ".jules/sentinel.md")
        )

    def test_sentinel_shell_lease_applies_to_each_resolved_target(self) -> None:
        policy = self.session()
        target = self.home / "dev/example/.jules/sentinel.md"
        same_suffix = self.home / "other/example/.jules/sentinel.md"
        repo = target.parents[1]
        run = guard.policy.evaluate_run_command
        self.assertIsNone(run("cat .jules/sentinel.md", policy))
        self.assertEqual(
            run("git add .jules/sentinel.md", policy), guard.policy.SENTINEL_DENIAL
        )
        self.lease()
        self.assertIsNone(run(f"git -C {repo} add .jules/sentinel.md", policy))
        self.assertIsNone(run(f"printf '%s' log >> {target}", policy))
        self.assertEqual(
            run(f"echo {repo}; printf '%s' log >> {same_suffix}", policy),
            guard.policy.SENTINEL_DENIAL,
        )
        self.assertEqual(
            run(f"tee {target} {same_suffix}", policy), guard.policy.SENTINEL_DENIAL
        )

    def test_command_classification(self) -> None:
        interactive = self.session()
        local = self.session(lastUserInput="[PROACTIVE-SWEEP] audit")
        for command, push, force in [
            ("git status && env -- git -C /repo push origin feature", True, False),
            ("sudo -n -u user command -p git push --force origin main", True, True),
            (
                "env -u FOO A=B bash -ec 'git push origin HEAD:refs/heads/trunk --force'",
                True,
                True,
            ),
            ("bash -c 'git status && env git push origin feature'", True, False),
            ("command git -c alias.ship=push ship origin feature", True, False),
            ("git push origin feature --force", True, False),
            ("git push origin +HEAD:feature", True, True),
            ("env git pu\\\nsh --force origin main", True, True),
            ("git log --oneline", False, False),
            ("env -i command -v git", False, False),
            ("echo 'text; git push --force origin main'", False, False),
        ]:
            with self.subTest(command=command):
                self.assertEqual(
                    guard.policy.evaluate_run_command(command, interactive) is not None,
                    force,
                )
                self.assertEqual(
                    guard.policy.evaluate_run_command(command, local) is not None, push
                )

    def test_gh_api_mutations_blocked_while_get_allowed(self) -> None:
        policy = self.session(lastUserInput="[PROACTIVE-SWEEP] audit")
        for cmd in (
            "gh api repos/o/r/issues -f title=x",
            "gh api repos/o/r/issues --field title=x",
            "command /usr/bin/gh api repos/o/r -XPATCH",
        ):
            with self.subTest(cmd=cmd):
                self.assertEqual(
                    guard.policy.evaluate_run_command(cmd, policy),
                    guard.policy.LOCAL_ONLY_DENIAL,
                )
        self.assertIsNone(guard.policy.evaluate_run_command("gh api repos/o/r", policy))

    def test_only_allowlisted_gh_reads_and_opted_in_drafts(self) -> None:
        local = self.session(lastUserInput="[PROACTIVE-SWEEP] audit")
        for session in (
            local,
            guard.policy.SessionPolicy(True, "sentinel", False),
            guard.policy.SessionPolicy(True, "bolt", True),
        ):
            for command in (
                "gh pr view 12",
                "gh pr checks 12",
                "gh api repos/o/r --method GET",
            ):
                with self.subTest(command=command, session=session):
                    self.assertIsNone(
                        guard.policy.evaluate_run_command(command, session)
                    )
            for command in (
                "gh pr comment 12 --body review",
                "gh issue comment 12 --body review",
                "gh api repos/o/r/issues/12/comments --method POST",
                "gh unknown-extension",
            ):
                with self.subTest(command=command, session=session):
                    self.assertEqual(
                        guard.policy.evaluate_run_command(command, session),
                        guard.policy.LOCAL_ONLY_DENIAL,
                    )

    def test_substitutions_are_checked_but_quoted_literals_are_not(self) -> None:
        local = self.session(lastUserInput="[PROACTIVE-SWEEP] audit")
        run = guard.policy.evaluate_run_command
        for command in (
            'printf "%s" "$(gh pr comment 12 --body review)"',
            'printf "%s" "`gh pr create --draft`"',
            "printf '%s' `gh pr comment 12 --body review`",
            'printf "%s" "$(printf "%s" "$(env git push origin feature)")"',
            "cat <<EOF\n$(gh pr comment 12 --body review)\nEOF\n",
        ):
            with self.subTest(command=command):
                self.assertEqual(run(command, local), guard.policy.LOCAL_ONLY_DENIAL)
        for command in (
            "printf '%s' '$(gh pr comment 12 --body review)'",
            "printf '%s' '`gh pr comment 12 --body review`'",
            r'printf "%s" "\$(gh pr comment 12 --body review)"',
            "cat <<'EOF'\n$(gh pr comment 12 --body review)\nEOF\n",
            'WT_PATH="$("$HOME/.gemini/config/proactive/scripts/proactive-worktree.sh" prepare --repo-path "$HOME/dev/example")"',
        ):
            with self.subTest(command=command):
                self.assertIsNone(run(command, local))

    def test_control_flow_does_not_discard_possible_primary_cwd(self) -> None:
        primary = self.home / "dev/example"
        worktree = guard.policy.worktrees_dir() / "candidate"
        for path in (primary, worktree):
            path.mkdir(parents=True)
        local = self.session(lastUserInput="[PROACTIVE-SWEEP] audit")
        run = guard.policy.evaluate_run_command
        for command in (
            f"cd {worktree} | cat; printf x > file",
            f"false && cd {worktree}; touch file",
            f"true || cd {worktree} && touch file",
            f"cd {worktree} && cat file || touch file",
            f"(cd {worktree}); touch file",
            f'cd {primary} && printf "%s" "$(touch file)"',
        ):
            with self.subTest(command=command):
                self.assertEqual(
                    run(command, local, primary), guard.policy.PRIMARY_DENIAL
                )
        self.assertIsNone(run(f"cd {worktree} && touch file", local, primary))

    def test_publication_requires_opt_in_and_explicit_active_lens(self) -> None:
        cmd = "gh pr create --draft --title 'Sentinel and CWE wording in release notes'"
        payload = {"lastUserInput": "[PROACTIVE-SWEEP] audit"}
        eval_cmd = guard.policy.evaluate_run_command
        with patch.dict(os.environ, {"AGY_PROACTIVE_LENS": "bolt"}):
            self.assertIsNotNone(eval_cmd(cmd, self.session(**payload)))
        with patch.dict(os.environ, {"AGY_PROACTIVE_ALLOW_DRAFT_PR": "1"}):
            self.assertIsNotNone(eval_cmd(cmd, self.session(**payload)))
            with patch.dict(os.environ, {"AGY_PROACTIVE_LENS": "bolt"}):
                policy = self.session(**payload)
                self.assertIsNone(eval_cmd(cmd, policy))
                self.assertIsNone(eval_cmd("env git push origin feature", policy))
                for command in (
                    "gh pr create --title='No draft flag'",
                    "gh pr create --title --draft",
                    "gh pr create --draft --draft=false",
                    "gh pr merge",
                    "gh api repos/o/r/pulls --method POST",
                ):
                    self.assertIsNotNone(eval_cmd(command, policy), command)

    def test_sentinel_context_persists_without_requiring_title_keywords(self) -> None:
        with patch.dict(
            os.environ,
            {"AGY_PROACTIVE_LENS": "sentinel", "AGY_PROACTIVE_ALLOW_DRAFT_PR": "1"},
        ):
            first = self.session(conversationId="persistent")
        with patch.dict(
            os.environ,
            {"AGY_PROACTIVE_LENS": "bolt", "AGY_PROACTIVE_ALLOW_DRAFT_PR": "1"},
        ):
            later = self.session(conversationId="persistent")
        for policy in (first, later):
            self.assertEqual(policy.lens, "sentinel")
            self.assertIn(
                "Sentinel",
                guard.policy.evaluate_run_command(
                    "gh pr create -d --title Refactor", policy
                ),
            )
        interactive = self.session()
        self.assertIsNone(
            guard.policy.evaluate_run_command(
                "gh pr create --title Vulnerability", interactive
            )
        )

    def test_lens_can_come_from_linked_worktree_metadata(self) -> None:
        worktree = guard.policy.worktrees_dir() / "candidate"
        git_dir = self.home / "dev/example/.git/worktrees/candidate"
        worktree.mkdir(parents=True)
        git_dir.mkdir(parents=True)
        (worktree / ".git").write_text(f"gitdir: {git_dir}\n")
        (git_dir / "gitdir").write_text(f"{worktree / '.git'}\n")
        meta = git_dir / "proactive-meta.json"
        with patch.dict(os.environ, {"AGY_PROACTIVE_ALLOW_DRAFT_PR": "1"}):
            for lens in ("sentinel", "bolt", "unrecognized"):
                meta.write_text(json.dumps({"lens": lens}))
                policy = self.session(cwd=str(worktree))
                self.assertEqual(policy.can_publish_drafts, lens == "bolt")
            meta.write_text(json.dumps({"lens": "bolt"}))
            (git_dir / "gitdir").write_text("/unrelated/.git\n")
            self.assertFalse(self.session(cwd=str(worktree)).can_publish_drafts)

    def test_shell_blocks_primary_writes_but_preserves_reads_and_worktree_writes(
        self,
    ) -> None:
        local = self.session(lastUserInput="[PROACTIVE-SWEEP] audit")
        interactive = self.session()
        primary = self.home / "dev/example"
        primary.mkdir(parents=True)
        worktree = guard.policy.worktrees_dir() / "candidate"
        worktree.mkdir(parents=True)
        move = self.home / "alias"
        move.symlink_to(primary, target_is_directory=True)
        for command in (
            'printf "%s" change >"$HOME/dev/example/file"',
            "tee ${HOME}/dev/example/file",
            "sed -i '' -e s/one/two/ ~/dev/example/file",
            f"cp file {primary}/file",
            f"touch {move}/file",
            f"env -C {primary} touch file",
            f"git -C {primary} add file",
            f"cd {primary} && command touch ./file",
            f"cd {primary}; bash -c 'touch file'",
            f"python3 -c 'from pathlib import Path; Path(\"{primary}/file\").touch()'",
            f"python3 - <<'PY'\nPath(\"{primary}/file\").touch()\nPY\n",
        ):
            with self.subTest(command=command):
                self.assertEqual(
                    guard.policy.evaluate_run_command(command, local, worktree),
                    guard.policy.PRIMARY_DENIAL,
                )
                self.assertIsNone(
                    guard.policy.evaluate_run_command(command, interactive, worktree)
                )
        self.assertEqual(
            guard.policy.evaluate_run_command("printf x > file", local, primary),
            guard.policy.PRIMARY_DENIAL,
        )
        for command in (
            "printf x > file",
            "cat > file <<'EOF'\nIt's a local report with gh pr create text.\nEOF\n",
            f"git -C {primary} status --short",
            f"bash -c 'cat {primary}/file'",
            "printf '%s' 'literal > characters'",
            f'"$HOME/.gemini/config/proactive/scripts/proactive-worktree.sh" preflight --repo-path {primary}',
        ):
            with self.subTest(command=command):
                self.assertIsNone(
                    guard.policy.evaluate_run_command(command, local, worktree)
                )
        self.assertIsNone(guard.policy.evaluate_run_command("cat file", local, primary))

    def test_pretool_uses_runner_cwd_for_file_and_shell_targets(self) -> None:
        for name, args in (
            ("edit_file", {"Path": "file"}),
            ("run_command", {"CommandLine": "printf x > file"}),
            ("run_command", {"CommandLine": "touch file", "Cwd": "./example"}),
        ):
            with self.subTest(name=name, args=args):
                payload = {
                    "cwd": str(self.home / "dev"),
                    "lastUserInput": "[PROACTIVE-SWEEP] audit",
                    "toolCall": {"name": name, "args": args},
                }
                self.assertEqual(
                    self.pretool(json.dumps(payload)),
                    {"decision": "deny", "reason": guard.policy.PRIMARY_DENIAL},
                )

    def test_proactive_shell_cannot_request_sandbox_bypass(self) -> None:
        payload = {
            "lastUserInput": "[PROACTIVE-SWEEP] audit",
            "toolCall": {
                "name": "run_command",
                "args": {"CommandLine": "pwd", "BypassSandbox": True},
            },
        }
        self.assertEqual(self.pretool(json.dumps(payload))["decision"], "deny")


class ProactiveCliRegressions(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.home = self.root / "home"
        self.home.mkdir()
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.env = os.environ.copy()
        self.env.update(
            HOME=str(self.home), PATH=f"{self.bin}{os.pathsep}{os.environ['PATH']}"
        )
        self.env.pop("BASH_ENV", None)

    def run_script(
        self, script: Path, *args: str | Path
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["bash", str(script), *map(str, args)],
            env=self.env,
            text=True,
            capture_output=True,
            timeout=20,
            check=False,
        )

    def test_collision_gate_fails_closed_at_list_limit(self) -> None:
        gh = self.bin / "gh"
        for count, expected in [(99, 0), (100, 5)]:
            with self.subTest(count=count):
                gh.write_text(
                    "#!/bin/sh\nprintf '%s\\n' '"
                    + json.dumps([{"files": [], "changedFiles": 0}] * count)
                    + "'\n"
                )
                gh.chmod(0o755)
                result = self.run_script(
                    WORKTREE,
                    "check-collisions",
                    "--repo",
                    "owner/repo",
                    "--file",
                    "src/x.py",
                )
                self.assertEqual(result.returncode, expected, result.stderr)
                if expected:
                    self.assertIn("100 PR limit", result.stderr)

    def test_collision_gate_requires_complete_files_even_when_other_pr_collides(
        self,
    ) -> None:
        gh = self.bin / "gh"
        data = [
            {"number": 1, "files": [{"path": "src/x.py"}], "changedFiles": 1},
            {"number": 2, "files": [], "changedFiles": 1},
        ]
        gh.write_text("#!/bin/sh\nprintf '%s\\n' '" + json.dumps(data) + "'\n")
        gh.chmod(0o755)
        result = self.run_script(
            WORKTREE, "check-collisions", "--repo", "owner/repo", "--file", "src/x.py"
        )
        self.assertEqual(result.returncode, 5, result.stderr)
        self.assertIn("lists 0 of 1", result.stderr)

    def test_missed_audit_preserves_existing_digest(self) -> None:
        reports = self.home / ".gemini/antigravity/proactive-reports"
        reports.mkdir(parents=True)
        digest = reports / "2026-06-01-example.md"
        digest.write_text("existing successful digest\n")
        result = self.run_script(
            CTL, "audit-missed", "--date", "2026-06-01", "--repo", "owner/example"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("PRESENT:", result.stdout)
        self.assertEqual(digest.read_text(), "existing successful digest\n")

    def test_sync_links_skills_and_hook_preserves_backups_and_is_idempotent(
        self,
    ) -> None:
        repo = self.root / "repo"
        skills = repo / "configs/antigravity/skills"
        (skills / "proactive-bolt").mkdir(parents=True)
        (skills / "not-a-directory").write_text("ignore")
        hooks = repo / "configs/antigravity/hooks.json"
        hooks.write_text("{}\n")
        config = self.home / ".gemini/config"
        (config / "skills/proactive-bolt").mkdir(parents=True)
        (config / "skills/proactive-bolt/old.txt").write_text("old skill")
        (config / "hooks.json").write_text("old hooks")
        self.env["REPO_ROOT"] = str(repo)
        for _ in range(2):
            result = self.run_script(SYNC)
            self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            (config / "skills/proactive-bolt").resolve(),
            (skills / "proactive-bolt").resolve(),
        )
        self.assertEqual((config / "hooks.json").resolve(), hooks.resolve())
        self.assertEqual(
            len(list((config / "skills").glob("proactive-bolt.backup.*"))), 1
        )
        self.assertEqual(
            next((config / "skills").glob("proactive-bolt.backup.*"))
            .joinpath("old.txt")
            .read_text(),
            "old skill",
        )
        self.assertEqual(
            next(config.glob("hooks.json.backup.*")).read_text(), "old hooks"
        )
        self.assertFalse((config / "skills/not-a-directory").exists())
        for name in ("proactive-reports", "worktrees"):
            self.assertEqual(
                (self.home / ".gemini/antigravity" / name).stat().st_mode & 0o777, 0o700
            )

    def test_sync_without_skills_does_not_install_hook(self) -> None:
        repo = self.root / "repo"
        (repo / "configs/antigravity").mkdir(parents=True)
        (repo / "configs/antigravity/hooks.json").write_text("{}")
        self.env["REPO_ROOT"] = str(repo)
        result = self.run_script(SYNC)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((self.home / ".gemini/config/hooks.json").exists())

    def test_sync_uses_copy_on_deploy_when_ctl_is_present(self) -> None:
        for script_mode in (0o755, 0o644):
            with self.subTest(script_mode=oct(script_mode)):
                case_root = self.root / f"ctl_{script_mode:o}"
                repo = case_root / "repo"
                home = case_root / "home"
                home.mkdir(parents=True)
                skills = repo / "configs/antigravity/skills"
                for name in (
                    "proactive-sentinel",
                    "proactive-bolt",
                    "proactive-palette",
                    "proactive-code-health",
                    "proactive-repo-sweep",
                ):
                    (skills / name).mkdir(parents=True)
                    (skills / name / "SKILL.md").write_text(f"# {name}\n")
                hook_sources = repo / "configs/antigravity/hooks"
                hook_sources.mkdir(parents=True)
                for src in GUARD.parent.glob("proactive*.py"):
                    (hook_sources / src.name).write_text(src.read_text())
                (repo / "configs/antigravity/hooks.json").write_text("{}\n")
                scripts_dir = repo / "scripts"
                scripts_dir.mkdir(parents=True)
                for src in (CTL, WORKTREE):
                    dst = scripts_dir / src.name
                    dst.write_text(src.read_text())
                    dst.chmod(script_mode)
                self.env["REPO_ROOT"] = str(repo)
                self.env["HOME"] = str(home)
                try:
                    result = self.run_script(SYNC)
                finally:
                    self.env["HOME"] = str(self.home)
                self.assertEqual(result.returncode, 0, result.stderr)
                config = home / ".gemini/config"
                self.assertFalse((config / "hooks.json").is_symlink())
                self.assertEqual((config / "hooks.json").read_text(), "{}\n")
                self.assertFalse((config / "skills/proactive-bolt").is_symlink())
                self.assertEqual(
                    (config / "skills/proactive-bolt/SKILL.md").read_text(),
                    "# proactive-bolt\n",
                )
                self.assertTrue(
                    (config / "proactive/scripts/proactive-worktree.sh").is_file()
                )
                installed_guard = config / "proactive/hooks/proactive-guard.py"
                call = json.dumps(
                    {
                        "toolCall": {
                            "name": "run_command",
                            "args": {"CommandLine": "pwd"},
                        }
                    }
                )
                result = subprocess.run(
                    [sys.executable, str(installed_guard)],
                    input=call,
                    env={**self.env, "HOME": str(home)},
                    text=True,
                    capture_output=True,
                    check=True,
                    timeout=10,
                )
                self.assertEqual(json.loads(result.stdout), {"decision": "allow"})
                # If an installation is partial, still emit an explicit deny.
                installed_guard.with_name("proactive_shell.py").unlink()
                result = subprocess.run(
                    [sys.executable, str(installed_guard)],
                    input=call,
                    env={**self.env, "HOME": str(home)},
                    text=True,
                    capture_output=True,
                    check=True,
                    timeout=10,
                )
                self.assertEqual(json.loads(result.stdout)["decision"], "deny")

    def test_sync_refuses_to_activate_deployed_configs_when_ctl_missing(self) -> None:
        repo = self.root / "repo"
        (repo / "configs/antigravity/skills/proactive-bolt").mkdir(parents=True)
        (repo / "configs/antigravity/skills/proactive-bolt/SKILL.md").write_text(
            "`$HOME/.gemini/config/proactive/scripts/proactive-worktree.sh`\n"
        )
        (repo / "configs/antigravity/hooks.json").write_text(
            '{"proactive-safety-guard":{"command":"python3 \\"$HOME/.gemini/config/proactive/hooks/proactive-guard.py\\""}}\n'
        )
        self.env["REPO_ROOT"] = str(repo)
        result = self.run_script(SYNC)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Missing required controller", result.stderr)
        self.assertFalse((self.home / ".gemini/config/hooks.json").exists())
        self.assertFalse((self.home / ".gemini/config/skills/proactive-bolt").exists())


if __name__ == "__main__":
    unittest.main()
