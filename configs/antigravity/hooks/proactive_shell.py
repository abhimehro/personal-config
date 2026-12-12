"""Static shell inspection for Antigravity; this module never executes shell text."""

from __future__ import annotations

import os
import re
import shlex
from collections import deque
from collections.abc import Iterator
from itertools import dropwhile
from pathlib import Path
from typing import NamedTuple

ENV_ASSIGNMENT_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")
SHELL_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
SHELL_WRAPPERS = frozenset({"agent-zsh", "agent-bash", "bash", "zsh", "sh"})
PREFIX_VALUE_OPTIONS = {
    "command": "",
    "env": "-C --chdir -u --unset -S --split-string -a --argv0",
    "sudo": "-u --user -g --group -h --host -p --prompt -C --close-from "
    "-D --chdir -R --chroot -r --role -t --type -T --command-timeout",
    "exec": "-a",
    "builtin": "",
}
PREFIX_DIRECTORY_OPTIONS = {"env": {"--chdir", "-C"}, "sudo": {"--chdir", "-D"}}
MAX_CWD_STATES = 16
HOME_PREFIX = re.compile(r"(?:~|\$HOME|\$\{HOME\})(?=/|$)")
SHELL_C_OPTION = re.compile(r"-[^-oO]*c[^-]*")
SHELL_VALUE_CLUSTER = re.compile(r"[-+][^-oO]+[oO]")
SHELL_VALUE_OPTIONS = frozenset({"-o", "+o", "-O", "+O", "--init-file", "--rcfile"})
SHELL_COMMAND_PREFIXES = frozenset(
    {"if", "elif", "then", "while", "until", "do", "else", "{", "!"}
)
SHELL_CLOSERS = frozenset({"fi", "done", "esac", "}"})


class ShellCommand(NamedTuple):
    """A command or its redirects, evaluated from a possible cwd."""

    argv: list[str]
    cwd: Path | None
    outputs: list[str]
    inputs: tuple[str, ...] = ()


def home_dir() -> Path:
    """Return the host's configured home path."""
    return Path(os.environ.get("HOME") or str(Path.home()))


def as_path(value: str, cwd: Path | None = None) -> Path | None:
    """Resolve literal shell home prefixes and anchor known relative paths."""
    value = value.removeprefix("file://")
    if prefix := HOME_PREFIX.match(value):
        value = str(home_dir()) + value[prefix.end() :]
    path = Path(value)
    if path.is_absolute():
        return path
    return cwd / path if cwd is not None else None


def option_pair(token: str, value_options: frozenset[str]) -> tuple[str, str]:
    """Split an option from an attached short or equals-delimited value."""
    option, _, value = token.partition("=")
    if len(option) > 2 and option[:2] in value_options:
        return option[:2], token[2:]
    return option, value


def consume_option(
    argv: list[str], idx: int, value_options: frozenset[str]
) -> tuple[int, str, str]:
    """Read an option and its value, advancing past any separate operand."""
    token = argv[idx]
    if token in value_options and idx + 1 < len(argv):
        return idx + 2, token, argv[idx + 1]
    opt, value = option_pair(token, value_options)
    return idx + 1, opt, value


def _prefix_argv(argv: list[str], cwd: Path | None) -> tuple[list[str], Path | None]:
    """Peel common command prefixes without interpreting their environment."""
    while argv and (unwrapped := _unwrap_command_prefix(argv, cwd)) is not None:
        argv, cwd = unwrapped
    return argv, cwd


def _unwrap_command_prefix(
    argv: list[str], cwd: Path | None
) -> tuple[list[str], Path | None] | None:
    if ENV_ASSIGNMENT_RE.match(argv[0]) or argv[0] in SHELL_COMMAND_PREFIXES:
        return argv[1:], cwd
    wrapper = os.path.basename(argv[0])
    if wrapper == "time":
        args = _timed_pipeline(argv[1:])
        return (args, cwd) if args is not None else None
    if wrapper in PREFIX_VALUE_OPTIONS:
        return _unwrap_prefix(wrapper, argv[1:], cwd)
    return None


