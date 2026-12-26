#!/usr/bin/env bash
# GNU timeout normally creates its own process group. Only use implementations
# that can leave a command in the caller's managed job group instead.
maintenance_foreground_timeout_command() {
	local candidate executable
	for candidate in gtimeout timeout; do
		executable=$(command -v "$candidate") || continue
		if "$executable" --help 2>/dev/null | grep -F -- --foreground >/dev/null; then
			printf '%s\n' "$executable"
			return 0
		fi
	done
	return 127
}

maintenance_foreground_timeout() {
	local timeout_command
	timeout_command=$(maintenance_foreground_timeout_command) || return 127
	"$timeout_command" --foreground "$@"
}
