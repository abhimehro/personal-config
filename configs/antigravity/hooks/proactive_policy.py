"""Filesystem lease and publishing rules for the proactive hook."""

from __future__ import annotations

import json
import os
import re
import time
from collections.abc import Iterator
from itertools import chain
from pathlib import Path
from typing import Any, NamedTuple

from proactive_shell import (
    ENV_ASSIGNMENT_RE,
    SHELL_WRAPPERS,
    ShellCommand,
    as_path,
    consume_option,
    find_shell_command_arg,
    home_dir,
    iter_shell_commands,
    shell_scripts,
)

REPO_NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
PROTECTED_BRANCH_RE = re.compile(r"(?:^|:)(?:refs/heads/)?(?:main|master|trunk)$")
SENTINEL_PATH = Path(".jules/sentinel.md")

GIT_VALUE_OPTIONS = frozenset(
    {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--config-env"}
)
GIT_PUSH_VALUE_OPTIONS = frozenset(
    {
        "-o",
        "--push-option",
        "--repo",
        "--receive-pack",
        "--exec",
        "--recurse-submodules",
    }
)
GIT_PUSH_CLUSTER = re.compile(r"-([dfnquv]*)(o.*)?$")
READ_ONLY_GIT = frozenset(
    {"status", "log", "show", "diff", "rev-parse", "ls-files", "ls-tree"}
)
READ_ONLY_COMMANDS = frozenset(
    [
        "cat",
        "cd",
        "diff",
        "echo",
        "false",
        "grep",
        "head",
        "ls",
        "printf",
        "pwd",
        "rg",
        "stat",
        "tail",
        "test",
        "true",
        "wc",
        "which",
    ]
)
WORKTREE_HELPER_ACTIONS = frozenset(
    {"preflight", "prepare", "check-collisions", "check-throttle", "verify"}
)
GH_API_METHOD_OPTIONS = frozenset({"-X", "--method"})
GH_API_VALUE_OPTIONS = GH_API_METHOD_OPTIONS | {
    "-H",
    "-p",
    "-q",
    "-t",
    "--cache",
    "--header",
    "--hostname",
    "--jq",
    "--preview",
    "--template",
}
GH_API_READ_OPTIONS = GH_API_VALUE_OPTIONS | {
    "-h",
    "-i",
    "--help",
    "--include",
    "--paginate",
    "--silent",
    "--slurp",
}
GH_PR_VALUE_OPTIONS = frozenset(
    [
        "-a",
        "--assignee",
        "-B",
        "--base",
        "-b",
        "--body",
        "-F",
        "--body-file",
        "-H",
        "--head",
        "-l",
        "--label",
        "-m",
        "--milestone",
        "-p",
        "--project",
        "-r",
        "--reviewer",
        "-T",
        "--template",
        "-t",
        "--title",
        "-R",
        "--repo",
    ]
)
GH_READ_COMMANDS = {
    "auth": {"status"},
    "issue": {"list", "status", "view"},
    "pr": {"checks", "diff", "list", "status", "view"},
    "repo": {"list", "view"},
    "run": {"list", "view"},
    "search": {"code", "commits", "issues", "prs", "repos"},
    "workflow": {"list", "view"},
}
WATCH_VALUE_OPTIONS = frozenset({"-n", "--interval"})
PRIMARY_DENIAL = (
    "Blocked direct edit to primary checkout under ~/dev during proactive sweep. "
    "Edit inside the isolated worktree created by proactive-worktree.sh instead."
)
SENTINEL_DENIAL = (
    "Blocked pre-merge modification of .jules/sentinel.md. "
    "Use the local proactive reports directory until a verified post-merge lease exists."
)
LOCAL_ONLY_DENIAL = (
    "Blocked remote push/PR mutation during local-only (2B) proactive pilot."
)


class SessionPolicy(NamedTuple):
    """Restrictions established for the current tool call's conversation."""

    proactive: bool
    lens: str | None
    can_publish_drafts: bool


def reports_dir() -> Path:
    """Return the directory used for local digests and guard state."""
    return home_dir() / ".gemini" / "antigravity" / "proactive-reports"


def _dev_root() -> Path:
    return home_dir() / "dev"


def load_json_dict(path: Path) -> dict[str, Any]:
    """Read a JSON object, returning {} for a missing file, I/O error, or invalid JSON."""
    if not path.is_file():
        return {}
    try:
        obj = json.loads(
            path.read_text(encoding="utf-8"),
            parse_constant=reject_json_constant,
            object_pairs_hook=unique_json_object,
        )
        return obj if isinstance(obj, dict) else {}
    except (OSError, ValueError, RecursionError):
        return {}


def is_under_root(path: Path, root: Path) -> bool:
    """Test containment for paths normalized by the caller."""
    return path == root or root in path.parents


def _is_sentinel_path(path: Path) -> bool:
    return path.parts[-2:] == SENTINEL_PATH.parts


def _has_valid_sentinel_lease(target_path: Path | None) -> bool:
    """A lease unlocks only the named primary checkout's Sentinel journal."""
    if target_path is None:
        return False
    lease = load_json_dict(reports_dir() / ".sentinel-post-merge-lease.json")
    expires_at = lease.get("expires_at")
    repo_name = lease.get("repo_name")
    if not isinstance(repo_name, str) or not REPO_NAME_RE.fullmatch(repo_name):
        return False
    if not _lease_is_current(expires_at):
        return False
    dev = _dev_root().resolve()
    repo = dev / repo_name
    # Reject redirected repository roots, including symlinks to another repo.
    resolved = target_path.resolve()
    if repo.resolve() != repo or repo not in resolved.parents:
        return False
    # Check the resolved target and the intended journal, not a suffix or an
    # incidental occurrence of the repository name elsewhere in a command.
    return resolved == (repo / SENTINEL_PATH).resolve()


def _lease_is_current(expires_at: object) -> bool:
    if not isinstance(expires_at, (int, float)) or isinstance(expires_at, bool):
        return False
    return time.time() < expires_at < float("inf")


def _is_under_dev_root(path: Path) -> bool:
    # Block writes via either a symlink into ~/dev or an entry in ~/dev whose
    # final component might be replaced rather than followed by the command.
    lexical = Path(os.path.abspath(path))
    return is_under_root(lexical, _dev_root()) or is_under_root(
        path.resolve(), _dev_root().resolve()
    )


def check_file_target(value: str, is_proactive: bool, cwd: Path | None) -> str | None:
    """Check a literal write target against the lease and checkout boundaries."""
    path = as_path(value, cwd)
    if _needs_sentinel_lease(value, path):
        return SENTINEL_DENIAL
    if _is_proactive_checkout(path, is_proactive):
        return PRIMARY_DENIAL
    return None


def _needs_sentinel_lease(value: str, path: Path | None) -> bool:
    return _targets_sentinel(value, path) and not _has_valid_sentinel_lease(path)


def _is_proactive_checkout(path: Path | None, is_proactive: bool) -> bool:
    if path is None or not is_proactive:
        return False
    return _is_under_dev_root(path)


def _targets_sentinel(value: str, path: Path | None) -> bool:
    return _is_sentinel_path(Path(value)) or (
        path is not None and _is_sentinel_path(path.resolve())
    )


def _git_options_and_operands(
    git_args: list[str],
) -> tuple[list[tuple[str, str]], list[str]]:
    options: list[tuple[str, str]] = []
    idx = 0
    while idx < len(git_args) and git_args[idx].startswith("-"):
        if git_args[idx] == "--":
            return options, []
        idx, opt, value = consume_option(git_args, idx, GIT_VALUE_OPTIONS)
        options.append((opt, value))
    return options, git_args[idx:]


def _is_push_alias(value: str) -> bool:
    config = value.lower()
    return config.startswith("alias.") and "push" in config


def _git_subcommand_and_args(git_args: list[str]) -> tuple[str, list[str], bool]:
    """Return (subcommand, operands, inline push alias) after Git global flags."""
    options, operands = _git_options_and_operands(git_args)
    push_alias = any(_is_push_alias(value) for opt, value in options if opt == "-c")
    if not operands:
        return "", [], push_alias
    return operands[0], operands[1:], push_alias


def _git_cwd(args: list[str], cwd: Path | None) -> Path | None:
    options, _ = _git_options_and_operands(args)
    for opt, value in options:
        if opt == "-C" and value:
            cwd = as_path(value, cwd)
    return cwd


def _is_git_push(git_args: list[str]) -> bool:
    sub, _, push_alias = _git_subcommand_and_args(git_args)
    return sub == "push" or push_alias


def _is_force_flag(arg: str) -> bool:
    if arg.startswith("--"):
        return arg.partition("=")[0] in {
            "--force",
            "--force-with-lease",
            "--force-if-includes",
        }
    cluster = GIT_PUSH_CLUSTER.fullmatch(arg)
    return bool(cluster and "f" in cluster[1])


def _push_options_and_operands(args: list[str]) -> tuple[list[str], list[str]]:
    options: list[str] = []
    operands: list[str] = []
    idx = 0
    while idx < len(args) and args[idx] != "--":
        idx = _read_push_argument(args, idx, options, operands)
    return options, operands + args[idx + 1 :]


def _read_push_argument(
    args: list[str], idx: int, options: list[str], operands: list[str]
) -> int:
    if not args[idx].startswith("-"):
        operands.append(args[idx])
        return idx + 1
    next_idx, option = _consume_push_option(args, idx)
    options.append(option)
    return next_idx


def _consume_push_option(args: list[str], idx: int) -> tuple[int, str]:
    cluster = GIT_PUSH_CLUSTER.fullmatch(args[idx])
    # An o at the end of a short cluster consumes the next word. If it has
    # attached text, every character after o belongs to the option value.
    if cluster and cluster[2] == "o":
        return idx + 2, args[idx]
    next_idx, option, _ = consume_option(args, idx, GIT_PUSH_VALUE_OPTIONS)
    return next_idx, option


def _is_protected_force_push_args(args: list[str], has_push_alias: bool) -> bool:
    options, operands = _push_options_and_operands(args)
    # A mirror update is forced even without a separate --force option.
    if "--mirror" in options or any(map(_is_plus_refspec, operands)):
        return True
    if not any(map(_is_force_flag, options)):
        return False
    if has_push_alias or {"--all", "--branches"}.intersection(options):
        return True
    return len(operands) <= 1 or any(map(_is_protected_refspec, operands))


def _is_plus_refspec(token: str) -> bool:
    return token.startswith("+") and len(token) > 1


def _is_protected_refspec(refspec: str) -> bool:
    return refspec == ":" or PROTECTED_BRANCH_RE.search(refspec) is not None


def _is_force_push_to_protected(git_args: list[str]) -> bool:
    sub, args, push_alias = _git_subcommand_and_args(git_args)
    if sub == "push" or push_alias:
        return _is_protected_force_push_args(args, push_alias)
    return False


def _is_git_read_only(git_args: list[str]) -> bool:
    sub, args, push_alias = _git_subcommand_and_args(git_args)
    return (
        sub in READ_ONLY_GIT
        and not push_alias
        and not any(arg.partition("=")[0] == "--output" for arg in args)
    )


def _is_worktree_helper(argv: list[str]) -> bool:
    # This deployed helper intentionally maintains Git metadata, not files in
    # the primary working tree; proactive sweeps need it to create worktrees.
    helper = home_dir() / ".gemini/config/proactive/scripts/proactive-worktree.sh"
    return (
        as_path(argv[0]) == helper
        and len(argv) > 1
        and argv[1] in WORKTREE_HELPER_ACTIONS
    )


def _is_read_only(argv: list[str], name: str) -> bool:
    """Allow known reads to reference the primary checkout."""
    if name in READ_ONLY_COMMANDS:
        return True
    if name == "git":
        return _is_git_read_only(argv[1:])
    if name in SHELL_WRAPPERS:
        return find_shell_command_arg(argv) is not None  # Inspected separately.
    if name == "gh":
        # A draft request is a remote operation evaluated by publishing policy.
        return argv[1:3] == ["pr", "create"] or _is_read_only_gh_command(argv[1:])
    return _is_worktree_helper(argv)


def _path_operands(argv: list[str]) -> Iterator[str]:
    for arg in argv:
        if "=" in arg and (arg.startswith("-") or ENV_ASSIGNMENT_RE.match(arg)):
            yield arg.partition("=")[2]
        elif arg and not arg.startswith("-"):
            yield arg


def _embedded_path_denial(value: str, is_proactive: bool) -> str | None:
    """Conservatively catch literal protected paths passed to scripts as text."""
    if is_proactive:
        prefixes = (str(_dev_root()), "~/dev", "$HOME/dev", "${HOME}/dev")
        for prefix in prefixes:
            if re.search(rf"(?<![\w/]){re.escape(prefix)}(?=$|[/\s'\";,)])", value):
                return PRIMARY_DENIAL
    if re.search(r"\.jules/sentinel\.md(?=$|[\s'\";,)])", value):
        # A script literal is not enough to prove the actual file targeted.
        return SENTINEL_DENIAL
    return None


def _shell_target_denial(command: ShellCommand, is_proactive: bool) -> str | None:
    if command.outputs:
        return _first_denial(
            check_file_target(target, is_proactive, command.cwd)
            for target in command.outputs
        )
    if not command.argv:
        return None
    name = os.path.basename(command.argv[0])
    if _is_read_only(command.argv, name):
        return None
    return _shell_mutation_denial(command, name, is_proactive)


def _shell_mutation_denial(
    command: ShellCommand, name: str, is_proactive: bool
) -> str | None:
    effective_cwd = command.cwd
    if name == "git":
        effective_cwd = _git_cwd(command.argv[1:], effective_cwd)
    if _is_proactive_checkout(effective_cwd, is_proactive):
        return PRIMARY_DENIAL
    operands = chain(_path_operands(command.argv), command.inputs)
    return _shell_operand_denial(operands, effective_cwd, is_proactive)


def _shell_operand_denial(
    operands: Iterator[str], cwd: Path | None, is_proactive: bool
) -> str | None:
    for target in operands:
        if reason := check_file_target(target, is_proactive, cwd):
            return reason
        if not _is_sentinel_path(Path(target)) and (
            reason := _embedded_path_denial(target, is_proactive)
        ):
            return reason
    return None


def _is_gh_api_read_only(args: list[str]) -> bool:
    idx = 0
    while idx < len(args) and args[idx] != "--":
        idx, opt, value = consume_option(args, idx, GH_API_VALUE_OPTIONS)
        if _is_gh_write_option(opt, value):
            return False
    return True


def _is_gh_write_option(opt: str, value: str) -> bool:
    if opt in GH_API_METHOD_OPTIONS:
        return value.upper() not in {"GET", "HEAD"}
    # Unknown short clusters can conceal a method, field, or body option.
    # Do not let an unrecognized option establish that the request is a read.
    return opt.startswith("-") and opt not in GH_API_READ_OPTIONS


def _is_draft_pr(args: list[str]) -> bool:
    """Check a real draft option, not text in a title, body, or path."""
    idx = 0
    draft = False
    while idx < len(args):
        arg = args[idx]
        if arg == "--":
            break
        idx, opt, value = consume_option(args, idx, GH_PR_VALUE_OPTIONS)
        if opt in {"-d", "--draft"}:
            draft = value in {"", "true"}
    return draft


def _evaluate_gh_command(args: list[str], policy: SessionPolicy) -> str | None:
    if not policy.proactive:
        return None
    verb = args[:2]
    if verb == ["pr", "merge"]:
        return "Blocked autonomous PR merge during proactive sweep."
    if verb == ["pr", "create"]:
        return _evaluate_pr_create(args[2:], policy)
    if _is_read_only_gh_command(args):
        return None
    return LOCAL_ONLY_DENIAL


def _is_read_only_gh_command(args: list[str]) -> bool:
    if args[:1] == ["api"]:
        return _is_gh_api_read_only(args[1:])
    if len(args) < 2:
        return args in (["--version"], ["--help"])
    group, verb = args[:2]
    return verb in GH_READ_COMMANDS.get(group, ())


def _evaluate_pr_create(args: list[str], policy: SessionPolicy) -> str | None:
    if policy.lens == "sentinel":
        return (
            "Blocked public PR creation for the Sentinel lens; "
            "keep findings local or use a private advisory."
        )
    if not policy.can_publish_drafts:
        return LOCAL_ONLY_DENIAL
    if not _is_draft_pr(args):
        return "Proactive sweeps may open draft PRs only."
    return None


def evaluate_run_command(
    cmd: str, policy: SessionPolicy, cwd: Path | None = None
) -> str | None:
    """Check each executable and each mutation target, never running shell text."""
    return _first_denial(
        _command_denial(command, policy) for command in iter_shell_commands(cmd, cwd)
    )


def _first_denial(reasons: Iterator[str | None]) -> str | None:
    return next(filter(None, reasons), None)


def _command_denial(command: ShellCommand, policy: SessionPolicy) -> str | None:
    if reason := _shell_target_denial(command, policy.proactive):
        return reason
    if not command.argv:
        return None
    return _dispatch_executable(command, policy)


def _dispatch_executable(command: ShellCommand, policy: SessionPolicy) -> str | None:
    name = os.path.basename(command.argv[0])
    if evaluate := GIT_AND_GH_EVALUATORS.get(name):
        return evaluate(command.argv[1:], policy)
    if name == "watch":
        return evaluate_run_command(
            _watch_command(command.argv[1:]), policy, command.cwd
        )
    if name in SHELL_WRAPPERS or _is_read_only(command.argv, name):
        return None  # The walker inspects direct shell scripts separately.
    return _first_denial(
        _forwarded_command_denial(command.argv[idx:], command, policy)
        for idx, word in enumerate(command.argv[1:], 1)
        if os.path.basename(word) in FORWARDED_EXECUTABLES
    )


def _forwarded_command_denial(
    argv: list[str], command: ShellCommand, policy: SessionPolicy
) -> str | None:
    # Keep the original wrapper visible to checkout checks (some write
    # files). Inspect explicit forwarded executables even for unknown wrappers.
    name = os.path.basename(argv[0])
    if evaluate := GIT_AND_GH_EVALUATORS.get(name):
        return evaluate(argv[1:], policy)
    if name == "watch":
        return evaluate_run_command(_watch_command(argv[1:]), policy, command.cwd)
    return _first_denial(
        evaluate_run_command(script, policy, command.cwd)
        for script in shell_scripts(argv, command.inputs)
    )


def _watch_command(args: list[str]) -> str:
    idx = 0
    while idx < len(args) and args[idx].startswith("-"):
        if args[idx] == "--":
            return " ".join(args[idx + 1 :])
        idx, _, _ = consume_option(args, idx, WATCH_VALUE_OPTIONS)
    return " ".join(args[idx:])


def _evaluate_git_command(args: list[str], policy: SessionPolicy) -> str | None:
    if _is_force_push_to_protected(args):
        return "Blocked force-push or +refspec push to protected branch."
    if _is_local_only(policy) and _is_git_push(args):
        return LOCAL_ONLY_DENIAL
    return None


def _is_local_only(policy: SessionPolicy) -> bool:
    return policy.proactive and not policy.can_publish_drafts


GIT_AND_GH_EVALUATORS = {"git": _evaluate_git_command, "gh": _evaluate_gh_command}
FORWARDED_EXECUTABLES = SHELL_WRAPPERS | GIT_AND_GH_EVALUATORS.keys() | {"watch"}


def reject_json_constant(_: str) -> Any:
    """Reject the non-standard constants accepted by Python's JSON decoder."""
    raise ValueError("not a JSON value")


def unique_json_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """Reject ambiguous duplicate keys instead of silently choosing a value."""
    obj: dict[str, Any] = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError("ambiguous JSON field")
        obj[key] = value
    return obj
