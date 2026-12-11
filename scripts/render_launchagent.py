"""Render a launchd template as a plist, without evaluating shell expressions."""

import argparse
import plistlib
import re
import sys
from collections.abc import Iterator
from pathlib import Path
from pyexpat import ExpatError
from typing import Any

TOKEN = re.compile(r"@[A-Z][A-Z_]*@")
REPO_ROOT = Path(__file__).resolve().parents[1]
TEMPLATE_DIRS = (
    "launch-agents",
    "maintenance/launchd",
    "media-streaming/launchd",
    "macos",
)


def expand(value: Any, paths: dict[str, str]) -> Any:
    """Expand only string values; plistlib handles XML escaping on output."""
    if isinstance(value, str):
        return TOKEN.sub(lambda match: paths[match.group()], value)
    if isinstance(value, list):
        return [expand(item, paths) for item in value]
    if isinstance(value, dict):
        return {key: expand(item, paths) for key, item in value.items()}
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


def render(requested: Path, home: Path) -> bytes:
    """Validate the template label and return the plist for this checkout."""
    if not home.is_absolute():
        raise ValueError("home must be absolute")
    template = select_template(requested)
    with template.open("rb") as source:
        plist = plistlib.load(source)
    if not isinstance(plist, dict) or plist.get("Label") != template.stem:
        raise ValueError("Label must match the template filename")
    paths = {"@HOME@": str(home), "@REPO_ROOT@": str(REPO_ROOT)}
    return plistlib.dumps(expand(plist, paths), sort_keys=False)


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
