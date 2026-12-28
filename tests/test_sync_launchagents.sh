#!/usr/bin/env bash
# Verify the login updater never unloads itself during a bulk sync.
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
test_dir=$(mktemp -d)
trap 'find "$test_dir" -depth -delete' EXIT
export HOME="$test_dir/home" REPO_ROOT="$test_dir/repo"
export MOCK_LOADED="$test_dir/loaded" MOCK_CALLS="$test_dir/calls"
mock_bin="$test_dir/bin"
self=com.speedybee.sync-launchagents
other=com.speedybee.test-sync
dest="$HOME/Library/LaunchAgents"
sync="$repo_root/media-streaming/scripts/sync-launchagents.sh"
mkdir -p "$REPO_ROOT/media-streaming/launchd" "$REPO_ROOT/launch-agents" "$dest" "$mock_bin" "$MOCK_LOADED"

# Put the updater first so the test also verifies later agents get processed.
cp "$repo_root/launch-agents/$self.plist" "$REPO_ROOT/media-streaming/launchd/$self.plist"
cat >"$REPO_ROOT/launch-agents/$other.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<plist version="1.0"><dict><key>Label</key><string>$other</string></dict></plist>
EOF
printf 'previous updater\n' >"$dest/$self.plist"
printf 'previous other agent\n' >"$dest/$other.plist"
touch "$MOCK_LOADED/$self" "$MOCK_LOADED/$other"

cat >"$mock_bin/uname" <<'STUB'
#!/usr/bin/env bash
echo Darwin
STUB
cat >"$mock_bin/launchctl" <<'STUB'
#!/usr/bin/env bash
set -euo pipefail
printf 'launchctl %s\n' "$*" >>"$MOCK_CALLS"
case "$1" in
print) [[ -f "$MOCK_LOADED/${2##*/}" ]] ;;
list)
	for agent in "$MOCK_LOADED"/*; do
		[[ -f $agent ]] || continue
		printf '999999\t0\t%s\n' "${agent##*/}"
	done
	;;
bootout | remove)
	if [[ -f "$MOCK_LOADED/${2##*/}" ]]; then unlink "$MOCK_LOADED/${2##*/}"; fi
	;;
bootstrap)
	label=${3##*/}
	touch "$MOCK_LOADED/${label%.plist}"
	;;
enable) ;;
*) exit 1 ;;
esac
STUB
cat >"$mock_bin/plutil" <<'STUB'
#!/usr/bin/env bash
case "$1" in
-lint) exit 0 ;;
-extract) basename "${!#}" .plist ;;
-convert) cat "${!#}" ;;
*) exit 1 ;;
esac
STUB
cat >"$mock_bin/pgrep" <<'STUB'
#!/usr/bin/env bash
printf 'pgrep %s\n' "$*" >>"$MOCK_CALLS"
exit 1
STUB
cat >"$mock_bin/pkill" <<'STUB'
#!/usr/bin/env bash
printf 'pkill %s\n' "$*" >>"$MOCK_CALLS"
exit 1
STUB
cat >"$mock_bin/xattr" <<'STUB'
#!/usr/bin/env bash
exit 0
STUB
chmod +x "$mock_bin/"*
export PATH="$mock_bin:$PATH"

assert_deferred_self() {
	"$sync" "$@" >"$test_dir/output"
	if ! grep -Fxq 'previous updater' "$dest/$self.plist"; then
		echo 'Bulk sync updated its own running job' >&2
		exit 1
	fi
	grep -Fq 'reload from a terminal' "$test_dir/output"
	if grep -E "launchctl (bootout|remove|bootstrap).*${self}" "$MOCK_CALLS"; then
		echo 'Bulk sync attempted to unload or reload itself' >&2
		exit 1
	fi
	cmp "$REPO_ROOT/launch-agents/$other.plist" "$dest/$other.plist"
}
assert_deferred_self --prune
assert_deferred_self --force

# A separately requested foreground deployment can safely reload the updater.
: >"$MOCK_CALLS"
"$sync" "$self" >"$test_dir/output"
cmp "$REPO_ROOT/media-streaming/launchd/$self.plist" "$dest/$self.plist"
grep -Fq "bootout gui/$(id -u)/$self" "$MOCK_CALLS"
grep -Fq "bootstrap gui/$(id -u) $dest/$self.plist" "$MOCK_CALLS"
if grep -E '^(pgrep|pkill).*sync-launchagents\.sh' "$MOCK_CALLS"; then
	echo 'Foreground updater reload searched for its own process' >&2
	exit 1
fi

echo 'LaunchAgent self-update regression tests passed.'
