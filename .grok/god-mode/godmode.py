#!/usr/bin/env python3
"""Vendored subset of grok-god-mode: guard hooks and shared repo memory.

Upstream: https://github.com/chuplung/grok-god-mode @ a95b18a027b7fabaebd90b09d442a15eb1b380a0
Stdlib only, Python 3.9+. No network I/O.

    python3 godmode.py doctor
    python3 godmode.py hook guard          # stdin: hook JSON
    python3 godmode.py memory recall "…"
    python3 godmode.py learn add "…"
"""

from __future__ import annotations

import argparse
import datetime as dt
import errno
import json
import math
import os
import re
import shlex
import shutil
import sys
from collections import Counter, defaultdict
from collections.abc import Iterator
from pathlib import Path

VERSION = "1.0.0-personal-config-vendored"

KINDS = ("decision", "gotcha", "fix", "check", "lesson")
PLURAL = {"decision": "decisions", "gotcha": "gotchas", "fix": "fixes", "check": "checks", "lesson": "lessons"}
PROMOTE_AT = 2
MAX_LEARNED_RULES = 25
INDEX_LINES = 60
SIMILAR = 0.6

STOP = set(
    "a an and are as at be but by can do does for from has have how i if in into is it its "
    "not of on or so that the then this to was we what when where which while with you your "
    "should must will would after before again".split()
)


def _find_root_upward(here: Path, *rel_parts: str) -> Path | None:
    marker = Path(*rel_parts)
    for candidate in (here, *here.parents):
        path = candidate / marker
        if path.is_dir() if len(rel_parts) > 1 else path.exists():
            return candidate
    return None


def find_root(start: Path | None = None) -> Path:
    env = os.environ.get("GOD_MODE_ROOT") or os.environ.get("GROK_WORKSPACE_ROOT")
    if env:
        return Path(env).resolve()
    here = (start or Path.cwd()).resolve()
    grok = _find_root_upward(here, ".grok", "god-mode")
    if grok is not None:
        return grok
    git_root = _find_root_upward(here, ".git")
    if git_root is not None:
        return git_root
    return here


class Paths:
    def __init__(self, root: Path):
        self.root = root
        self.grok = root / ".grok"
        self.gm = self.grok / "god-mode"
        self.mem = self.grok / "memory"
        self.rules = self.grok / "rules"
        self.ledger = self.gm / "ledger.jsonl"
        self.handoff = self.mem / "handoff.md"
        self.archive = self.mem / "archive"

    def kind_dir(self, kind: str) -> Path:
        return self.mem / PLURAL[kind]


def P() -> Paths:
    return Paths(find_root())


def today() -> str:
    return dt.date.today().isoformat()


def now() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()


def _stem_token(w: str) -> str:
    for suf in ("ing", "ed", "es", "s"):
        if len(w) > 4 and w.endswith(suf):
            return w[: -len(suf)]
    return w


def words(text: str) -> list[str]:
    out = []
    for w in re.findall(r"[a-z0-9_]+", text.lower()):
        if w in STOP or len(w) < 2:
            continue
        out.append(_stem_token(w))
    return out


def similarity(a: str, b: str) -> float:
    sa, sb = set(words(a)), set(words(b))
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / len(sa | sb)


def slugify(text: str, limit: int = 60) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return (s[:limit].rstrip("-")) or "note"


class Note:
    def __init__(self, path: Path, meta: dict, body: str):
        self.path, self.meta, self.body = path, meta, body

    @property
    def title(self) -> str:
        return self.meta.get("title", self.path.stem)

    @property
    def kind(self) -> str:
        return self.meta.get("kind", "")

    def num(self, key: str) -> int:
        try:
            return int(self.meta.get(key, 0))
        except (TypeError, ValueError):
            return 0

    def save(self) -> None:
        lines = ["---"]
        for k in ("title", "kind", "tags", "paths", "created", "last_used", "hits", "count", "source"):
            v = self.meta.get(k)
            if v in (None, "", []):
                continue
            if isinstance(v, list):
                v = "[" + ", ".join(v) + "]"
            lines.append(f"{k}: {v}")
        lines += ["---", "", self.body.strip(), ""]
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text("\n".join(lines))

    @classmethod
    def load(cls, path: Path) -> "Note":
        text = path.read_text()
        meta: dict = {}
        body = text
        m = re.match(r"^---\n(.*?)\n---\n?(.*)$", text, re.S)
        if m:
            body = m.group(2)
            for line in m.group(1).splitlines():
                if ":" not in line:
                    continue
                k, v = line.split(":", 1)
                k, v = k.strip(), v.strip()
                if k in ("tags", "paths") and v.startswith("[") and v.endswith("]"):
                    v = [x.strip() for x in v[1:-1].split(",") if x.strip()]
                meta[k] = v
        return cls(path, meta, body.strip())


