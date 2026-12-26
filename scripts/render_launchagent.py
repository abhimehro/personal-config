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
    """Reject unknown template tokens; inserted filesystem paths are literal."""
    return TOKEN.sub(lambda match: paths[match.group()], value)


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


def validate_maintenance_env(env: dict[str, str]) -> None:
    """Keep the per-user binary search path and script root portable."""
    expected = {"HOME": "@HOME@", "MAINTENANCE_HOME": "@MAINTENANCE_HOME@"}
    if not isinstance(env, dict) or not expected.items() <= env.items():
        raise ValueError("use a portable maintenance template for the environment")
    if not str(env.get("PATH", "")).startswith("@HOME@/.local/bin:"):
        raise ValueError("use a portable maintenance template for PATH")


def validate_maintenance(plist: dict[str, Any]) -> None:
    """Reject old account-specific snapshots before the installer unloads jobs."""
    validate_maintenance_env(plist["EnvironmentVariables"])
    args = plist["ProgramArguments"]
    if args[0] != "/bin/bash" or Path(args[1]).parent != Path("@MAINTENANCE_HOME@/bin"):
        raise ValueError("use a portable maintenance template for the script")
    for field in ("StandardOutPath", "StandardErrorPath"):
        if Path(plist[field]).parent != Path("@MAINTENANCE_LOG_DIR@"):
            raise ValueError(f"use a portable maintenance template for {field}")


def load_template(requested: Path, paths: dict[str, str]) -> dict[str, Any]:
    """Load a trusted plist and validate its label after expanding all strings."""
    template = select_template(requested)
    with template.open("rb") as source:
        plist = plistlib.load(source)
    if template.parent == REPO_ROOT / "maintenance/launchd":
        validate_maintenance(plist)
    plist = expand(plist, paths)
    if not isinstance(plist, dict) or plist.get("Label") != template.stem:
        raise ValueError("Label must match the template filename")
    return plist


def render(requested: Path, home: Path, install_dir: Path, log_dir: Path) -> bytes:
    """Serialize a validated LaunchAgent for this checkout and home."""
    if not all(path.is_absolute() for path in (home, install_dir, log_dir)):
        raise ValueError("installation paths must be absolute")
    paths = {
        "@HOME@": str(home),
        "@REPO_ROOT@": str(REPO_ROOT),
        "@MAINTENANCE_HOME@": str(install_dir),
        "@MAINTENANCE_LOG_DIR@": str(log_dir),
    }
    plist = load_template(requested, paths)
    return plistlib.dumps(plist, sort_keys=False)


def parse_args(home: Path) -> argparse.Namespace:
    """Use the same default directories as maintenance/install.sh."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("template", type=Path)
    parser.add_argument(
        "--maintenance-dir", type=Path, default=home / "Library/Maintenance"
    )
    parser.add_argument(
        "--maintenance-logs", type=Path, default=home / "Library/Logs/maintenance"
    )
    return parser.parse_args()


def main() -> int:
    """Render the template to stdout for the calling installer."""
    try:
        home = Path.home()
        args = parse_args(home)
        rendered = render(
            args.template, home, args.maintenance_dir, args.maintenance_logs
        )
    except (
        OSError,
        ValueError,
        RuntimeError,
        LookupError,
        TypeError,
        ExpatError,
    ) as error:
        print(f"Cannot render LaunchAgent: {error}", file=sys.stderr)
        return 1
    sys.stdout.buffer.write(rendered)
    return 0


if __name__ == "__main__":
    sys.exit(main())
