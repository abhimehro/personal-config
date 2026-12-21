# Need to import a script with hyphens in the name
import importlib.util
import sys
from pathlib import Path

# Get absolute path to the target script
current_dir = Path(__file__).resolve().parent
script_path = current_dir / "fix-allowlist-format.py"

# Use the containing package so the script can resolve its sibling imports.
module_name = "fix_allowlist_format"
if __package__:
    module_name = f"{__package__}.{module_name}"
spec = importlib.util.spec_from_file_location(module_name, script_path)
fix_allowlist_format = importlib.util.module_from_spec(spec)
sys.modules[module_name] = fix_allowlist_format
spec.loader.exec_module(fix_allowlist_format)

extract_allowlist_domains_from_file = (
    fix_allowlist_format.extract_allowlist_domains_from_file
)
main = fix_allowlist_format.main
