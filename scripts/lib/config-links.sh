#!/usr/bin/env bash
# Config sync assumes the checkout and destination parent directories are
# trusted. These checks protect the managed leaf paths, not writable ancestors.
# On Darwin, serialize changes to the managed directory entries: moves are
# best-effort no-clobber checks, not atomic exclusion against concurrent writers.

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

config_created_link() {
	local action="$1" link="$2" target="$3" receipt="${4:-}"
	# symlink(2) never interprets a directory at the destination as a container.
	# Record the link itself immediately, not the referent. High-resolution ctime
	# helps distinguish a replacement even if the filesystem reuses its inode.
	perl -MFcntl=S_ISLNK -MTime::HiRes=lstat -e '
		sub link_identity {
			my @meta = lstat($_[0]);
			return unless @meta && S_ISLNK($meta[2]) && $meta[4] == $>;
			return join(":", @meta[4, 0, 1], sprintf("%.9f", $meta[10]));
		}
		sub link_receipt {
			my ($link, $target) = @_;
			my $before = link_identity($link);
			return unless defined($before);
			my $actual = readlink($link);
			return unless defined($actual) && $actual eq $target;
			my $after = link_identity($link);
			return unless defined($after) && $after eq $before;
			return $after;
		}
		my ($action, $link, $target, $receipt) = @ARGV;
		if ($action eq "create") {
			symlink($target, $link) or die "Cannot create config symlink: $!\n";
			my $created = link_receipt($link, $target);
			print $created if defined($created);
			exit 0;
		}
		my $current = link_receipt($link, $target);
		exit 1 unless defined($current) && $current eq $receipt;
		if ($action eq "remove") {
			unlink($link) or die "Cannot remove failed config symlink: $!\n";
		} elsif ($action ne "match") {
			die "Unknown config symlink action\n";
		}
	' -- "$action" "$link" "$target" "$receipt"
}

config_require_perl() {
	if ! command -v perl >/dev/null; then
		printf 'ERROR: Perl is required to create config symlinks.\n' >&2
		return 1
	fi
}

config_move_to_free_path() {
	local source="$1" destination="$2" identity dest_identity nested recovery_path='' move_failed=0
	# Refuse an observed competing entry (including a dangling symlink).
	# BSD mv cannot provide an atomic exclusive exact-path rename. A dangling
	# symlink appearing after the precheck can be replaced; matching the
	# destination identity afterward cannot prove that the name stayed free.
	# Report the actual recovery location if a directory races the move.
	identity=$(config_link_identity "$source") || return 1
	if [[ -e $destination || -L $destination ]]; then
		printf 'ERROR: Destination occupied: %s; original saved at %s\n' "$destination" "$source" >&2
		return 1
	fi
	if [[ $(uname -s) == Darwin ]]; then
		mv -nh "$source" "$destination" || move_failed=1
	else
		mv -nT "$source" "$destination" || move_failed=1
	fi
	dest_identity=$(config_link_identity "$destination" || true)
	if [[ $move_failed == 0 && $dest_identity == "$identity" && ! -e $source && ! -L $source ]]; then
		return 0
	fi
	if [[ $(config_link_identity "$source" || true) == "$identity" ]]; then
		recovery_path="$source"
	elif [[ $dest_identity == "$identity" ]]; then
		recovery_path="$destination"
	elif [[ -d $destination && ! -L $destination ]]; then
		nested="$destination/${source##*/}"
		if [[ $(config_link_identity "$nested" || true) == "$identity" ]]; then
			recovery_path="$nested"
		fi
	fi
	if [[ -n $recovery_path ]]; then
		printf 'ERROR: Move did not complete as requested; original saved at %s\n' "$recovery_path" >&2
	else
		printf 'ERROR: Original entry not located; inspect %s and %s before retrying\n' "$source" "$destination" >&2
	fi
	return 1
}

config_restore_link_backup() {
	local backup="$1" link="$2"
	config_move_to_free_path "$backup" "$link" || return 1
	printf 'Restored original config: %s\n' "$link" >&2
}

config_sync_link() {
	local link="$1" target="$2" kind="$3" perms="${4:-}" backup_tag="${5:-backup}"
	local verify_backup="${6:-}" expected_backup="${7:-}"
	local actual='' backup='' dry_run="${DRY_RUN:-0}" created
	config_require_target "$target" "$kind" || return 1
	if [[ -L $link ]]; then
		actual=$(config_read_owned_link "$link" && printf '.') || return 1
	fi
	if [[ $actual == "$target"$'\n.' ]]; then
		config_verify_link "$link" "$target" "$kind" || return 1
		if [[ -n $verify_backup ]]; then
			"$verify_backup" "$expected_backup" "$target" "$link" || return 1
		fi
		if [[ -n $perms && $dry_run == 0 ]]; then
			chmod "$perms" "$target" || return 1
		fi
		printf 'OK: %s symlink is intact\n' "$link"
		return 0
	fi
	if [[ $dry_run == 0 ]]; then
		config_require_perl || return 1
		mkdir -p "${link%/*}" || return 1
		# Never chmod through the link, which could have been replaced.
		if [[ -n $perms ]]; then
			chmod "$perms" "$target" || return 1
		fi
	fi
	if [[ -n $actual ]]; then
		if [[ $(config_read_owned_link "$link" && printf '.') != "$actual" ]]; then
			printf 'ERROR: Symlink changed during sync: %s\n' "$link" >&2
			return 1
		fi
	elif [[ -L $link ]]; then
		printf 'ERROR: Symlink appeared during sync: %s\n' "$link" >&2
		return 1
	fi
	if [[ -n $actual || -e $link ]]; then
		backup="${link}.${backup_tag}.$(date +%Y%m%d_%H%M%S)"
		if [[ $dry_run == 1 ]]; then
			printf '[DRY RUN] Would back up %s to %s\n' "$link" "$backup"
		elif config_move_to_free_path "$link" "$backup"; then
			printf 'OK: Backed up %s to %s\n' "$link" "$backup"
		else
			printf 'ERROR: Could not back up %s to %s without overwriting it\n' "$link" "$backup" >&2
			return 1
		fi
	fi
	if [[ $dry_run == 1 ]]; then
		printf '[DRY RUN] Would create symlink: %s -> %s\n' "$link" "$target"
		return 0
	fi
	if [[ -n $verify_backup ]]; then
		# A caller importing a local file can verify the actual displaced entry.
		# An editor save between its final check and our move must not be hidden.
		if [[ -z $backup ]]; then
			printf 'ERROR: No original config to verify before replacing %s\n' "$link" >&2
			return 1
		fi
		if ! "$verify_backup" "$expected_backup" "$target" "$backup"; then
			config_restore_link_backup "$backup" "$link" || true
			return 1
		fi
	fi
	if created=$(config_created_link create "$link" "$target"); then
		if config_verify_link "$link" "$target" "$kind"; then
			if config_created_link match "$link" "$target" "$created"; then
				printf 'OK: Created %s -> %s\n' "$link" "$target"
				return 0
			fi
			printf 'ERROR: Symlink changed after creation: %s\n' "$link" >&2
		fi
		# Verification can fail even after symlink(2) succeeds (e.g. the target
		# disappeared). Remove only our link, then let no-clobber restore run.
		config_created_link remove "$link" "$target" "$created" || true
	fi
	if [[ -n $backup ]]; then
		config_restore_link_backup "$backup" "$link" || true
	fi
	return 1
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