def _timed_pipeline(args: list[str]) -> list[str] | None:
    args = args[1:] if args[:1] == ["-p"] else args
    if args[:1] == ["--"]:
        return args[1:]
    # External time supports output-file options. Leave such invocations
    # visible to checkout checks instead of silently consuming their options.
    return None if args and args[0].startswith("-") else args


def _unwrap_prefix(
    wrapper: str, argv: list[str], cwd: Path | None
) -> tuple[list[str], Path | None]:
    opts = frozenset(PREFIX_VALUE_OPTIONS[wrapper].split())
    idx = 0
    while idx < len(argv) and argv[idx].startswith("-"):
        arg = argv[idx]
        if arg == "--":
            return argv[idx + 1 :], cwd
        if wrapper == "command" and arg in {"-v", "-V"}:
            return [], cwd  # Command lookup, not invocation.
        idx, opt, value = consume_option(argv, idx, opts)
        if opt in PREFIX_DIRECTORY_OPTIONS.get(wrapper, ()):
            cwd = as_path(value, cwd)
        if opt in {"-S", "--split-string"}:
            return shlex.split(value) + argv[idx:], cwd
    return argv[idx:], cwd


def find_shell_command_arg(argv: list[str]) -> str | None:
    """Extract the inline script after a shell -c flag or short option cluster."""
    idx = 1
    while idx < len(argv) - 1 and _is_shell_flag(argv[idx]):
        if SHELL_C_OPTION.fullmatch(argv[idx]):
            return argv[idx + 1]
        idx = _next_shell_option(argv, idx)
    return None


def _next_shell_option(argv: list[str], idx: int) -> int:
    if SHELL_VALUE_CLUSTER.fullmatch(argv[idx]):
        return idx + 2
    next_idx, _, _ = consume_option(argv, idx, SHELL_VALUE_OPTIONS)
    return next_idx


def _is_shell_flag(flag: str) -> bool:
    return flag.startswith(("-", "+")) and flag != "--"


# Keep shell operators distinct from their quoted equivalents. Word scanning
# has separate expansion rules for unquoted and double-quoted text.
OPERATORS = re.compile(
    r"(?P<space>[ \t\r]+|\\\n)|(?P<comment>\#[^\n]*)"
    r"|(?P<redirect>(?:[0-9]+)?(?:<<<|<<-|<<|<>|>>|>\||>&|<&|[<>])|&>>?)"
    r"|(?P<separator>&&|\|\||\|&|[;&|()\n])"
)
DOLLAR_PARENS = re.compile(r"\$(?:\\\n)*\(")
ARITHMETIC_OPEN = re.compile(r"(?:\\\n)*\(")
ARITHMETIC_CLOSE = re.compile(r"(?:\\\n)*\)")
UNQUOTED = re.compile(
    r"""(?:'[^']*'|\\.|\$(?!(?:\\\n)*\()|[^\s'";&|()<>\\`$]+)+""", re.DOTALL
)
DOUBLE_QUOTED = re.compile(r"""(?:\\.|\$(?!(?:\\\n)*\()|[^"\\`$]+)+""", re.DOTALL)
BACKTICKS = re.compile(r"`((?:\\.|[^`\\])*)`", re.DOTALL)
HEREDOCS = frozenset({"<<", "<<-"})
HEREDOC_EXPANSION = re.compile(r"\\.|" + DOLLAR_PARENS.pattern + r"|`", re.DOTALL)


class Token(NamedTuple):
    """A lexical item with its expansions and quoting information."""

    kind: str
    text: str
    scripts: list[str]
    quoted: bool = False


class Segment(NamedTuple):
    """A command's words, redirects, expansions, and trailing delimiter."""

    argv: list[str]
    outputs: list[str]
    scripts: list[str]
    inputs: list[str]
    separator: str


class SegmentDraft(NamedTuple):
    """Keep lexical token types until a command segment is complete."""

    words: list[Token]
    outputs: list[str]
    scripts: list[str]
    inputs: list[str]


