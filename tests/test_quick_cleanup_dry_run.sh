#!/usr/bin/env bash
#
# Regression: quick_cleanup.sh DRY_RUN=1 must not mutate Tide / Wallper /
# Raycast / Click / Siri paths (Sinatra P1 on #2862).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SCRIPT="$REPO_ROOT/maintenance/bin/quick_cleanup.sh"

TEST_DIR=$(mktemp -d 2>/dev/null || mktemp -d -t 'test-quick-cleanup-dry-run')
trap 'rm -rf "$TEST_DIR"' EXIT

PASS=0
FAIL=0

pass() {
	echo "PASS: $1"
	PASS=$((PASS + 1))
}
fail() {
	echo "FAIL: $1"
	FAIL=$((FAIL + 1))
}

MOCK_BIN="$TEST_DIR/mock_bin"
mkdir -p "$MOCK_BIN"

# Avoid host Click / Siri daemons blocking cleanup branches.
cat >"$MOCK_BIN/pgrep" <<'MOCK'
#!/bin/bash
exit 1
MOCK
chmod +x "$MOCK_BIN/pgrep"

# fd stub: report stale maps exist, but never delete (live path uses -x rm).
cat >"$MOCK_BIN/fd" <<'MOCK'
#!/bin/bash
# --max-results 1 probes: pretend a match exists.
for arg in "$@"; do
	if [[ $arg == "--max-results" ]]; then
		exit 0
	fi
done
# Execution form (-x rm): record and refuse to delete under this stub.
printf 'fd %s\n' "$*" >>"${FD_LOG:-/dev/null}"
exit 0
MOCK
chmod +x "$MOCK_BIN/fd"

# Suppress desktop notifications in CI.
cat >"$MOCK_BIN/terminal-notifier" <<'MOCK'
#!/bin/bash
exit 0
MOCK
chmod +x "$MOCK_BIN/terminal-notifier"
cat >"$MOCK_BIN/osascript" <<'MOCK'
#!/bin/bash
exit 0
MOCK
chmod +x "$MOCK_BIN/osascript"

HOME_DIR="$TEST_DIR/home"
mkdir -p "$HOME_DIR/Library/Logs/maintenance"
mkdir -p "$HOME_DIR/Library/Caches"
mkdir -p "$HOME_DIR/.config/fish"
mkdir -p "$HOME_DIR/Library/Application Support/Wallper/LockScreenCache"
mkdir -p "$HOME_DIR/.config/raycast/extensions/ext-a"
mkdir -p "$HOME_DIR/Library/Containers/JackBogdan.Click/Data/Library/WebKit/ContentRuleLists"
mkdir -p "$HOME_DIR/Library/Group Containers/group.com.apple.SiriTTS/BNNSModels/set-a"

# Orphan Tide entry (PID 1 is reused carefully — use a very high dead PID).
DEAD_PID=987654321
FISH_VARS="$HOME_DIR/.config/fish/fish_variables"
cat >"$FISH_VARS" <<EOF
SETUVAR tide_prompt_bg_color:\x1d44475a
SETUVAR _tide_prompt_${DEAD_PID}:\x1dfake-orphan-prompt
SETUVAR fisher_plugins:\x1djorgebucaran/fisher
EOF
FISH_BEFORE=$(wc -c <"$FISH_VARS" | tr -d ' ')

# Wallper: more files than keep-count.
for i in 1 2 3 4 5 6 7; do
	echo "render-$i" >"$HOME_DIR/Library/Application Support/Wallper/LockScreenCache/r$i.jpg"
done
WALLPER_KEEP=5
WALLPER_BEFORE=$(find "$HOME_DIR/Library/Application Support/Wallper/LockScreenCache" -type f | wc -l | tr -d ' ')

# Raycast source map marker (age not required for dry-run gate — we assert no rm).
MAP_FILE="$HOME_DIR/.config/raycast/extensions/ext-a/command.js.map"
echo '{"version":3}' >"$MAP_FILE"

