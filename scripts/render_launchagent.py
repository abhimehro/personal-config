"""Render a launchd template as a plist, without evaluating shell expressions."""

import argparse
import plistlib
import re
import sys
from collections.abc import Iterator
from pathlib import Path
from pyexpat import ExpatError
from typing import Any

TOKEN = re.compile(r"@[^@]+@")
REPO_ROOT = Path(__file__).resolve().parents[1]
TEMPLATE_DIRS = (
    "launch-agents",
    "maintenance/launchd",
    "media-streaming/launchd",
    "macos",
)


def expand_string(value: str, paths: dict[str, str]) -> str:
    """Replace only known tokens and reject tokens introduced by substitutions."""
    rendered = TOKEN.sub(lambda match: paths[match.group()], value)
    leftover = TOKEN.search(rendered)
    if leftover is not None:
        raise ValueError(f"unexpanded placeholder {leftover.group()!r}")
    return rendered


def expand_dictionary(value: dict[str, Any], paths: dict[str, str]) -> dict[str, Any]:
    """Expand dictionary keys without silently overwriting a setting."""
    rendered = {
        expand_string(key, paths): expand(item, paths) for key, item in value.items()
    }
    if len(rendered) != len(value):
        raise ValueError("duplicate dictionary key after path expansion")
    return rendered


def expand(value: Any, paths: dict[str, str]) -> Any:
    """Expand all plist strings; plistlib handles XML escaping on output."""
    if isinstance(value, str):
        return expand_string(value, paths)
    if isinstance(value, list):
        return [expand(item, paths) for item in value]
    if isinstance(value, dict):
        return expand_dictionary(value, paths)
    return value


def checkout_templates() -> Iterator[Path]:
    """Enumerate templates without following symlinked directories."""
    for template_dir in TEMPLATE_DIRS:
        directory = REPO_ROOT / template_dir
        if directory.resolve() == directory:
            yield from directory.glob("*.plist")


def select_template(requested: Path) -> Path:
    """Use the CLI path only to select a real template from this checkout."""
    target = requested.resolve()
    for candidate in checkout_templates():
        if candidate != target:
            continue
        if candidate.is_symlink():
            break
        if candidate.is_file():
            return candidate
    raise ValueError(
        "choose a plist from an active template directory in this checkout"
    )


def load_template(requested: Path, paths: dict[str, str]) -> dict[str, Any]:
    """Load a trusted plist and validate its label after expanding all strings."""
    template = select_template(requested)
    with template.open("rb") as source:
        plist = expand(plistlib.load(source), paths)
    if not isinstance(plist, dict) or plist.get("Label") != template.stem:
        raise ValueError("Label must match the template filename")
    return plist


def render(requested: Path, home: Path) -> bytes:
    """Serialize a validated LaunchAgent for this checkout and home."""
    if not home.is_absolute():
        raise ValueError("home must be absolute")
    plist = load_template(
        requested, {"@HOME@": str(home), "@REPO_ROOT@": str(REPO_ROOT)}
    )
    return plistlib.dumps(plist, sort_keys=False)


def main() -> int:
    """Render the template to stdout for the calling installer."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("template", type=Path)
    args = parser.parse_args()
    try:
        rendered = render(args.template, Path.home())
    except (OSError, ValueError, RuntimeError, KeyError, ExpatError) as error:
        print(f"Cannot render {args.template.name!r}: {error}", file=sys.stderr)
        return 1
    sys.stdout.buffer.write(rendered)
    return 0


if __name__ == "__main__":
    sys.exit(main())
