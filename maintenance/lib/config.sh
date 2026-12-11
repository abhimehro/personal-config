#!/usr/bin/env bash
# config.env is executable shell, not dotenv data.

_maintenance_trusted_mode() {
	local path="$1"
	local metadata owner mode
	metadata=$(stat -c '%u %a' "$path" 2>/dev/null || stat -f '%u %Lp' "$path" 2>/dev/null) || return 1
	IFS=' ' read -r owner mode <<<"$metadata"
	[[ $owner == "$EUID" || $owner == 0 ]] && [[ $mode =~ ^[0-7]{3,4}$ ]] &&
		(((8#$mode & 0022) == 0))
}

# The script and its installation/checkout directory must already be trusted.
# Check the config directory as well as the file; a writable directory permits
# replacing a read-only file. An absent optional file is OK.
maintenance_load_config() {
	local config_path="$1"
	local config_dir="${config_path%/*}"
	if [[ ! -e $config_dir && ! -L $config_dir ]]; then
		return 0
	fi
	if [[ -L $config_dir || ! -d $config_dir || ! -x $config_dir ]] ||
		! _maintenance_trusted_mode "$config_dir"; then
		printf 'ERROR: refusing to load config from an unsafe directory: %q\n' "$config_dir" >&2
		return 1
	fi
	if [[ ! -e $config_path && ! -L $config_path ]]; then
		return 0
	fi
	if [[ -L $config_path || ! -f $config_path || ! -r $config_path ]] ||
		! _maintenance_trusted_mode "$config_path"; then
		printf 'ERROR: refusing to source unsafe config: %q\n' "$config_path" >&2
		return 1
	fi
	# shellcheck disable=SC1090
	source "$config_path" 2>/dev/null || {
		printf 'ERROR: could not source config: %q\n' "$config_path" >&2
		return 1
	}
}
