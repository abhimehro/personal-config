#!/usr/bin/env bash
# Config sync assumes the checkout and destination parent directories are
# trusted. These checks protect the managed leaf paths, not writable ancestors.

config_require_target() {
	local target="$1" kind="$2"
	if [[ ! -L $target && -r $target ]] &&
		{ [[ $kind == file && -f $target ]] || [[ $kind == directory && -d $target && -x $target ]]; }; then
		return 0
	fi
	printf 'ERROR: Expected a readable %s target (not a symlink): %s\n' "$kind" "$target" >&2
	return 1
}

config_link_identity() {
	# Both GNU and BSD stat inspect the link itself unless given -L.
	stat -c '%u:%d:%i' "$1" 2>/dev/null || stat -f '%u:%d:%i' "$1" 2>/dev/null
}

config_read_owned_link() {
	local link="$1" before after
	if [[ ! -L $link ]]; then
		printf 'ERROR: Expected a symlink: %s\n' "$link" >&2
		return 1
	fi
	if ! before=$(config_link_identity "$link") || [[ ${before%%:*} != "$EUID" ]]; then
		printf 'ERROR: Cannot verify symlink ownership for current user: %s\n' "$link" >&2
		return 1
	fi
	if ! readlink "$link" || [[ ! -L $link ]] || ! after=$(config_link_identity "$link") || [[ $after != "$before" ]]; then
		printf 'ERROR: Symlink changed or became unreadable: %s\n' "$link" >&2
		return 1
	fi
}

config_verify_link() {
	local link="$1" target="$2" kind="$3" actual
	# Preserve trailing newlines so readlink's output is compared exactly.
	actual=$(config_read_owned_link "$link" && printf '.') || return 1
	if [[ $actual != "$target"$'\n.' ]]; then
		printf 'ERROR: Symlink does not point to %s: %s\n' "$target" "$link" >&2
		return 1
	fi
	config_require_target "$target" "$kind" || return 1
	if [[ ! $link -ef $target ]]; then
		printf 'ERROR: Symlink no longer resolves to its expected target: %s\n' "$link" >&2
		return 1
	fi
}

config_create_link() {
	local link="$1" target="$2" kind="$3"
	# Use symlink(2) via system Perl: unlike ln(1) on macOS, it cannot create
	# a link *inside* a directory that appeared at the destination.
	perl -e 'symlink($ARGV[0], $ARGV[1]) or die "Cannot create config symlink: $!\n"' -- "$target" "$link" || return 1
	config_verify_link "$link" "$target" "$kind"
}

config_sync_link() {
	local link="$1" target="$2" kind="$3" perms="${4:-}" backup_tag="${5:-backup}"
	local actual='' backup dry_run="${DRY_RUN:-0}"
	config_require_target "$target" "$kind" || return 1
	if [[ -L $link ]]; then
		actual=$(config_read_owned_link "$link" && printf '.') || return 1
	fi
	if [[ -n $perms && $dry_run == 0 ]]; then
		# Never chmod through the link, which could have been replaced.
		chmod "$perms" "$target" || return 1
	fi
	if [[ $actual == "$target"$'\n.' ]]; then
		config_verify_link "$link" "$target" "$kind" || return 1
		printf 'OK: %s symlink is intact\n' "$link"
		return 0
	fi
	if [[ -n $actual ]]; then
		if [[ $dry_run == 1 ]]; then
			printf '[DRY RUN] Would replace symlink: %s\n' "$link"
		else
			[[ $(config_read_owned_link "$link" && printf '.') == "$actual" ]] || return 1
			rm "$link" || return 1
		fi
	elif [[ -e $link ]]; then
		backup="${link}.${backup_tag}.$(date +%Y%m%d_%H%M%S)"
		if [[ -e $backup || -L $backup ]]; then
			printf 'ERROR: Refusing to overwrite backup: %s\n' "$backup" >&2
			return 1
		fi
		if [[ $dry_run == 1 ]]; then
			printf '[DRY RUN] Would back up %s to %s\n' "$link" "$backup"
		else
			mv -v "$link" "$backup" || return 1
		fi
	fi
	if [[ $dry_run == 1 ]]; then
		printf '[DRY RUN] Would create symlink: %s -> %s\n' "$link" "$target"
		return 0
	fi
	mkdir -p "${link%/*}" || return 1
	config_create_link "$link" "$target" "$kind" || return 1
	printf 'OK: Created %s -> %s\n' "$link" "$target"
}

config_prepare_ssh_dirs() {
	local dir
	for dir in "$HOME/.ssh" "$HOME/.ssh/control"; do
		if [[ -L $dir || (-e $dir && (! -d $dir || ! -O $dir)) ]]; then
			printf 'ERROR: Expected an owned SSH directory (not a symlink): %s\n' "$dir" >&2
			return 1
		fi
	done
	if [[ ${DRY_RUN:-0} == 0 ]]; then
		mkdir -p "$HOME/.ssh/control" && chmod 700 "$HOME/.ssh" "$HOME/.ssh/control"
	fi
}
