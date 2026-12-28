#!/bin/bash

# Required parameters:
# @raycast.schemaVersion 1
# @raycast.title Run in Agent Zsh
# @raycast.mode fullOutput
# @raycast.packageName Agent Shell

# Optional parameters:
# @raycast.icon 🖥️
# @raycast.argument1 { "type": "text", "placeholder": "command", "percentEncoded": false }
# @raycast.description Run a command inside agent-zsh -c (avoids Fish)

set -euo pipefail
export PATH="$HOME/bin:$HOME/.local/bin:/opt/homebrew/bin:/opt/homebrew/sbin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
CMD=""
if [[ -z "" ]]; then
	echo "Provide a command argument" >&2
	exit 2
fi
if [[ -x "$HOME/bin/agent-zsh" ]]; then
	exec "$HOME/bin/agent-zsh" -c ""
fi
echo "agent-zsh not found in ~/bin" >&2
exit 127