def all_notes(p: Paths, kinds=KINDS) -> list[Note]:
    notes = []
    for kind in kinds:
        d = p.kind_dir(kind)
        if d.is_dir():
            notes += [Note.load(f) for f in sorted(d.glob("*.md"))]
    return notes


def _find_similar_note(p: Paths, kind: str, title: str) -> Note | None:
    for note in all_notes(p, (kind,)):
        if similarity(note.title, title) >= SIMILAR:
            return note
    return None


def _bump_similar_note(note: Note, body: str, tags, paths) -> Note:
    note.meta["count"] = str(max(note.num("count"), 1) + 1)
    note.meta["last_used"] = today()
    if body and body.strip() not in note.body:
        note.body = (note.body + f"\n\nAlso seen ({today()}): " + body.strip()).strip()
    if tags:
        note.meta["tags"] = sorted(set(note.meta.get("tags") or []) | set(tags))
    if paths:
        note.meta["paths"] = sorted(set(note.meta.get("paths") or []) | set(paths))
    note.save()
    return note


def _new_note_path(p: Paths, kind: str, title: str) -> Path:
    d = p.kind_dir(kind)
    path = d / f"{slugify(title)}.md"
    i = 2
    while path.exists():
        path = d / f"{slugify(title)}-{i}.md"
        i += 1
    return path


def add_note(
    p: Paths, kind: str, title: str, body: str = "", tags=None, paths=None, source: str = ""
) -> tuple[Note, bool]:
    if kind not in KINDS:
        raise SystemExit(f"kind must be one of: {', '.join(KINDS)}")
    title = " ".join(title.split())
    existing = _find_similar_note(p, kind, title)
    if existing is not None:
        return _bump_similar_note(existing, body, tags, paths), True
    path = _new_note_path(p, kind, title)
    note = Note(
        path,
        {
            "title": title,
            "kind": kind,
            "tags": sorted(set(tags or [])),
            "paths": sorted(set(paths or [])),
            "created": today(),
            "last_used": today(),
            "hits": "0",
            "count": "1",
            "source": source,
        },
        body or title,
    )
    note.save()
    return note, False


def glob_match(pattern: str, path: str) -> bool:
    rx = re.escape(pattern).replace(r"\*\*", ".*").replace(r"\*", "[^/]*").replace(r"\?", ".")
    return re.fullmatch(rx, path) is not None or path.startswith(pattern.rstrip("*/") + "/")


def _note_term_counts(note: Note) -> Counter:
    tags = " ".join(note.meta.get("tags") or [])
    return Counter(words(note.title) * 3 + words(tags) * 2 + words(note.body))


def _recall_score_note(note: Note, q: list[str], doc_freq: Counter, n_docs: int, counts: Counter, files) -> float:
    s = 0.0
    for w in q:
        if not counts[w]:
            continue
        idf = math.log(1 + (n_docs - doc_freq[w] + 0.5) / (doc_freq[w] + 0.5))
        s += idf * counts[w] / (counts[w] + 1.2)
    for f in files or []:
        if any(glob_match(g, f) for g in note.meta.get("paths") or []):
            s += 2.0
    if s <= 0:
        return 0.0
    return s + 0.15 * math.log1p(note.num("count")) + 0.1 * math.log1p(note.num("hits"))


