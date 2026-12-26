"""Local git repo that implements the Git Data paths CAS tests need."""

from __future__ import annotations

import base64
import os
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pr_lifecycle_github_http import CasError


@dataclass(frozen=True)
class TreeEntrySpec:
    """One tree entry to replace or append when building a git tree."""

    rel_path: str
    mode: str
    typ: str
    blob: str

OWNER = "abhimehro"
REPO = "personal-config"
_GIT_REPO_OVERRIDES = (
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_COMMON_DIR",
    "GIT_DIR",
    "GIT_GRAFT_FILE",
    "GIT_IMPLICIT_WORK_TREE",
    "GIT_INDEX_FILE",
    "GIT_NAMESPACE",
    "GIT_OBJECT_DIRECTORY",
    "GIT_SHALLOW_FILE",
    "GIT_WORK_TREE",
)


def _git(
    repo: Path, *args: str, input_text: str | None = None, strip: bool = True
) -> str:
    env = os.environ.copy()
    for name in _GIT_REPO_OVERRIDES:
        env.pop(name, None)
    completed = subprocess.run(
        ["git", "-C", str(repo), *args],
        input=input_text.encode("utf-8") if input_text is not None else None,
        capture_output=True,
        check=True,
        env=env,
    )
    stdout = completed.stdout.decode("utf-8")
    return stdout.strip() if strip else stdout


