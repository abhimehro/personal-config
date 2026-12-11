#!/bin/bash

# Required parameters:
# @raycast.schemaVersion 1
# @raycast.title Agent Zsh Self-Test
# @raycast.mode fullOutput
# @raycast.packageName Agent Shell

# Optional parameters:
# @raycast.icon 🧪
# @raycast.description Verify agent-zsh launcher env (PATH, PAGER, workspace)

set -euo pipefail
export PATH="$HOME/bin:$HOME/.local/bin:/opt/homebrew/bin:/opt/homebrew/sbin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
if [[ -x "$HOME/bin/agent-zsh" ]]; then
	exec "$HOME/bin/agent-zsh" --self-test
fi
echo "agent-zsh not found in ~/bin" >&2
exit 127