def recall(p: Paths, query: str, kinds=KINDS, n: int = 5, files=None, touch: bool = True) -> list[tuple[float, Note]]:
    notes = all_notes(p, kinds)
    if not notes:
        return []
    q = words(query)
    counts_by_id = {id(x): _note_term_counts(x) for x in notes}
    doc_freq = Counter()
    for c in counts_by_id.values():
        doc_freq.update(set(c))
    n_docs = len(notes)
    scored: list[tuple[float, Note]] = []
    for x in notes:
        s = _recall_score_note(x, q, doc_freq, n_docs, counts_by_id[id(x)], files)
        if s > 0:
            scored.append((s, x))
    scored.sort(key=lambda t: -t[0])
    top = scored[:n]
    if touch:
        for _, x in top:
            x.meta["hits"] = str(x.num("hits") + 1)
            x.meta["last_used"] = today()
            x.save()
    return top


def rank(n: Note) -> tuple:
    return (n.num("count"), n.num("hits"), n.meta.get("last_used", ""))


def handoffs(p: Paths) -> list[str]:
    if not p.handoff.exists():
        return []
    parts = re.split(r"(?m)^## ", p.handoff.read_text())
    return ["## " + x.strip() for x in parts if x.strip()]


def save_handoff(p: Paths, text: str, keep: int = 3) -> None:
    entry = f"## {now()[:16].replace('T', ' ')} UTC\n{text}"
    p.handoff.parent.mkdir(parents=True, exist_ok=True)
    p.handoff.write_text("\n\n".join([entry, *handoffs(p)][:keep]) + "\n")


