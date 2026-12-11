#!/bin/bash

# Required parameters:
# @raycast.schemaVersion 1
# @raycast.title Agent Term Doctor
# @raycast.mode fullOutput
# @raycast.packageName Agent Shell

# Optional parameters:
# @raycast.icon 🩺
# @raycast.description Run agent-term-doctor health checks for POSIX agent shells

set -euo pipefail
export PATH="$HOME/bin:$HOME/.local/bin:/opt/homebrew/bin:/opt/homebrew/sbin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
if [[ -x "$HOME/bin/agent-term-doctor" ]]; then
	exec "$HOME/bin/agent-term-doctor"
fi
echo "agent-term-doctor not found in ~/bin" >&2
exit 127