class ShellLexer:
    """Scan supported shell words and capture their executable substitutions."""

    def __init__(self, source: str) -> None:
        """Start the scanner at the beginning of a shell fragment."""
        self.source = source
        self.pos = 0

    def _take_token(self) -> Token:
        match = OPERATORS.match(self.source, self.pos)
        if match:
            self.pos = match.end()
            return Token(match.lastgroup or "", match[0], [])
        start = self.pos
        word, scripts = self._word()
        if self.pos == start:
            raise ValueError("unrecognized shell syntax")
        # A removed continuation is not quote protection on a heredoc delimiter.
        raw = self.source[start : self.pos].replace("\\\n", "")
        value = shlex.split(word.replace("\\\n", ""))[0]
        return Token("word", value, scripts, raw != value)

    def _word(self, *, quoted: bool = False) -> tuple[str, list[str]]:
        parts: list[str] = []
        scripts: list[str] = []
        while part := self._word_part(quoted):
            raw, nested = part
            parts.append(raw)
            scripts.extend(nested)
        return "".join(parts), scripts

    def _word_part(self, quoted: bool) -> tuple[str, list[str]] | None:
        pattern = DOUBLE_QUOTED if quoted else UNQUOTED
        if chunk := pattern.match(self.source, self.pos):
            self.pos = chunk.end()
            return chunk[0], []
        if (scripts := self.take_substitution()) is not None:
            return "$SUBSTITUTION", scripts
        if not quoted and self.source.startswith('"', self.pos):
            return self._double_quote()
        return None

    def _double_quote(self) -> tuple[str, list[str]]:
        self.pos += 1
        word, scripts = self._word(quoted=True)
        if not self.source.startswith('"', self.pos):
            raise ValueError("unterminated double quote")
        self.pos += 1
        return f'"{word}"', scripts

    def take_substitution(self) -> list[str] | None:
        """Consume an expansion and return the scripts it executes, if any."""
        if opener := DOLLAR_PARENS.match(self.source, self.pos):
            self.pos = opener.end()
            return self._parenthesis_expansion()
        if self.source.startswith("`", self.pos):
            match = BACKTICKS.match(self.source, self.pos)
            if not match:
                raise ValueError("unterminated backtick substitution")
            self.pos = match.end()
            return [re.sub(r"\\([`$\\])", r"\1", match[1]) or " "]
        return None

    def _parenthesis_expansion(self) -> list[str]:
        if opener := ARITHMETIC_OPEN.match(self.source, self.pos):
            self.pos = opener.end()
            return self._arithmetic_scripts()
        return [self._command_substitution()]

    def _command_substitution(self) -> str:
        start = self.pos
        depth = 1
        for token in self.tokens():
            if token.kind != "separator":
                continue
            depth += int(token.text == "(") - int(token.text == ")")
            if not depth:
                return self.source[start : self.pos - 1] or " "
        raise ValueError("unterminated command substitution")

    def _arithmetic_scripts(self) -> list[str]:
        """Treat arithmetic operators as data, not shell command boundaries."""
        depth = 1
        scripts: list[str] = []
        for mark, nested in self._arithmetic_parts():
            scripts.extend(nested)
            depth += int(mark == "(") - int(mark == ")")
            if not depth:
                self._close_arithmetic()
                return scripts
        raise ValueError("unterminated arithmetic expansion")

    def _arithmetic_parts(self) -> Iterator[tuple[str, list[str]]]:
        while self.pos < len(self.source):
            if part := self._word_part(quoted=False):
                yield "", part[1]
                continue
            mark = self.source[self.pos]
            self.pos += 1
            yield mark, []

    def _close_arithmetic(self) -> None:
        if not (closer := ARITHMETIC_CLOSE.match(self.source, self.pos)):
            raise ValueError("unterminated arithmetic expansion")
        self.pos = closer.end()

    def tokens(self) -> Iterator[Token]:
        """Yield tokens, attaching scripts from expanding heredoc bodies."""
        pending: list[tuple[str, bool, bool]] = []
        redirect = ""
        while self.pos < len(self.source):
            token = self._take_token()
            if token.kind in {"space", "comment"}:
                continue
            if redirect in HEREDOCS:
                pending.append(_heredoc_delimiter(token, redirect))
            redirect = (
                token.text.lstrip("0123456789") if token.kind == "redirect" else ""
            )
            if token.kind == "separator" and token.text == "\n":
                yield from self._heredoc_bodies(pending)
                pending = []
            yield token

    def _heredoc_bodies(self, pending: list[tuple[str, bool, bool]]) -> Iterator[Token]:
        for delimiter, strip_tabs, literal in pending:
            body = self._heredoc_body(delimiter, strip_tabs)
            scripts = [] if literal else _heredoc_substitutions(body)
            yield Token("body", body, scripts)

    def _heredoc_body(self, delimiter: str, strip_tabs: bool) -> str:
        start = self.pos
        while self.pos < len(self.source):
            line_start = self.pos
            end = self.source.find("\n", line_start)
            self.pos = end + 1 if end != -1 else len(self.source)
            line = self.source[line_start : self.pos].removesuffix("\n")
            if (line.lstrip("\t") if strip_tabs else line) == delimiter:
                return self.source[start:line_start]
        raise ValueError("unterminated heredoc")


