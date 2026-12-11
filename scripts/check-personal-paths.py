#!/usr/bin/env python3
"""Reject literal macOS account paths in Git-tracked text."""

import argparse
import os
import re
import subprocess  # nosec B404 - fixed Git invocation below, no shell
import sys

# Match an account component, not a variable, glob, or placeholder.
PATTERN = r"/Users/[[:alnum:]_][[:alnum:]_.@-]*/"
MATCH = re.compile(rb"([^\0]+)\0([0-9]+)\0([^\n]+)\n")
SHARED_DIRECTORY = b"/Users/Shared/"  # macOS system directory, not an account


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cached", action="store_true", help="scan the Git index")
    args = parser.parse_args()
    command = ["git", "grep", "--no-color", "-I", "--full-name", "-n", "-o", "-z", "-E"]
    if args.cached:
        command.append("--cached")
    result = subprocess.run(  # nosec B603
        command + ["-e", PATTERN, "--", ":/"], capture_output=True, check=False
    )
    if result.returncode == 1:  # no matches
        return 0
    if result.returncode != 0:
        print("Could not scan tracked files for personal paths.", file=sys.stderr)
        return 2

    failed = False
    offset = 0
    while offset < len(result.stdout):
        match = MATCH.match(result.stdout, offset)
        if match is None:
            print("Unexpected output from the personal path scan.", file=sys.stderr)
            return 2
        offset = match.end()
        filename, line_number, path = match.groups()
        if path != SHARED_DIRECTORY:
            # Do not echo the matching text or account name into CI logs.
            print(
                f"{os.fsdecode(filename)!r}:{line_number.decode()}: personal home path",
                file=sys.stderr,
            )
            failed = True

    if failed:
        print("Use a home-relative or checkout-relative path instead.", file=sys.stderr)
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