class LocalGitCasBackend:
    """In-process git objects backing a minimal GitHub Git Data API surface."""

    def __init__(self, branch: str = "automation/pr-lifecycle-ledger") -> None:
        self.branch = branch
        self.data_path = "pr-lifecycle-ledger.yaml"
        self._tmpdir = tempfile.TemporaryDirectory(prefix="ledger-cas-git-")
        self.repo = Path(self._tmpdir.name)
        _git(self.repo, "init", "-b", branch)
        _git(self.repo, "config", "user.email", "cas-test@example.com")
        _git(self.repo, "config", "user.name", "cas-test")

    def cleanup(self) -> None:
        self._tmpdir.cleanup()

    def seed_ledger(self, text: str) -> str:
        """Write initial ledger content; return the tip commit SHA."""
        blob = _git(self.repo, "hash-object", "-w", "--stdin", input_text=text)
        tree = _git(
            self.repo,
            "mktree",
            input_text=f"100644 blob {blob}\t{self.data_path}\n",
        )
        commit = _git(
            self.repo,
            "commit-tree",
            tree,
            "-m",
            "seed ledger",
        )
        _git(self.repo, "update-ref", f"refs/heads/{self.branch}", commit)
        return commit

    def tip(self) -> str:
        return _git(self.repo, "rev-parse", f"refs/heads/{self.branch}")

    def ledger_bytes_at_tip(self) -> str:
        commit = self.tip()
        tree = _git(self.repo, "rev-parse", f"{commit}^{{tree}}")
        for line in _git(self.repo, "ls-tree", tree).splitlines():
            parts = line.split()
            if len(parts) >= 4 and parts[3] == self.data_path:
                return _git(self.repo, "cat-file", "-p", parts[2], strip=False)
        raise CasError()

    def request(self, method: str, path: str, body: dict[str, Any] | None = None) -> Any:
        if method == "GET":
            return self._handle_get(path)
        if method == "POST":
            return self._handle_post(path, body)
        if method == "PATCH":
            return self._handle_patch(path, body)
        raise AssertionError((method, path, body))

    def _handle_get(self, path: str) -> Any:
        if path.endswith(f"/git/ref/heads/{self.branch}"):
            return self._get_branch_ref()
        if f"/contents/{self.data_path}?ref=" in path:
            return self._get_contents_meta(path.split("?ref=", 1)[1])
        if "/git/blobs/" in path:
            return self._get_blob(path.rsplit("/", 1)[-1])
        if "/git/commits/" in path:
            return self._get_commit(path.rsplit("/", 1)[-1])
        raise AssertionError(("GET", path))

    def _get_branch_ref(self) -> dict[str, Any]:
        sha = self.tip()
        return {"ref": f"refs/heads/{self.branch}", "object": {"sha": sha, "type": "commit"}}

    def _blob_at_data_path(self, tree: str) -> str | None:
        for line in _git(self.repo, "ls-tree", tree).splitlines():
            parts = line.split()
            if len(parts) >= 4 and parts[3] == self.data_path:
                return parts[2]
        return None

    def _get_contents_meta(self, ref: str) -> dict[str, Any]:
        tree = _git(self.repo, "rev-parse", f"{ref}^{{tree}}")
        blob = self._blob_at_data_path(tree)
        if blob is None:
            raise CasError(http_code=404)
        size = int(_git(self.repo, "cat-file", "-s", blob))
        return {"sha": blob, "size": size, "encoding": "base64", "content": ""}

    def _get_blob(self, blob: str) -> dict[str, str]:
        raw = _git(self.repo, "cat-file", "-p", blob, strip=False)
        encoded = base64.b64encode(raw.encode("utf-8")).decode("ascii")
        return {"encoding": "base64", "content": encoded, "sha": blob}

    def _get_commit(self, sha: str) -> dict[str, Any]:
        return {"sha": sha, "tree": {"sha": _git(self.repo, "rev-parse", f"{sha}^{{tree}}")}}

    def _handle_post(self, path: str, body: dict[str, Any] | None) -> Any:
        assert body is not None
        if path.endswith("/git/blobs"):
            content = str(body.get("content", ""))
            blob = _git(self.repo, "hash-object", "-w", "--stdin", input_text=content)
            return {"sha": blob}
        if path.endswith("/git/trees"):
            return self._post_tree(body)
        if path.endswith("/git/commits"):
            tree = str(body["tree"])
            parent = str(body["parents"][0])
            message = str(body.get("message", "update"))
            commit = _git(self.repo, "commit-tree", tree, "-p", parent, "-m", message)
            return {"sha": commit}
        raise AssertionError(("POST", path))

    def _tree_entry_line(self, mode: str, typ: str, blob: str, rel_path: str) -> str:
        return f"{mode} {typ} {blob}\t{rel_path}\n"

    def _normalize_ls_tree_mode(self, entry_mode: str) -> str:
        return entry_mode[3:] if entry_mode.startswith("0") else entry_mode

    def _replace_or_append_tree_entry(
        self, base_tree: str, entry: TreeEntrySpec
    ) -> str:
        lines: list[str] = []
        replaced = False
        for line in _git(self.repo, "ls-tree", base_tree).splitlines():
            parts = line.split(maxsplit=3)
            if len(parts) >= 4 and parts[3] == entry.rel_path:
                lines.append(
                    self._tree_entry_line(
                        entry.mode, entry.typ, entry.blob, entry.rel_path
                    )
                )
                replaced = True
                continue
            entry_mode, entry_type, entry_sha, name = parts
            lines.append(
                self._tree_entry_line(
                    self._normalize_ls_tree_mode(entry_mode),
                    entry_type,
                    entry_sha,
                    name,
                )
            )
        if not replaced:
            lines.append(
                self._tree_entry_line(
                    entry.mode, entry.typ, entry.blob, entry.rel_path
                )
            )
        return "".join(lines)

    def _post_tree(self, body: dict[str, Any]) -> dict[str, str]:
        entry = body["tree"][0]
        mktree_input = self._replace_or_append_tree_entry(
            str(body["base_tree"]),
            TreeEntrySpec(
                rel_path=str(entry["path"]),
                mode=str(entry.get("mode", "100644")),
                typ=str(entry.get("type", "blob")),
                blob=str(entry["sha"]),
            ),
        )
        return {"sha": _git(self.repo, "mktree", input_text=mktree_input)}

    def _handle_patch(self, path: str, body: dict[str, Any] | None) -> dict[str, Any]:
        assert body is not None
        if f"/git/refs/heads/{self.branch}" not in path:
            raise AssertionError(("PATCH", path))
        new_sha = str(body["sha"])
        current = self.tip()
        if not body.get("force", False):
            try:
                _git(self.repo, "merge-base", "--is-ancestor", current, new_sha)
            except subprocess.CalledProcessError as exc:
                if exc.returncode == 1:
                    raise CasError(http_code=422) from exc
                raise
        _git(self.repo, "update-ref", f"refs/heads/{self.branch}", new_sha, current)
        return {"ref": f"refs/heads/{self.branch}", "object": {"sha": new_sha}}
