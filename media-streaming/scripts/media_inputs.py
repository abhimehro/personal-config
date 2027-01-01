"""Validate untrusted rclone listings and media approval sidecars before use."""

from __future__ import annotations

import json
import re
import sys
from collections.abc import Iterable
from functools import partial
from pathlib import Path

VIDEO = re.compile(r".+\.(mp4|mkv|avi|m4v|mov)", re.IGNORECASE)
PATH_MARKER = re.compile(r"[/\\:]")
MEDIA_ROOT = Path.home() / "CloudMedia"
APPROVAL_ROOT = MEDIA_ROOT / "approval_needed"
REVIEW_ROOT = MEDIA_ROOT / "upload_stage"


def require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def video_name(value: object) -> str:
    """Return one literal basename, safe for local and remote path joins."""
    if not isinstance(value, str):
        raise TypeError("Expected a filename")
    require(value.isprintable(), "Non-printable filename")
    require(value == value.strip(), "Surrounding whitespace")
    require(not value.startswith(("-", ".")), "Hidden or option-like filename")
    require(not PATH_MARKER.search(value), "Path or remote marker")
    require(bool(VIDEO.fullmatch(value)), "Not a video")
    return value


def unique_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    data = dict(pairs)
    require(len(data) == len(pairs), "Duplicate keys")
    return data


def reject_constant(value: str) -> None:
    # Python's decoder accepts NaN and Infinity by default; neither is JSON.
    raise ValueError(f"Invalid JSON constant: {value}")


def listing_name(entry: object) -> str:
    if not isinstance(entry, dict) or "Path" not in entry:
        raise TypeError("Invalid listing entry")
    require(isinstance(entry["Path"], str), "Invalid listing filename")
    require(entry.get("IsDir", False) is False, "Directory entry")
    require(entry.get("Name", entry["Path"]) == entry["Path"], "Mismatched name")
    return video_name(entry["Path"])


def list_files(*, strict: bool = True) -> None:
    # lsf is line-oriented: a single newline in a name could forge another entry.
    entries = json.load(
        sys.stdin, object_pairs_hook=unique_keys, parse_constant=reject_constant
    )
    require(isinstance(entries, list), "Expected a listing")
    skipped = 0
    for entry in entries:
        try:
            name = listing_name(entry)
        except (ValueError, TypeError) as error:
            # A scan can skip an unusable entry. A duplicate check cannot
            # infer that a video is absent from a structurally incomplete list.
            if strict and isinstance(error, TypeError):
                raise
            skipped += 1
            continue
        sys.stdout.write(name + "\n")
    if skipped:
        sys.stderr.write(f"Skipped {skipped} unsafe or non-video rclone entries\n")


def queued_path(request: str, entries: Iterable[Path]) -> Path:
    """Match an existing queue entry; never open a path supplied on the command line."""
    requested = Path(request).absolute()
    for entry in entries:
        if entry == requested:
            return entry
    raise ValueError("Not a queued sidecar")


def sidecar(path: Path) -> dict[str, object]:
    require(not path.parent.is_symlink(), "Symlinked queue")
    require(not path.is_symlink(), "Symlinked sidecar")
    require(path.is_file(), "Not a regular sidecar")
    require(path.stat().st_size <= 65536, "Oversized sidecar")
    data = json.loads(
        path.read_text(encoding="utf-8"),
        object_pairs_hook=unique_keys,
        parse_constant=reject_constant,
    )
    if not isinstance(data, dict):
        raise TypeError("Expected an object")
    require(data.get("status", "pending") == "pending", "Not pending")
    return data


def display(data: dict[str, object], key: str) -> str:
    value = data.get(key, "unknown")
    if not isinstance(value, str) or not value.isprintable():
        raise ValueError("Invalid metadata")
    return value


def candidate_path(request: str) -> Path:
    parent = Path(request).absolute().parent
    for queue in (APPROVAL_ROOT / ".pending", APPROVAL_ROOT / ".approved"):
        if parent == queue:
            return queued_path(request, queue.glob("*.candidate.json"))
    raise ValueError("Unknown candidate queue")


def candidate(request: str, remote: str) -> None:
    path = candidate_path(request)
    data = sidecar(path)
    name = video_name(data.get("filename"))
    require(path.name == name + ".candidate.json", "Mismatched candidate")
    require(data.get("alldebrid_path") == f"{remote}/{name}", "Mismatched source")
    # Only emit validated fields. The caller constructs the remote from its own root.
    sys.stdout.write(
        "\t".join((name, display(data, "size_human"), display(data, "queued_at")))
    )


def proposal(path: Path, remote: str, folders: tuple[str, ...]) -> dict[str, object]:
    # A proposal can authorize only its sibling video, never an arbitrary path.
    folder = path.parent
    require(folder.name in folders, "Unexpected upload folder")
    name = video_name(path.name.removesuffix(".proposal.json"))
    media = folder / name
    require(not media.is_symlink(), "Symlinked video")
    require(media.is_file(), "Missing video")
    require(str(media).isprintable(), "Unsafe upload path")
    data = sidecar(path)
    require(data.get("proposed_path") == str(media), "Mismatched video")
    require(data.get("target_remote") == f"{remote}:{folder.name}", "Wrong destination")
    require(
        isinstance(data.get("duplicate_remote_match"), bool), "Invalid duplicate flag"
    )
    return data


def approve(request: str, remote: str, *folders: str) -> None:
    path = queued_path(request, REVIEW_ROOT.glob("*/*.proposal.json"))
    data = proposal(path, remote, folders)
    sys.stdout.write(
        f"{data['proposed_path']}\t{data['target_remote']}\t"
        f"{str(data['duplicate_remote_match']).lower()}"
    )


def list_proposals(remote: str, *folders: str) -> None:
    paths = sorted(REVIEW_ROOT.glob("*/*.proposal.json"))
    if not paths:
        sys.stdout.write("No pending proposals.\n")
    for path in paths:
        try:
            data = proposal(path, remote, folders)
            fields = [
                f"{key}: {display(data, key)}"
                for key in ("proposal_id", "created_at", "original_name", "media_type")
            ]
        except (ValueError, TypeError, OSError, RecursionError):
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
    commands = {
        "files": list_files,
        "scan-files": partial(list_files, strict=False),
        "name": video_name,
        "candidate": candidate,
        "proposal": approve,
        "list-proposals": list_proposals,
    }
    try:
        action, *values = args
        commands[action](*values)
    except (ValueError, TypeError, OSError, KeyError, RecursionError):
        # Do not log untrusted contents, control sequences, or parser tracebacks.
        sys.stderr.write("Invalid media input\n")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
