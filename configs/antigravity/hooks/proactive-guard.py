#!/usr/bin/env python3
# pylint: disable=invalid-name
"""Antigravity PreToolUse defense-in-depth safety guard for proactive workflows."""

from __future__ import annotations

import json
import os
import re
import shlex
import stat
import sys
import time
from collections.abc import Generator, Iterator
from pathlib import Path
from typing import Any, NamedTuple

PROACTIVE_PREFIX = "[PROACTIVE-SWEEP]"
ONE_DAY_SECONDS = 86400
DRAFT_LENSES = frozenset({"bolt", "palette", "code-health"})
LENSES = DRAFT_LENSES | {"sentinel"}
REPO_NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
PROTECTED_BRANCH_RE = re.compile(r"(?:^|:)(?:refs/heads/)?(?:main|master|trunk)$")
ENV_ASSIGNMENT_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")
SENTINEL_PATH = Path(".jules/sentinel.md")

# Tokenize the shell syntax we inspect without expanding variables or running
# anything. Keep operator tokens separate from identical, quoted argument text.
SHELL_TOKEN_RE = re.compile(
    r"(?P<space>[ \t\r]+|\\\n)|(?P<comment>\#[^\n]*)"
    r"|(?P<redirect>(?:[0-9]+)?(?:<<<|<<-|<<|<>|>>|>\||>&|<&|[<>])|&>>?)"
    r"|(?P<separator>[;&|()\n])"
    r"""|(?P<word>(?:'[^']*'|"(?:\\.|[^"\\])*"|\\.|[^\s'";&|()<>\\])+)""",
    re.DOTALL,
)
SHELL_WRAPPERS = frozenset({"agent-zsh", "agent-bash", "bash", "zsh", "sh"})
PREFIX_VALUE_OPTIONS = {
    "command": "",
    "env": "-C --chdir -u --unset -S --split-string -a --argv0",
    "sudo": "-u --user -g --group -h --host -p --prompt -C --close-from "
    "-D --chdir -R --chroot -r --role -t --type -T --command-timeout",
    "exec": "-a",
    "builtin": "",
}
GIT_VALUE_OPTIONS = frozenset(
    {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--config-env"}
)
READ_ONLY_GIT = frozenset(
    {"status", "log", "show", "diff", "rev-parse", "ls-files", "ls-tree"}
)
READ_ONLY_COMMANDS = frozenset(
    {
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
    }
)
WORKTREE_HELPER_ACTIONS = frozenset(
    {"preflight", "prepare", "check-collisions", "verify"}
)
GH_PR_MUTATIONS = frozenset(
    {"create", "merge", "ready", "close", "review", "edit", "reopen", "update-branch"}
)
SHELL_COMMAND_PREFIXES = frozenset(
    {"if", "elif", "then", "while", "until", "do", "else", "{", "!"}
)
GH_API_WRITE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
GH_API_WRITE_OPTIONS = frozenset({"-f", "-F", "--field", "--raw-field", "--input"})
FILE_TOOLS = frozenset(
    {"write_file", "edit_file", "multi_edit_file", "replace_file_content"}
)
FILE_PATH_KEYS = ("Path", "path", "TargetFile", "targetFile", "filePath", "file_path")
COMMAND_KEYS = ("CommandLine", "command")
COMMAND_CWD_KEYS = ("Cwd", "cwd", "WorkingDirectory", "workingDirectory")

INVALID_PAYLOAD = "Blocked malformed Antigravity PreToolUse payload."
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
    is_proactive: bool
    lens: str | None
    can_publish_drafts: bool


class ShellCommand(NamedTuple):
    argv: list[str]
    cwd: Path | None
    outputs: list[str]


def _home_dir() -> Path:
    return Path(os.environ.get("HOME") or str(Path.home()))


def _reports_dir() -> Path:
    return _home_dir() / ".gemini" / "antigravity" / "proactive-reports"


def _worktrees_dir() -> Path:
    return _home_dir() / ".gemini" / "antigravity" / "worktrees"


def _dev_root() -> Path:
    return _home_dir() / "dev"


def _emit(decision: str, reason: str = "") -> int:
    out: dict[str, str] = {"decision": decision}
    if reason:
        out["reason"] = reason
    sys.stdout.write(json.dumps(out) + "\n")
    return 0


def _load_json_dict(path: Path) -> dict[str, Any]:
    """Read a JSON object, returning {} for a missing file, I/O error, or invalid JSON."""
    if not path.is_file():
        return {}
    try:
        obj = json.loads(
            path.read_text(encoding="utf-8"),
            parse_constant=_reject_json_constant,
            object_pairs_hook=_unique_json_object,
        )
        return obj if isinstance(obj, dict) else {}
    except (OSError, ValueError, RecursionError):
        return {}


def _save_private_json(path: Path, data: dict[str, Any]) -> None:
    """Replace a JSON file atomically with 0600/0700 permissions, ignoring OSError."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.parent.chmod(stat.S_IRWXU)
        tmp_path = path.parent / f".tmp.{path.name}.{os.getpid()}.{time.time_ns()}"
        tmp_fd = os.open(
            tmp_path,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL,
            stat.S_IRUSR | stat.S_IWUSR,
        )
        try:
            with open(tmp_fd, "w", encoding="utf-8", closefd=False) as tmp_file:
                tmp_file.write(json.dumps(data, indent=2) + "\n")
                tmp_file.flush()
            os.fsync(tmp_fd)
        finally:
            os.close(tmp_fd)
        os.replace(tmp_path, path)
    except OSError:
        pass


def _as_path(value: str, cwd: Path | None = None) -> Path | None:
    """Resolve literal shell home prefixes and anchor known relative paths."""
    value = value.removeprefix("file://")
    for prefix in ("~", "$HOME", "${HOME}"):
        if value == prefix or value.startswith(prefix + "/"):
            value = str(_home_dir()) + value[len(prefix) :]
            break
    path = Path(value)
    if path.is_absolute():
        return path
    return cwd / path if cwd is not None else None


def _is_under_root(path: Path, root: Path) -> bool:
    return path == root or root in path.parents


def _has_worktree_workspace(paths: list[Path], worktrees: Path) -> bool:
    return any(_is_under_root(path, worktrees) for path in paths)


def _active_worktree_lens(path: Path, worktrees: Path) -> str | None:
    """Read prepare's metadata through Git's linked-worktree pointer and backlink."""
    if worktrees not in path.parents:
        return None
    worktree = worktrees / path.relative_to(worktrees).parts[0]
    git_file = worktree / ".git"
    try:
        # Only linked worktrees created by prepare carry this metadata.
        if not git_file.is_file():
            return None
        link = git_file.read_text(encoding="utf-8").strip()
        if not link.startswith("gitdir: "):
            return None
        git_dir = worktree / link.removeprefix("gitdir: ")
        backlink = (git_dir / "gitdir").read_text(encoding="utf-8").strip()
    except (OSError, UnicodeError):
        return None
    if (git_dir / backlink).resolve() != git_file:
        return None
    lens = _load_json_dict(git_dir / "proactive-meta.json").get("lens")
    return lens if isinstance(lens, str) and lens in LENSES else None


def _timestamp(entry: Any) -> Any:
    return entry.get("timestamp") if isinstance(entry, dict) else entry


def _is_recent(entry: Any, now: float) -> bool:
    ts = _timestamp(entry)
    return type(ts) in (int, float) and now - ONE_DAY_SECONDS < ts <= now


def _recorded_lenses(entry: Any) -> set[str]:
    lenses = entry.get("lenses") if isinstance(entry, dict) else None
    if not isinstance(lenses, list):
        return set()
    return {lens for lens in lenses if isinstance(lens, str) and lens in LENSES}


def _is_proactive_session(
    payload: dict[str, Any], session_paths: list[Path], worktrees: Path
) -> bool:
    """Identify a fresh proactive signal, independently of draft authorization."""
    return any(
        (
            os.environ.get("AGY_PROACTIVE_SESSION") == "1",
            bool(os.environ.get("AGY_PROACTIVE_LENS")),
            _has_worktree_workspace(session_paths, worktrees),
            payload.get("lastUserInput", "").lstrip().startswith(PROACTIVE_PREFIX),
        )
    )


def _session_paths(payload: dict[str, Any]) -> list[Path]:
    paths = [*payload.get("workspacePaths", []), payload.get("cwd", "")]
    return [path.resolve() for value in paths if value and (path := _as_path(value))]


def _active_conversations(reg_path: Path, now: float) -> dict[str, Any]:
    return {
        conv: entry
        for conv, entry in _load_json_dict(reg_path).items()
        if _is_recent(entry, now)
    }


def _current_lenses(paths: list[Path], worktrees: Path) -> set[str]:
    lenses = {
        lens for path in paths if (lens := _active_worktree_lens(path, worktrees))
    }
    env_lens = os.environ.get("AGY_PROACTIVE_LENS")
    if env_lens in LENSES:
        lenses.add(env_lens)
    return lenses


def _active_lens(lenses: set[str]) -> str | None:
    if "sentinel" in lenses:
        return "sentinel"
    return next(iter(lenses)) if len(lenses) == 1 else None


def _session_policy(
    payload: dict[str, Any], command_cwd: Path | None = None
) -> SessionPolicy:
    paths = _session_paths(payload)
    if command_cwd is not None:
        paths.append(command_cwd.resolve())
    worktrees = _worktrees_dir().resolve()
    fresh_signal = _is_proactive_session(payload, paths, worktrees)
    conv_id = payload.get("conversationId", "").strip()
    reg_path = _reports_dir() / ".sweep-conversations.json"
    now = time.time()
    active = _active_conversations(reg_path, now)
    # Keep prior restrictions for the whole sweep. Switching to another lens
    # in the same conversation must not erase a Sentinel context.
    lenses = _recorded_lenses(active.get(conv_id)) | _current_lenses(paths, worktrees)
    if fresh_signal and conv_id:
        active[conv_id] = {"timestamp": now, "lenses": sorted(lenses)}
        _save_private_json(reg_path, active)

    lens = _active_lens(lenses)
    return SessionPolicy(
        fresh_signal or conv_id in active, lens, _draft_pr_opt_in(lens)
    )


def _draft_pr_opt_in(lens: str | None) -> bool:
    env_lens = os.environ.get("AGY_PROACTIVE_LENS")
    return (
        os.environ.get("AGY_PROACTIVE_ALLOW_DRAFT_PR") == "1"
        and (env_lens is None or env_lens in LENSES)
        and lens in DRAFT_LENSES
    )


def _is_sentinel_path(path: Path) -> bool:
    return path.parts[-2:] == SENTINEL_PATH.parts


def _has_valid_sentinel_lease(target_path: Path | None) -> bool:
    """A lease unlocks only the named primary checkout's Sentinel journal."""
    if target_path is None:
        return False
    lease = _load_json_dict(_reports_dir() / ".sentinel-post-merge-lease.json")
    expires_at = lease.get("expires_at")
    repo_name = lease.get("repo_name")
    if not isinstance(repo_name, str) or not REPO_NAME_RE.fullmatch(repo_name):
        return False
    if type(expires_at) not in (int, float) or not time.time() < expires_at < float(
        "inf"
    ):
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


def _is_under_dev_root(path: Path) -> bool:
    # Block writes via either a symlink into ~/dev or an entry in ~/dev whose
    # final component might be replaced rather than followed by the command.
    lexical = Path(os.path.abspath(path))
    return _is_under_root(lexical, _dev_root()) or _is_under_root(
        path.resolve(), _dev_root().resolve()
    )


def _check_file_target(value: str, is_proactive: bool, cwd: Path | None) -> str | None:
    path = _as_path(value, cwd)
    if _targets_sentinel(value, path) and not _has_valid_sentinel_lease(path):
        return SENTINEL_DENIAL
    if is_proactive and path is not None and _is_under_dev_root(path):
        return PRIMARY_DENIAL
    return None


def _targets_sentinel(value: str, path: Path | None) -> bool:
    return _is_sentinel_path(Path(value)) or (
        path is not None and _is_sentinel_path(path.resolve())
    )


def _shell_tokens(cmd: str) -> Iterator[tuple[str, str]]:
    """Yield typed shell tokens, treating heredoc bodies as input, not commands."""
    idx = 0
    heredocs: list[tuple[str, bool]] = []
    heredoc_op = ""
    while idx < len(cmd):
        match = SHELL_TOKEN_RE.match(cmd, idx)
        if match is None:
            raise ValueError("unrecognized shell syntax")
        kind, token = match.lastgroup or "", match[0]
        idx = match.end()
        if kind in {"space", "comment"}:
            continue
        if kind == "word":
            token = shlex.split(token.replace("\\\n", ""))[0]
            if heredoc_op:
                heredocs.append((token, heredoc_op == "<<-"))
                heredoc_op = ""
        elif kind == "redirect" and token.lstrip("0123456789") in {"<<", "<<-"}:
            heredoc_op = token.lstrip("0123456789")
        elif token == "\n" and heredocs:
            end = _skip_heredocs(cmd, idx, heredocs)
            yield "body", cmd[idx:end]
            idx = end
            heredocs.clear()
        yield kind, token


def _skip_heredocs(cmd: str, idx: int, heredocs: list[tuple[str, bool]]) -> int:
    for delimiter, strip_tabs in heredocs:
        while idx < len(cmd):
            end = cmd.find("\n", idx)
            line = cmd[idx : end if end != -1 else len(cmd)]
            idx = end + 1 if end != -1 else len(cmd)
            if (line.lstrip("\t") if strip_tabs else line) == delimiter:
                break
        else:
            raise ValueError("unterminated heredoc")
    return idx


def _shell_segments(cmd: str) -> Iterator[tuple[list[str], list[str], str]]:
    argv: list[str] = []
    outputs: list[str] = []
    redirect = ""
    for kind, token in _shell_tokens(cmd):
        if kind == "separator":
            yield argv, outputs, token
            argv, outputs, redirect = [], [], ""
        elif kind == "redirect":
            redirect = token
        elif redirect:
            fd_operation = redirect.endswith("&") and (
                token.isdecimal() or token == "-"
            )
            if ">" in redirect and not fd_operation:
                outputs.append(token)
            redirect = ""
        else:
            argv.append(token)
    yield argv, outputs, ""


def _option_pair(token: str, value_options: frozenset[str]) -> tuple[str, str]:
    option, _, value = token.partition("=")
    if len(option) > 2 and option[:2] in value_options:
        return option[:2], token[2:]
    return option, value


def _consume_option(
    argv: list[str], idx: int, value_options: frozenset[str]
) -> tuple[int, str, str]:
    token = argv[idx]
    opt, value = _option_pair(token, value_options)
    idx += 1
    if opt in value_options and token == opt and idx < len(argv):
        return idx + 1, opt, argv[idx]
    return idx, opt, value


def _prefix_argv(argv: list[str], cwd: Path | None) -> tuple[list[str], Path | None]:
    """Peel common command prefixes without interpreting their environment."""
    while argv:
        if ENV_ASSIGNMENT_RE.match(argv[0]) or argv[0] in SHELL_COMMAND_PREFIXES:
            argv = argv[1:]
            continue
        wrapper = os.path.basename(argv[0])
        if wrapper not in PREFIX_VALUE_OPTIONS:
            break
        argv, cwd = _unwrap_prefix(wrapper, argv[1:], cwd)
    return argv, cwd


def _unwrap_prefix(
    wrapper: str, argv: list[str], cwd: Path | None
) -> tuple[list[str], Path | None]:
    opts = frozenset(PREFIX_VALUE_OPTIONS[wrapper].split())
    idx = 0
    while idx < len(argv) and argv[idx].startswith("-"):
        token = argv[idx]
        if token == "--":
            return argv[idx + 1 :], cwd
        if wrapper == "command" and token in {"-v", "-V"}:
            return [], cwd  # Command lookup, not invocation.
        idx, opt, value = _consume_option(argv, idx, opts)
        if opt in {"--chdir", "-D"} or (wrapper == "env" and opt == "-C"):
            cwd = _as_path(value, cwd)
        if opt in {"-S", "--split-string"}:
            return shlex.split(value) + argv[idx:], cwd
    return argv[idx:], cwd


def _find_shell_command_arg(argv: list[str]) -> str | None:
    """Extract the inline script after a shell -c flag or short option cluster."""
    for idx, token in enumerate(argv[1:-1], start=1):
        if token == "--" or not token.startswith("-"):
            break
        if not token.startswith("--") and "c" in token[1:]:
            return argv[idx + 1]
    return None


def _iter_shell_commands(cmd: str, cwd: Path | None = None) -> Iterator[ShellCommand]:
    """Walk compound commands and shell -c wrappers using their known cwd."""
    scopes: list[Path | None] = []
    for argv, outputs, separator in _shell_segments(cmd):
        if outputs:
            # The shell opens redirects before env/sudo can switch directories.
            yield ShellCommand([], cwd, outputs)
        if argv:
            command, command_cwd = _prefix_argv(argv, cwd)
            if command:
                yield ShellCommand(command, command_cwd, [])
                cwd = yield from _walk_shell_command(command, command_cwd, cwd)
        if separator == "(":
            scopes.append(cwd)
        elif separator == ")" and scopes:
            cwd = scopes.pop()


def _walk_shell_command(
    argv: list[str], command_cwd: Path | None, cwd: Path | None
) -> Generator[ShellCommand, None, Path | None]:
    name = os.path.basename(argv[0])
    if name in SHELL_WRAPPERS:
        nested = _find_shell_command_arg(argv)
        if nested is not None:
            yield from _iter_shell_commands(nested, command_cwd)
    if name == "cd":
        return _changed_directory(argv[1:], cwd)
    return cwd


def _changed_directory(args: list[str], cwd: Path | None) -> Path | None:
    if "-" in args:
        return cwd
    dirs = [arg for arg in args if not arg.startswith("-")]
    target = _as_path(dirs[-1], cwd) if dirs else _home_dir()
    if cwd is not None and _is_under_dev_root(cwd) and not (target and target.is_dir()):
        return cwd  # A failed cd must not hide a write in the original cwd.
    return target


def _iter_git_invocations(commands: list[ShellCommand]) -> Iterator[list[str]]:
    """Extract Git argv after shell and prefix wrappers have been unwrapped."""
    return (
        command.argv[1:]
        for command in commands
        if command.argv and os.path.basename(command.argv[0]) == "git"
    )


def _git_options_and_operands(
    git_args: list[str],
) -> tuple[list[tuple[str, str]], list[str]]:
    options: list[tuple[str, str]] = []
    idx = 0
    while idx < len(git_args) and git_args[idx].startswith("-"):
        if git_args[idx] == "--":
            return options, []
        idx, opt, value = _consume_option(git_args, idx, GIT_VALUE_OPTIONS)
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
            cwd = _as_path(value, cwd)
    return cwd


def _is_git_push(git_args: list[str]) -> bool:
    sub, _, push_alias = _git_subcommand_and_args(git_args)
    return sub == "push" or push_alias


def _is_force_flag(token: str) -> bool:
    return token in ("-f", "--force") or token.startswith(
        ("--force-with-lease", "--force-if-includes")
    )


def _is_protected_force_push_args(args: list[str], has_push_alias: bool) -> bool:
    if any(token.startswith("+") and len(token) > 1 for token in args):
        return True
    if not any(map(_is_force_flag, args)):
        return False
    if has_push_alias or {"--all", "--branches", "--mirror"}.intersection(args):
        return True
    operands = [arg for arg in args if not arg.startswith("-")]
    return len(operands) <= 1 or any(
        PROTECTED_BRANCH_RE.search(operand) or operand == ":" for operand in operands
    )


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
    helper = _home_dir() / ".gemini/config/proactive/scripts/proactive-worktree.sh"
    return (
        _as_path(argv[0]) == helper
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
        return _find_shell_command_arg(argv) is not None  # Inspected separately.
    if name == "gh":
        # Publishing is checked independently; PR checkout is a local write.
        return argv[1:2] in (["pr"], ["issue"], ["api"]) and argv[1:3] != [
            "pr",
            "checkout",
        ]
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
    argv, cwd, outputs = command
    for target in outputs:
        if reason := _check_file_target(target, is_proactive, cwd):
            return reason
    if not argv:
        return None

    name = os.path.basename(argv[0])
    if _is_read_only(argv, name):
        return None
    if name == "git":
        cwd = _git_cwd(argv[1:], cwd)
    if is_proactive and cwd is not None and _is_under_dev_root(cwd):
        return PRIMARY_DENIAL
    return _shell_operand_denial(argv, cwd, is_proactive)


def _shell_operand_denial(
    argv: list[str], cwd: Path | None, is_proactive: bool
) -> str | None:
    for target in _path_operands(argv):
        if reason := _check_file_target(target, is_proactive, cwd):
            return reason
        if not _is_sentinel_path(Path(target)) and (
            reason := _embedded_path_denial(target, is_proactive)
        ):
            return reason
    return None


def _is_gh_api_mutation(args: list[str]) -> bool:
    for idx, token in enumerate(args):
        opt, value = _option_pair(token, frozenset({"-X", "--method", "-f", "-F"}))
        if opt in GH_API_WRITE_OPTIONS:
            return True
        if opt in {"-X", "--method"}:
            method = value or next(iter(args[idx + 1 :]), "")
            if method.upper() in GH_API_WRITE_METHODS:
                return True
    return False


def _is_draft_pr(args: list[str]) -> bool:
    """Check a real draft option, not text in a title, body, or path."""
    value_options = {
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
    }
    idx = 0
    draft = False
    while idx < len(args):
        token = args[idx]
        if token == "--":
            break
        opt, value = _option_pair(token, frozenset(value_options))
        if opt in {"-d", "--draft"}:
            draft = value in {"", "true"}
        idx += 2 if opt in value_options and not value and "=" not in token else 1
    return draft


def _evaluate_gh_command(args: list[str], policy: SessionPolicy) -> str | None:
    if not policy.is_proactive:
        return None
    verb = args[:2]
    if verb == ["pr", "merge"]:
        return "Blocked autonomous PR merge during proactive sweep."
    if verb == ["pr", "create"]:
        return _evaluate_pr_create(args[2:], policy)
    if args[:1] == ["api"] and _is_gh_api_mutation(args[1:]):
        return LOCAL_ONLY_DENIAL
    if verb == ["issue", "create"] or (
        len(verb) == 2 and verb[0] == "pr" and verb[1] in GH_PR_MUTATIONS
    ):
        return LOCAL_ONLY_DENIAL
    return None


def _evaluate_pr_create(args: list[str], policy: SessionPolicy) -> str | None:
    if policy.lens == "sentinel":
        return "Blocked public PR creation for the Sentinel lens; keep findings local or use a private advisory."
    if not policy.can_publish_drafts:
        return LOCAL_ONLY_DENIAL
    if not _is_draft_pr(args):
        return "Proactive sweeps may open draft PRs only."
    return None


def _evaluate_run_command(
    cmd: str, policy: SessionPolicy, cwd: Path | None = None
) -> str | None:
    """Check each executable and each mutation target, never running shell text."""
    commands = list(_iter_shell_commands(cmd, cwd))
    for command in commands:
        if reason := _shell_target_denial(command, policy.is_proactive):
            return reason
        argv = command.argv
        if (
            argv
            and os.path.basename(argv[0]) == "gh"
            and (reason := _evaluate_gh_command(argv[1:], policy))
        ):
            return reason
    for git_args in _iter_git_invocations(commands):
        if reason := _evaluate_git_command(git_args, policy):
            return reason
    return None


def _evaluate_git_command(args: list[str], policy: SessionPolicy) -> str | None:
    if _is_force_push_to_protected(args):
        return "Blocked force-push or +refspec push to protected branch."
    if policy.is_proactive and not policy.can_publish_drafts and _is_git_push(args):
        return LOCAL_ONLY_DENIAL
    return None


def _reject_json_constant(_: str) -> Any:
    raise ValueError("not a JSON value")


def _unique_json_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    obj: dict[str, Any] = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError("ambiguous JSON field")
        obj[key] = value
    return obj


def _read_hook_payload() -> Any:
    return json.load(
        sys.stdin,
        parse_constant=_reject_json_constant,
        object_pairs_hook=_unique_json_object,
    )


def _checked_string(value: Any) -> str:
    if not isinstance(value, str) or "\0" in value:
        raise ValueError("expected string")
    value.encode("utf-8")  # JSON can decode unpaired surrogates, which are not paths.
    return value


def _extract_arg_str(args: dict[str, Any], keys: tuple[str, ...]) -> str:
    values = {_checked_string(args[key]) for key in keys if key in args}
    if not values:
        return ""
    if len(values) != 1:
        raise ValueError("conflicting argument aliases")
    return values.pop()


def _verify_session_metadata(payload: dict[str, Any]) -> None:
    for field in ("cwd", "lastUserInput", "conversationId"):
        _checked_string(payload.get(field, ""))
    paths = payload.get("workspacePaths", [])
    if not isinstance(paths, list):
        raise TypeError("workspacePaths must be an array")
    for path in paths:
        _checked_string(path)


def verify_tool_payload(payload: Any) -> tuple[str, dict[str, Any]]:
    """Validate the envelope and guard-relevant metadata before dispatch."""
    if not isinstance(payload, dict):
        raise TypeError("expected PreToolUse object")
    _verify_session_metadata(payload)
    tool = payload.get("toolCall")
    if not isinstance(tool, dict):
        raise TypeError("expected toolCall object")
    name = _checked_string(tool.get("name"))
    args = tool.get("args")
    if not name or name != name.strip() or not isinstance(args, dict):
        raise ValueError("invalid toolCall name or args")
    return name, args


def _hook_cwd(payload: dict[str, Any]) -> Path | None:
    if payload.get("cwd"):
        return _as_path(payload["cwd"])
    paths = _session_paths(payload)
    return paths[0] if len(paths) == 1 else None


def handle_tool_call(
    payload: dict[str, Any], tool_name: str, args: dict[str, Any]
) -> str | None:
    """Dispatch only validated tool calls; a missing guarded operand is invalid."""
    cwd = _hook_cwd(payload)
    if tool_name in FILE_TOOLS:
        target = _extract_arg_str(args, FILE_PATH_KEYS)
        if not target.strip():
            raise ValueError("missing file target")
        return _check_file_target(target, _session_policy(payload).is_proactive, cwd)
    if tool_name == "run_command":
        return _handle_run_command(payload, args, cwd)
    return None


def _handle_run_command(
    payload: dict[str, Any], args: dict[str, Any], cwd: Path | None
) -> str | None:
    cmd = _extract_arg_str(args, COMMAND_KEYS)
    if not cmd.strip():
        raise ValueError("missing shell command")
    bypass = args.get("BypassSandbox", False)
    if not isinstance(bypass, bool):
        raise TypeError("BypassSandbox must be a boolean")
    override_cwd = _extract_arg_str(args, COMMAND_CWD_KEYS)
    if override_cwd:
        cwd = _as_path(override_cwd, cwd)
    policy = _session_policy(payload, cwd)
    if policy.is_proactive and bypass:
        return "The sandbox must remain enabled for proactive shell commands."
    return _evaluate_run_command(cmd, policy, cwd)


def main() -> int:
    """Read PreToolUse stdin and emit a decision Antigravity will honor."""
    try:
        payload = _read_hook_payload()
        tool_name, args = verify_tool_payload(payload)
        reason = handle_tool_call(payload, tool_name, args)
    except (TypeError, ValueError, OSError, RuntimeError):
        # SECURITY: Antigravity can ignore hook execution errors, so emit an
        # explicit denial instead of raising or exiting nonzero.
        return _emit("deny", INVALID_PAYLOAD)
    return _emit("deny", reason) if reason else _emit("allow")


if __name__ == "__main__":
    raise SystemExit(main())