def write_index(p: Paths) -> Path:
    notes = all_notes(p)
    lines = [
        "# Project memory (auto-generated by grok-god-mode, do not edit)",
        "",
        "Before a task, run `python3 .grok/god-mode/godmode.py memory recall \"<task>\"` and read",
        "the notes it returns. Open a file below only when its line matters to the task.",
        "",
    ]
    hs = handoffs(p)
    if hs:
        first = hs[0].splitlines()
        lines += [f"## Last handoff ({first[0][3:]})", *first[1:6], ""]
    budget = INDEX_LINES - len(lines)
    by_kind = defaultdict(list)
    for x in notes:
        by_kind[x.kind].append(x)
    for kind in ("decision", "gotcha", "fix", "check"):
        items = sorted(by_kind.get(kind, []), key=rank, reverse=True)
        if not items or budget <= 2:
            continue
        lines.append(f"## {PLURAL[kind].capitalize()} ({len(items)})")
        budget -= 1
        for x in items[: max(1, min(len(items), budget // 3))]:
            rel = x.path.relative_to(p.root)
            lines.append(f"- {x.title} → `{rel}`")
            budget -= 1
        lines.append("")
    p.rules.mkdir(parents=True, exist_ok=True)
    out = p.rules / "memory-index.md"
    out.write_text("\n".join(lines).rstrip() + "\n")
    return out


def write_learned(p: Paths) -> tuple[Path, int]:
    lessons = [x for x in all_notes(p, ("lesson",)) if x.num("count") >= PROMOTE_AT]
    lessons.sort(key=rank, reverse=True)
    lessons = lessons[:MAX_LEARNED_RULES]
    lines = [
        "# Learned rules (auto-generated by grok-god-mode, do not edit)",
        "",
        "Each rule below came from a real mistake in this project that happened more than once.",
        "Follow them. Change one by editing its lesson file in .grok/memory/lessons/.",
        "",
    ]
    for x in lessons:
        lines.append(f"- {x.title} (seen {x.num('count')}x)")
    if not lessons:
        lines.append("- (none yet: a lesson becomes a rule after it shows up twice)")
    p.rules.mkdir(parents=True, exist_ok=True)
    out = p.rules / "learned.md"
    out.write_text("\n".join(lines) + "\n")
    return out, len(lessons)


def _gc_merge_twins(p: Paths, notes: list[Note], dry: bool) -> tuple[list[Note], list[str]]:
    keep: list[Note] = []
    merged: list[str] = []
    for x in notes:
        twin = next((k for k in keep if similarity(k.title, x.title) >= SIMILAR), None)
        if twin is None:
            keep.append(x)
            continue
        merged.append(f"{x.path.relative_to(p.root)} -> {twin.path.relative_to(p.root)}")
        if dry:
            continue
        twin.meta["count"] = str(twin.num("count") + max(x.num("count"), 1))
        twin.meta["hits"] = str(twin.num("hits") + x.num("hits"))
        if x.body not in twin.body:
            twin.body += f"\n\nMerged: {x.body}"
        twin.save()
        x.path.unlink()
    return keep, merged


def _gc_archive_excess(
    p: Paths, kind: str, keep: list[Note], cutoff: str, max_per_kind: int, dry: bool
) -> list[str]:
    archived: list[str] = []
    for i, x in enumerate(keep):
        stale = kind != "decision" and x.num("hits") == 0 and x.meta.get("last_used", today()) < cutoff
        if not stale and i < max_per_kind:
            continue
        archived.append(str(x.path.relative_to(p.root)))
        if not dry:
            archive_note(p, x.path)
    return archived


def gc(p: Paths, days: int = 90, max_per_kind: int = 200, dry: bool = False) -> dict:
    report = {"merged": [], "archived": []}
    cutoff = (dt.date.today() - dt.timedelta(days=days)).isoformat()
    for kind in KINDS:
        notes = sorted(all_notes(p, (kind,)), key=rank, reverse=True)
        keep, merged = _gc_merge_twins(p, notes, dry)
        report["merged"].extend(merged)
        report["archived"].extend(_gc_archive_excess(p, kind, keep, cutoff, max_per_kind, dry))
    if not dry:
        write_index(p)
        write_learned(p)
    return report


def _copy_archive_note(path: Path, candidate: Path) -> None:
    with path.open("rb") as source:
        dest = candidate.open("xb")
        try:
            with dest:
                shutil.copyfileobj(source, dest)
            shutil.copystat(path, candidate)
        except OSError:
            candidate.unlink()
            raise


def _link_archive_note(path: Path, candidate: Path) -> None:
    try:
        os.link(path, candidate)
    except OSError as exc:
        if exc.errno not in (errno.EXDEV, errno.EOPNOTSUPP, errno.EPERM, errno.ENOSYS):
            raise
        _copy_archive_note(path, candidate)


def archive_note(p: Paths, path: Path) -> Path:
    dest = p.archive / path.parent.name / path.name
    dest.parent.mkdir(parents=True, exist_ok=True)
    if path == dest:
        return dest
    candidate, suffix = dest, 1
    while True:
        # Creating the link claims the name without replacing an existing note.
        try:
            _link_archive_note(path, candidate)
        except FileExistsError:
            candidate = dest.with_name(f"{dest.stem}-{suffix}{dest.suffix}")
            suffix += 1
        else:
            path.unlink()
            return candidate


# ----------------------------------------------------------------- guard hook

DENY_BASH = [
    (r"\b(curl|wget)\b[^|]*\|\s*(sudo\s+)?(ba|z)?sh\b", "piping a download into a shell"),
    (r"\bgit\s+clean\s+-[a-zA-Z]*x", "git clean -x deletes ignored files such as .env"),
]
SECRET_PATH = re.compile(r"(^|/)(\.env(\.[\w.-]+)?|[^/]+\.pem|id_rsa[^/]*|credentials)$")
TEMPLATE_SUFFIXES = (".example", ".sample", ".template")
_SENSITIVE_OPERAND = re.compile(r"\.env\b|\.pem\b|id_rsa|\.aws/credentials")
_SHELL_SYNTAX = re.compile(
    r"""'[^']*'|"(?:\\.|[^"\\])*"|(?P<continuation>\\\n)|\\[\s\S]|"""
    r"""(?P<comment>(?<![^\s|;&()<>])#[^\n]*)|"""
    r"""(?P<redirect>(?<!\S)\d+[<>]+&?|&>>?|[<>]+&?)|(?P<boundary>[|;&()\n])"""
)
_SUBSTITUTION_START = re.compile(r"(?<!\\)\$\(")
_SUBSTITUTION_TOKENS = re.compile(r"""'[^']*'|"(?:\\.|[^"\\])*"|\\[\s\S]|([()])""")
_BACKTICK_SUBSTITUTION = re.compile(r"\x60([^\x60]*)\x60")
_REDIRECT = "\0"
_GIT_OPTION_VALUES = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--config-env", "--super-prefix"}
_PUSH_OPTION_VALUES = {"--repo", "--receive-pack", "--exec", "--push-option", "-o", "--recurse-submodules"}
_SHELL_OPTION_VALUES = {"-o", "+o", "-O", "+O", "--rcfile", "--init-file"}


def _shell_argvs(cmd: str) -> Iterator[list[str]]:
    start, parts = 0, []
    for match in _SHELL_SYNTAX.finditer(cmd):
        if not match.lastgroup:
            continue
        parts.append(cmd[start:match.start()])
        start = match.end()
        if match.lastgroup == "boundary":
            yield from _split_argv("".join(parts))
            parts.clear()
        elif match.lastgroup == "redirect":
            parts.append(f" {_REDIRECT} ")
    parts.append(cmd[start:])
    yield from _split_argv("".join(parts))


def _split_argv(command: str) -> Iterator[list[str]]:
    argv = shlex.split(command)
    if argv:
        yield argv


def _without_redirects(args: list[str]) -> list[str]:
    operands = []
    tokens = iter(args)
    for arg in tokens:
        if arg == _REDIRECT:
            next(tokens, None)
        else:
            operands.append(arg)
    return operands


def _shell_substitutions(cmd: str) -> Iterator[str]:
    start = 0
    while match := _SUBSTITUTION_START.search(cmd, start):
        level = 1
        for token in _SUBSTITUTION_TOKENS.finditer(cmd, match.end()):
            if token.group(1) == "(":
                level += 1
            elif token.group(1) == ")":
                level -= 1
                if level == 0:
                    yield cmd[match.end():token.start()]
                    start = token.end()
                    break
        else:
            break
    for match in _BACKTICK_SUBSTITUTION.finditer(cmd):
        yield match.group(1)


def _git_push_reason(args: list[str]) -> str:
    tokens = iter(args)
    for arg in tokens:
        if not arg.startswith("-"):
            if arg != "push":
                return ""
            break
        if arg in _GIT_OPTION_VALUES:
            next(tokens, None)
    else:
        return ""

    operands = []
    for arg in tokens:
        if arg == "--":
            operands.extend(tokens)
            break
        if arg in _PUSH_OPTION_VALUES:
            next(tokens, None)
        elif arg == "--force" or re.fullmatch(r"-[vnqud46]*f[vnqud46f]*", arg):
            return "force push is blocked by grok-god-mode"
        elif not arg.startswith("-"):
            operands.append(arg)
    for refspec in operands[1:]:
        dest = refspec.lstrip("+").rsplit(":", 1)[-1].removeprefix("refs/heads/")
        if dest in ("main", "master"):
            return "pushing to main or master is blocked: open a PR"
    return ""


def _removes_protected_path(args: list[str]) -> bool:
    dangerous_option, parse_options = False, True
    operands = []
    for arg in args:
        if parse_options and arg == "--":
            parse_options = False
        elif parse_options and arg.startswith("-") and arg != "-":
            if arg in ("--recursive", "--force") or re.fullmatch(r"-[a-zA-Z]*[rRf][a-zA-Z]*", arg):
                dangerous_option = True
        else:
            operands.append(arg)
    if not dangerous_option:
        return False
    for path in operands:
        while path.startswith("./"):
            path = path[2:]
        target = path.removesuffix("*") if path.endswith("/*") else path
        if target and (target.rstrip("/") in ("~", "$HOME", "${HOME}", "..", ".git") or not target.strip("/")):
            return True
    return False


def _guard_tool_input(event: dict) -> tuple[str, dict]:
    tool = str(event.get("toolName") or event.get("tool_name") or "")
    inp = event.get("toolInput") or event.get("tool_input") or {}
    if not isinstance(inp, dict):
        inp = {"command": str(inp)}
    return tool, inp


def _shell_script(tool: str, args: list[str]) -> str:
    if tool == "eval":
        return " ".join(args)
    if tool in ("sh", "bash", "zsh", "dash", "ksh", "fish", "csh", "tcsh"):
        tokens = iter(_without_redirects(args))
        for arg in tokens:
            if arg == "--":
                break
            if re.fullmatch(r"-[a-zA-Z]*c[a-zA-Z]*", arg):
                return next(tokens, "")
            if arg in _SHELL_OPTION_VALUES:
                next(tokens, None)
            elif not arg.startswith(("-", "+")):
                break
    return ""


def _guard_bash(cmd: str, depth: int = 0) -> tuple[bool, str]:
    if depth >= 16:
        return False, "shell command nesting exceeds the guard limit"
    for rx, why in DENY_BASH:
        if re.search(rx, cmd):
            return False, why
    for body in _shell_substitutions(cmd):
        ok, reason = _guard_bash(body, depth + 1)
        if not ok:
            return False, reason
    try:
        argvs = list(_shell_argvs(cmd))
    except ValueError:
        return False, "unable to parse shell command"
    for argv in argvs:
        # Also inspect commands after an environment assignment or a wrapper.
        for i, token in enumerate(argv):
            tool = Path(token).name
            script = _shell_script(tool, argv[i + 1:])
            if script:
                ok, reason = _guard_bash(script, depth + 1)
                if not ok:
                    return False, reason
            if tool == "git":
                reason = _git_push_reason(_without_redirects(argv[i + 1:]))
                if reason:
                    return False, reason
            if tool == "rm" and _removes_protected_path(_without_redirects(argv[i + 1:])):
                return False, "recursive delete of a root, home, parent or .git folder"
            if tool in ("cat", "less", "head", "tail", "more") and any(
                _SENSITIVE_OPERAND.search(arg) and not arg.endswith(TEMPLATE_SUFFIXES)
                for arg in argv[i + 1:]
            ):
                return False, "reading a secrets file"
    return True, ""


def _guard_read_path(path: str) -> tuple[bool, str]:
    if not path or not SECRET_PATH.search(path):
        return True, ""
    if path.endswith(TEMPLATE_SUFFIXES):
        return True, ""
    return False, f"{Path(path).name} looks like a secrets file"


def guard(event: dict) -> tuple[bool, str]:
    tool, inp = _guard_tool_input(event)
    if tool.lower() in ("bash", "shell", "run_terminal_cmd", "terminal"):
        cmd = str(inp.get("command") or inp.get("cmd") or "")
        return _guard_bash(cmd)
    path = str(inp.get("file_path") or inp.get("path") or inp.get("target_file") or "")
    return _guard_read_path(path)


def ledger_rows(p: Paths, days: int = 30) -> list[dict]:
    if not p.ledger.exists():
        return []
    cutoff = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days)).isoformat()
    rows = []
    for line in p.ledger.read_text().splitlines():
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if r.get("ts", "") >= cutoff:
            rows.append(r)
    return rows


def read_body(v: str | None) -> str:
    if v == "-":
        return sys.stdin.read()
    return v or ""


def split(v) -> list[str]:
    if not v:
        return []
    if isinstance(v, list):
        return [x for item in v for x in split(item)]
    return [x.strip() for x in str(v).split(",") if x.strip()]


# ----------------------------------------------------------------- CLI

def cmd_doctor(_a) -> None:
    p = P()
    checks = []
    checks.append(("python", sys.version_info >= (3, 9), sys.version.split()[0]))
    for label, path in [
        ("godmode.py", p.gm / "godmode.py"),
        ("hooks", p.grok / "hooks" / "god-mode.json"),
        ("memory", p.mem),
    ]:
        rel = str(path.relative_to(p.root)) if path.exists() else "missing"
        checks.append((label, path.exists(), rel))
    idx = p.rules / "memory-index.md"
    size = len(idx.read_text()) // 4 if idx.exists() else 0
    checks.append(("memory index", idx.exists(), f"about {size} tokens per session"))
    learned = p.rules / "learned.md"
    checks.append(
        ("learned rules", learned.exists(), str(learned.relative_to(p.root)) if learned.exists() else "missing")
    )
    for label, okay, note in checks:
        print(f"{'ok ' if okay else '-- '} {label:<15} {note}")


def _memory_add(p: Paths, a) -> None:
    n, merged = add_note(p, a.kind, a.title, read_body(a.body), split(a.tags), split(a.paths), a.source or "")
    write_index(p)
    if a.kind == "lesson":
        write_learned(p)
    print(("merged into " if merged else "added ") + str(n.path.relative_to(p.root)) + f" (seen {n.num('count')}x)")


def _memory_recall_json(res: list[tuple[float, Note]], root: Path) -> None:
    print(
        json.dumps(
            [
                {
                    "title": x.title,
                    "kind": x.kind,
                    "file": str(x.path.relative_to(root)),
                    "score": round(s, 2),
                    "body": x.body[:600],
                }
                for s, x in res
            ],
            indent=2,
        )
    )


def _memory_recall_text(res: list[tuple[float, Note]], root: Path) -> None:
    if not res:
        print("nothing in memory for this yet")
        return
    for _, x in res:
        print(f"[{x.kind}] {x.title}  ({x.path.relative_to(root)})")
        for ln in x.body.splitlines()[:4]:
            print(f"    {ln}")


def _memory_recall(p: Paths, a) -> None:
    kinds = tuple(split(a.kind)) or KINDS
    res = recall(p, a.query, kinds, a.n, split(a.files), touch=not a.peek)
    if a.json:
        _memory_recall_json(res, p.root)
        return
    _memory_recall_text(res, p.root)


def _memory_gc(p: Paths, a) -> None:
    r = gc(p, a.days, a.max, a.dry_run)
    if a.json:
        print(json.dumps(r, indent=2))
        return
    print(f"merged {len(r['merged'])}, archived {len(r['archived'])}" + (" (dry run)" if a.dry_run else ""))
    for line in r["merged"] + r["archived"]:
        print("  " + line)


def _memory_archive(p: Paths, a) -> None:
    for f in a.files_pos:
        src = (p.root / f).resolve()
        if p.mem.resolve() in src.parents and src.exists():
            print("archived", archive_note(p, src).relative_to(p.root))
    write_index(p)
    write_learned(p)


def _memory_handoff(p: Paths, a) -> None:
    text = read_body(a.body or "-").strip()
    save_handoff(p, text)
    write_index(p)
    print("handoff saved")


def _memory_stats(p: Paths) -> None:
    notes = all_notes(p)
    c = Counter(x.kind for x in notes)
    print(", ".join(f"{k}: {c.get(k, 0)}" for k in KINDS))
    idx = p.rules / "memory-index.md"
    print(f"index: about {len(idx.read_text()) // 4 if idx.exists() else 0} tokens loaded per session")


def cmd_memory(a) -> None:
    p = P()
    actions = {
        "add": lambda: _memory_add(p, a),
        "recall": lambda: _memory_recall(p, a),
        "index": lambda: print(write_index(p).relative_to(p.root)),
        "gc": lambda: _memory_gc(p, a),
        "archive": lambda: _memory_archive(p, a),
        "handoff": lambda: _memory_handoff(p, a),
        "stats": lambda: _memory_stats(p),
    }
    handler = actions.get(a.action)
    if handler is None:
        raise SystemExit(f"unknown memory action: {a.action}")
    handler()


def cmd_learn(a) -> None:
    p = P()
    if a.action == "add":
        kind = "check" if a.check else "lesson"
        n, merged = add_note(p, kind, a.text, a.evidence or "", split(a.tags), split(a.paths), a.source or "")
        _, total = write_learned(p)
        write_index(p)
        state = "rule" if kind == "lesson" and n.num("count") >= PROMOTE_AT else kind
        print(f"{'merged' if merged else 'added'}: {n.title} (seen {n.num('count')}x, now a {state}; {total} learned rules)")
    else:
        out, total = write_learned(p)
        print(f"{out.relative_to(p.root)}: {total} rules")


def cmd_ledger(a) -> None:
    p = P()
    if a.action == "add":
        row = json.loads(a.json) if a.json else {}
        row.setdefault("type", "event")
        row["ts"] = now()
        p.ledger.parent.mkdir(parents=True, exist_ok=True)
        with p.ledger.open("a") as fh:
            fh.write(json.dumps(row) + "\n")
        print("logged")
    else:
        rows = ledger_rows(p, a.days)
        by_type = Counter(r.get("type", "?") for r in rows)
        print(json.dumps({"events": len(rows), "by_type": dict(by_type)}, indent=2))


def cmd_hook(a) -> None:
    raw = sys.stdin.read()
    try:
        event = json.loads(raw) if raw.strip() else {}
    except ValueError:
        event = {}
    if a.name == "guard":
        if os.environ.get("GOD_MODE_GUARD") == "off":
            return
        ok, why = guard(event)
        if not ok:
            print(json.dumps({"decision": "deny", "reason": why}))
            sys.exit(2)
    elif a.name == "ledger":
        p = P()
        row = {
            "type": "event",
            "ts": now(),
            "event": event.get("hookEventName") or os.environ.get("GROK_HOOK_EVENT", ""),
            "session": event.get("sessionId") or os.environ.get("GROK_SESSION_ID", ""),
            "tool": event.get("toolName", ""),
        }
        try:
            p.ledger.parent.mkdir(parents=True, exist_ok=True)
            with p.ledger.open("a") as fh:
                fh.write(json.dumps(row) + "\n")
        except OSError:
            pass


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(prog="godmode.py", description="grok-god-mode (vendored) " + VERSION)
    sub = ap.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("doctor", help="check the vendored install")
    s.set_defaults(fn=cmd_doctor)

    s = sub.add_parser("memory", help="shared project memory")
    s.add_argument("action", choices=["add", "recall", "index", "gc", "archive", "handoff", "stats"])
    s.add_argument("kind_or_query", nargs="?", default="")
    s.add_argument("title", nargs="?", default="")
    s.add_argument("files_pos", nargs="*", default=[])
    s.add_argument("--body")
    s.add_argument("--tags")
    s.add_argument("--paths")
    s.add_argument("--source")
    s.add_argument("--kind")
    s.add_argument("--files", nargs="*")
    s.add_argument("-n", type=int, default=5)
    s.add_argument("--peek", action="store_true", help="recall without counting a hit")
    s.add_argument("--json", action="store_true")
    s.add_argument("--days", type=int, default=90)
    s.add_argument("--max", type=int, default=200)
    s.add_argument("--dry-run", action="store_true")
    s.set_defaults(fn=cmd_memory)

    s = sub.add_parser("learn", help="turn mistakes into rules and checks")
    s.add_argument("action", choices=["add", "rules"])
    s.add_argument("text", nargs="?", default="")
    s.add_argument("--check", action="store_true", help="save as a review check instead of a rule")
    s.add_argument("--evidence")
    s.add_argument("--tags")
    s.add_argument("--paths")
    s.add_argument("--source")
    s.set_defaults(fn=cmd_learn)

    s = sub.add_parser("ledger", help="append-only hook event log")
    s.add_argument("action", choices=["add", "stats"])
    s.add_argument("--json")
    s.add_argument("--days", type=int, default=7)
    s.set_defaults(fn=cmd_ledger)

    s = sub.add_parser("hook", help="entry point for Grok Build hooks")
    s.add_argument("name", choices=["guard", "ledger"])
    s.set_defaults(fn=cmd_hook)

    a = ap.parse_args(argv)
    if a.cmd == "memory":
        _normalize_memory_args(a)
    a.fn(a)


def _normalize_memory_args(a) -> None:
    if a.action == "add":
        a.kind, a.title = a.kind_or_query, a.title
        if not a.title:
            raise SystemExit('usage: memory add KIND "TITLE" [--body TEXT|-]')
    elif a.action == "recall":
        a.query = " ".join(x for x in [a.kind_or_query, a.title] if x)
    elif a.action == "archive":
        a.files_pos = [x for x in [a.kind_or_query, a.title, *a.files_pos] if x]
    elif a.action == "handoff" and a.kind_or_query and not a.body:
        a.body = a.kind_or_query


if __name__ == "__main__":
    main()
