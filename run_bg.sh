#!/bin/bash
set -euo pipefail
# The kill is the sample failure. cat still has to print it, and the script still exits 0.
bash -c 'kill -15 $$' >out.log 2>&1 || true
cat out.log
