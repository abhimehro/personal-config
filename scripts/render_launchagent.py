"""Render a launchd template as a plist, without evaluating shell expressions."""

import argparse
import plistlib
import re
import sys
from pathlib import Path
from pyexpat import ExpatError
from typing import Any

TOKEN = re.compile(r"@[A-Z][A-Z_]*@")


def expand(value: Any, paths: dict[str, str]) -> Any:
    """Expand only string values; plistlib handles XML escaping on output."""
    if isinstance(value, str):
        return TOKEN.sub(lambda match: paths[match.group()], value)
    if isinstance(value, list):
        return [expand(item, paths) for item in value]
    if isinstance(value, dict):
        return {key: expand(item, paths) for key, item in value.items()}
    return value


def render(template: Path, repo_root: Path, home: Path) -> bytes:
    """Validate the template label and return the plist for this checkout."""
    if not repo_root.is_absolute() or not home.is_absolute():
        raise ValueError("home and repo root must be absolute")
    with template.open("rb") as source:
        plist = plistlib.load(source)
    if not isinstance(plist, dict) or plist.get("Label") != template.stem:
        raise ValueError("Label must match the template filename")
    paths = {"@HOME@": str(home), "@REPO_ROOT@": str(repo_root)}
    return plistlib.dumps(expand(plist, paths), sort_keys=False)


def main() -> int:
    """Render the template to stdout for the calling installer."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("template", type=Path)
    parser.add_argument("repo_root", type=Path)
    args = parser.parse_args()
    try:
        rendered = render(args.template, args.repo_root, Path.home())
    except (OSError, ValueError, RuntimeError, KeyError, ExpatError) as error:
        print(f"Cannot render {args.template.name}: {error}", file=sys.stderr)
        return 1
    sys.stdout.buffer.write(rendered)
    return 0


if __name__ == "__main__":
    sys.exit(main())
