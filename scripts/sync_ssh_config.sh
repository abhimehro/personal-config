#!/usr/bin/env bash
set -Eeuo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
# shellcheck source=scripts/lib/config-links.sh
source "$SCRIPT_DIR/lib/config-links.sh"

expected_config="$REPO_ROOT/configs/ssh/config"
expected_agent="$REPO_ROOT/configs/ssh/agent.toml"
verify="$REPO_ROOT/scripts/verify_ssh_config.sh"
DRY_RUN=0

config_require_perl
config_require_target "$expected_config" file
config_require_target "$expected_agent" file
config_prepare_ssh_dirs
config_sync_link "$HOME/.ssh/config" "$expected_config" file 600 broken
config_sync_link "$HOME/.ssh/agent.toml" "$expected_agent" file 600 broken

# Permissions hygiene
for known_hosts in "$HOME/.ssh/known_hosts" "$HOME/.ssh/known_hosts.old"; do
	if [[ -f $known_hosts && ! -L $known_hosts ]]; then
		chmod 600 "$known_hosts"
	fi
done

if [ -x "$verify" ]; then
	echo "Running verification..."
	"$verify"
else
	echo "WARN: Verification script not found or not executable: $verify"
fi
