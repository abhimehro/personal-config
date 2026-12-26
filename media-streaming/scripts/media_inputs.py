"""Validate untrusted rclone listings and media approval sidecars before use."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

VIDEO = re.compile(r".+\.(mp4|mkv|avi|m4v|mov)", re.IGNORECASE)


def video_name(value: object) -> str:
    """Return one literal basename, safe for local and remote path joins."""
    if (
        not isinstance(value, str)
        or not value.isprintable()
        or value != value.strip()
        or value.startswith(("-", "."))
        or any(c in value for c in "/\\:")
        or not VIDEO.fullmatch(value)
    ):
        raise ValueError("Invalid media filename")
    return value


def list_files() -> None:
    # lsf is line-oriented: a single newline in a name could forge another entry.
    entries = json.load(
        sys.stdin, object_pairs_hook=unique_keys, parse_constant=reject_constant
    )
    if not isinstance(entries, list):
        raise TypeError("Expected a listing")
    for entry in entries:
        if not isinstance(entry, dict) or "Path" not in entry:
            raise ValueError("Invalid listing entry")
        if (
            entry.get("IsDir", False) is not False
            or entry.get("Name", entry["Path"]) != entry["Path"]
        ):
            continue
        try:
            name = video_name(entry["Path"])
        except ValueError:
            continue
        sys.stdout.write(name + "\n")


def unique_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError("Duplicate keys")
    return data


def reject_constant(value: str) -> None:
    # Python's decoder accepts NaN and Infinity by default; neither is JSON.
    raise ValueError(f"Invalid JSON constant: {value}")


def sidecar(path: Path) -> dict[str, object]:
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 65536:
        raise ValueError("Not a regular sidecar")
    data = json.loads(
        path.read_text(encoding="utf-8"),
        object_pairs_hook=unique_keys,
        parse_constant=reject_constant,
    )
    if not isinstance(data, dict) or data.get("status", "pending") != "pending":
        raise ValueError("Invalid sidecar")
    return data


def display(data: dict[str, object], key: str) -> str:
    value = data.get(key, "unknown")
    if not isinstance(value, str) or not value.isprintable():
        raise ValueError("Invalid metadata")
    return value


def candidate(path: Path, remote: str) -> None:
    data = sidecar(path)
    name = video_name(data.get("filename"))
    if (
        path.name != name + ".candidate.json"
        or data.get("alldebrid_path") != f"{remote}/{name}"
    ):
        raise ValueError("Mismatched candidate")
    # Only emit validated fields. The caller constructs the remote from its own root.
    sys.stdout.write(
        "\t".join((name, display(data, "size_human"), display(data, "queued_at")))
    )


def proposal(
    path: Path, root: Path, remote: str, folders: list[str]
) -> dict[str, object]:
    folder = path.parent
    name = video_name(path.name.removesuffix(".proposal.json"))
    media = folder / name
    # A proposal can authorize only its sibling video, never an arbitrary path.
    if (
        not path.name.endswith(".proposal.json")
        or folder.parent != root
        or folder.name not in folders
        or folder.is_symlink()
        or media.is_symlink()
        or not media.is_file()
        or not str(media).isprintable()
    ):
        raise ValueError("Invalid upload proposal path")
    data = sidecar(path)
    if (
        data.get("proposed_path") != str(media)
        or data.get("target_remote") != f"{remote}:{folder.name}"
        or not isinstance(data.get("duplicate_remote_match"), bool)
    ):
        raise ValueError("Invalid upload proposal")
    return data


def list_proposals(root: Path, remote: str, folders: list[str]) -> None:
    paths = sorted(root.rglob("*.proposal.json"))
    if not paths:
        sys.stdout.write("No pending proposals.\n")
    for path in paths:
        try:
            data = proposal(path, root, remote, folders)
            fields = [
                f"{key}: {display(data, key)}"
                for key in ("proposal_id", "created_at", "original_name", "media_type")
            ]
        except (ValueError, OSError, RecursionError):
            sys.stderr.write("Skipping invalid upload proposal\n")
            continue
        fields.extend(
            (
                f"proposed: {data['proposed_path']}",
                f"target_remote: {data['target_remote']}",
                f"duplicate: {data['duplicate_remote_match']}",
                f"sidecar: {path}",
            )
        )
        sys.stdout.write("\n".join(fields) + "\n\n")


def main(args: list[str]) -> int:
    try:
        action, *values = args
        if action == "files":
            list_files()
        elif action == "name":
            video_name(values[0])
        elif action == "candidate":
            candidate(Path(values[0]), values[1])
        elif action == "proposal":
            path, root, remote, *folders = values
            data = proposal(
                Path(path).absolute(), Path(root).absolute(), remote, folders
            )
            sys.stdout.write(
                f"{data['proposed_path']}\t{data['target_remote']}\t"
                f"{str(data['duplicate_remote_match']).lower()}"
            )
        elif action == "list-proposals":
            root, remote, *folders = values
            list_proposals(Path(root).absolute(), remote, folders)
        else:
            raise ValueError("Invalid action")
    except (ValueError, TypeError, OSError, IndexError, RecursionError):
        # Do not log untrusted contents, control sequences, or parser tracebacks.
        sys.stderr.write("Invalid media input\n")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
