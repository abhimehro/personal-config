#!/bin/bash
set -euo pipefail
# The kill is the whole script. Leave its non-zero status as the script's exit code.
bash -c 'kill -15 $$' >out.log 2>&1