def _heredoc_delimiter(token: Token, redirect: str) -> tuple[str, bool, bool]:
    if token.kind != "word":
        raise ValueError("missing heredoc delimiter")
    return token.text, redirect == "<<-", token.quoted


def _heredoc_substitutions(body: str) -> list[str]:
    lexer = ShellLexer(body)
    scripts: list[str] = []
    while match := HEREDOC_EXPANSION.search(body, lexer.pos):
        lexer.pos = match.start()
        if (nested := lexer.take_substitution()) is not None:
            scripts.extend(nested)
        else:
            lexer.pos = match.end()  # Escaped syntax: not a substitution.
    return scripts


def _writes_redirect(redirect: str, value: str) -> bool:
    if ">" not in redirect:
        return False
    return not (redirect.endswith("&") and (value.isdecimal() or value == "-"))


def _shell_segments(cmd: str) -> Iterator[Segment]:
    line = ShellLine()
    for token in ShellLexer(cmd).tokens():
        if token.kind == "separator" and token.text == "\n":
            yield from line.finish("\n")
            line = ShellLine()
        else:
            line.add(token)
    yield from line.finish("")


class ShellLine:
    """Keep redirects attached to their own command until heredocs arrive."""

    def __init__(self) -> None:
        """Create a buffer for one shell command line."""
        self.draft = SegmentDraft([], [], [], [])
        self.heredocs: deque[SegmentDraft] = deque()
        self.segments: list[tuple[SegmentDraft, str]] = []
        self.redirect = ""

    def add(self, item: Token) -> None:
        """Record one token or attach a heredoc to its earlier redirect."""
        if item.kind == "separator":
            self.segments.append((self.draft, item.text))
            self.draft = SegmentDraft([], [], [], [])
            self.redirect = ""
            return
        if item.kind == "body":
            owner = self.heredocs.popleft()
            owner.inputs.append(item.text)
            owner.scripts.extend(item.scripts)
            return
        if _is_heredoc_redirect(item):
            self.heredocs.append(self.draft)
        self.redirect = _add_segment_token(self.draft, item, self.redirect)

    def finish(self, delimiter: str) -> Iterator[Segment]:
        """Emit buffered commands in order after the last heredoc body."""
        self.segments.append((self.draft, delimiter))
        return (_finish_segment(draft, sep) for draft, sep in self.segments)


def _is_heredoc_redirect(item: Token) -> bool:
    return item.kind == "redirect" and item.text.lstrip("0123456789") in HEREDOCS


def _finish_segment(draft: SegmentDraft, delimiter: str) -> Segment:
    if _is_structural_segment(draft.words):
        words: list[str] = []
    else:
        words = [word.text for word in draft.words]
    return Segment(words, draft.outputs, draft.scripts, draft.inputs, delimiter)


def _is_structural_segment(words: list[Token]) -> bool:
    if len(words) == 1:
        return _is_shell_closer(words[0])
    return _is_for_header(words)


def _is_shell_closer(word: Token) -> bool:
    return word.kind == "word" and not word.quoted and word.text in SHELL_CLOSERS