# Click orphan hashed rule list (no -<name> suffix).
CLICK_ORPHAN="$HOME_DIR/Library/Containers/JackBogdan.Click/Data/Library/WebKit/ContentRuleLists/ContentRuleListABCDEF"
echo orphan >"$CLICK_ORPHAN"
CLICK_LIVE="$HOME_DIR/Library/Containers/JackBogdan.Click/Data/Library/WebKit/ContentRuleLists/ContentRuleList-adblock"
echo live >"$CLICK_LIVE"

# Siri TTS two generations in one family.
echo old >"$HOME_DIR/Library/Group Containers/group.com.apple.SiriTTS/BNNSModels/set-a/anetec_11111111-1111-1111-1111-111111111111.bin"
echo new >"$HOME_DIR/Library/Group Containers/group.com.apple.SiriTTS/BNNSModels/set-a/anetec_22222222-2222-2222-2222-222222222222.bin"

FD_LOG="$TEST_DIR/fd.log"
: >"$FD_LOG"

echo "=== Testing quick_cleanup.sh DRY_RUN no-mutate contract ==="

if PATH="$MOCK_BIN:$PATH" HOME="$HOME_DIR" DRY_RUN=0 WALLPER_CACHE_KEEP_COUNT="$WALLPER_KEEP" \
	FD_LOG="$FD_LOG" \
	bash "$SCRIPT" --dry-run >"$TEST_DIR/run.log" 2>&1; then
	pass "DRY_RUN exited 0"
else
	fail "DRY_RUN exited non-zero"
	cat "$TEST_DIR/run.log"
fi

FISH_AFTER=$(wc -c <"$FISH_VARS" | tr -d ' ')
if [[ $FISH_AFTER -eq $FISH_BEFORE ]] && grep -q "_tide_prompt_${DEAD_PID}" "$FISH_VARS"; then
	pass "DRY_RUN left fish_variables / Tide orphans intact"
else
	fail "DRY_RUN mutated fish_variables (before=$FISH_BEFORE after=$FISH_AFTER)"
fi

WALLPER_AFTER=$(find "$HOME_DIR/Library/Application Support/Wallper/LockScreenCache" -type f | wc -l | tr -d ' ')
if [[ $WALLPER_AFTER -eq $WALLPER_BEFORE ]]; then
	pass "DRY_RUN left Wallper cache files intact"
else
	fail "DRY_RUN deleted Wallper files (before=$WALLPER_BEFORE after=$WALLPER_AFTER)"
fi

if [[ -f $MAP_FILE ]]; then
	pass "DRY_RUN left Raycast source map intact"
else
	fail "DRY_RUN deleted Raycast source map"
fi

if [[ -f $CLICK_ORPHAN && -f $CLICK_LIVE ]]; then
	pass "DRY_RUN left Click ContentRuleLists intact"
else
	fail "DRY_RUN deleted Click ContentRuleLists"
fi

SIRI_COUNT=$(find "$HOME_DIR/Library/Group Containers/group.com.apple.SiriTTS/BNNSModels" -type f | wc -l | tr -d ' ')
if [[ $SIRI_COUNT -eq 2 ]]; then
	pass "DRY_RUN left Siri TTS model generations intact"
else
	fail "DRY_RUN deleted Siri TTS models (count=$SIRI_COUNT)"
fi

if [[ -e "$HOME_DIR/Library/Logs/maintenance/quick_cleanup.log" ]]; then
	fail "preview created a persistent log"
fi
LOG="$TEST_DIR/run.log"
for needle in \
	'\[DRY RUN\] Would reap' \
	'\[DRY RUN\] Would trim Wallper' \
	'\[DRY RUN\] Would strip Raycast' \
	'\[DRY RUN\] Would clean orphaned Click' \
	'\[DRY RUN\] Would clean superseded Siri'; do
	if grep -Eq "$needle" "$LOG" 2>/dev/null; then
		pass "logged preview: $needle"
	else
		fail "missing preview log: $needle"
	fi
done

echo ""
echo "=== Results: $PASS passed, $FAIL failed ==="
[[ $FAIL -eq 0 ]]