def _is_for_header(words: list[Token]) -> bool:
    header = list(dropwhile(_is_syntax_prefix, words))
    if len(header) < 2:
        return False
    keyword, variable, *tail = header
    if not _is_keyword(keyword, "for"):
        return False
    if variable.quoted or not SHELL_IDENTIFIER.fullmatch(variable.text):
        return False
    # Header expansions are already in draft.scripts; only the header's
    # literal words are omitted from executable argv.
    return not tail or _is_keyword(tail[0], "in")


def _is_syntax_prefix(word: Token) -> bool:
    return not word.quoted and word.text in SHELL_COMMAND_PREFIXES


def _is_keyword(word: Token, keyword: str) -> bool:
    return not word.quoted and word.text == keyword


def _add_segment_token(draft: SegmentDraft, token: Token, redirect: str) -> str:
    draft.scripts.extend(token.scripts)
    if token.kind == "redirect":
        return token.text
    if redirect and token.kind == "word":
        return _record_redirect(draft, redirect, token.text)
    draft.words.append(token)
    return redirect


def _record_redirect(draft: SegmentDraft, redirect: str, target: str) -> str:
    if _writes_redirect(redirect, target):
        draft.outputs.append(target)
    if redirect.lstrip("0123456789") == "<<<":
        draft.inputs.append(target)
    return ""


def _commands_at_cwd(segment: Segment, cwd: Path | None) -> Iterator[ShellCommand]:
    # Expansions and redirects run before wrappers can switch directories.
    for script in segment.scripts:
        yield from iter_shell_commands(script, cwd)
    if segment.outputs:
        yield ShellCommand([], cwd, segment.outputs)
    argv, command_cwd = _prefix_argv(segment.argv, cwd)
    if not argv:
        return
    command = ShellCommand(argv, command_cwd, [], tuple(segment.inputs))
    yield command
    for nested in shell_scripts(argv, command.inputs):
        yield from iter_shell_commands(nested, command_cwd)


def shell_scripts(argv: list[str], stdin: tuple[str, ...]) -> tuple[str, ...]:
    """Return scripts passed inline or fed to a known interpreter as input."""
    if os.path.basename(argv[0]) not in SHELL_WRAPPERS:
        return ()
    if (inline := find_shell_command_arg(argv)) is not None:
        return (inline,)
    return stdin


def _cd_target(argv: list[str], cwd: Path | None) -> Path | None:
    if "-" in argv[1:]:
        return None  # The possible previous directories are already retained.
    dirs = [arg for arg in argv[1:] if not arg.startswith("-")]
    return as_path(dirs[-1], cwd) if dirs else home_dir()


def _possible_cd_targets(segment: Segment, cwds: set[Path | None]) -> set[Path | None]:
    argv, _ = _prefix_argv(segment.argv, None)
    if not argv or argv[0] != "cd":
        return set()
    return {path for cwd in cwds if (path := _cd_target(argv, cwd)) is not None}


def _update_possible_cwds(
    possible: set[Path | None], changed: set[Path | None]
) -> None:
    possible.update(changed)
    if len(possible) > MAX_CWD_STATES:
        raise ValueError("too many possible shell working directories")


def _and_chain_after(
    index: int, segment: Segment, chain: set[Path | None], changed: set[Path | None]
) -> set[Path | None]:
    if segment.separator != "&&":
        return set()
    if chain or _starts_with_cd(index, segment):
        return chain | changed
    return set()


def _starts_with_cd(index: int, segment: Segment) -> bool:
    return not index and segment.argv[:1] == ["cd"]


def iter_shell_commands(cmd: str, cwd: Path | None = None) -> Iterator[ShellCommand]:
    """Inspect possible cwd values instead of assuming every parsed cd ran."""
    possible = {cwd}
    and_chain: set[Path | None] = set()
    for idx, segment in enumerate(_shell_segments(cmd)):
        candidates = and_chain or possible
        for current in candidates:
            yield from _commands_at_cwd(segment, current)
        changed = _possible_cd_targets(segment, candidates)
        _update_possible_cwds(possible, changed)
        # A leading literal cd must succeed for its && chain to run. After an
        # OR, pipeline, branch or other boundary, keep both original and
        # changed directories: the shell may not have executed that cd.
        and_chain = _and_chain_after(idx, segment, and_chain, changed)
