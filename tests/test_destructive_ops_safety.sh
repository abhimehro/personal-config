#!/usr/bin/env bash
#
# Safety gates for destructive automation: dry-run defaults, DRY_RUN honor,
# and network plan mode. Uses temp dirs; does not touch live system state.

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TEST_DIR=$(mktemp -d 2>/dev/null || mktemp -d -t 'test-destructive-ops')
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

echo "=== Testing destructive automation safety gates ==="

# ---- fix_drafts default dry-run ----
out=$(bash "$REPO_ROOT/fix_drafts.sh" owner/repo 99 2>&1 || true)
if [[ $out == *"[DRY RUN]"* && $out == *"Re-run with --yes"* ]]; then
	pass "fix_drafts.sh defaults to dry-run"
else
	fail "fix_drafts.sh dry-run default"
	echo "$out"
fi

# ---- execute_cleanup default dry-run ----
HOME_EXEC="$TEST_DIR/home_exec"
mkdir -p "$HOME_EXEC/Library/Caches/com.google.Chrome/Default/Cache"
echo junk >"$HOME_EXEC/Library/Caches/com.google.Chrome/Default/Cache/x"
out=$(HOME="$HOME_EXEC" bash "$REPO_ROOT/maintenance/bin/execute_cleanup.sh" 2>&1 || true)
if [[ $out == *"[DRY RUN]"* && -f $HOME_EXEC/Library/Caches/com.google.Chrome/Default/Cache/x ]]; then
	pass "execute_cleanup.sh defaults to dry-run and preserves files"
else
	fail "execute_cleanup.sh dry-run default"
	echo "$out"
fi

# ---- sync_all_configs --dry-run ----
HOME_SYNC="$TEST_DIR/home_sync"
mkdir -p "$HOME_SYNC"
out=$(HOME="$HOME_SYNC" REPO_ROOT="$REPO_ROOT" bash "$REPO_ROOT/scripts/sync_all_configs.sh" --dry-run 2>&1 || true)
if [[ $out == *"[DRY RUN]"* ]]; then
	pass "sync_all_configs.sh --dry-run previews"
else
	fail "sync_all_configs.sh --dry-run"
	echo "$out"
fi
# Must not have created a live fish symlink in the mock home from dry-run.
if [[ ! -e $HOME_SYNC/.config/fish ]]; then
	pass "sync_all_configs.sh --dry-run did not create ~/.config/fish"
else
	fail "sync_all_configs.sh --dry-run mutated ~/.config/fish"
fi

# ---- network-mode-manager plan (no live DNS) ----
out=$(bash "$REPO_ROOT/scripts/network-mode-manager.sh" --dry-run controld privacy doh 2>&1 || true)
if [[ $out == *"[DRY RUN / plan]"* && $out == *"CONTROL D"* ]]; then
	pass "network-mode-manager.sh --dry-run prints plan"
else
	fail "network-mode-manager.sh --dry-run plan"
	echo "$out"
fi

out=$(bash "$REPO_ROOT/scripts/network-mode-manager.sh" plan windscribe 2>&1 || true)
if [[ $out == *"[DRY RUN / plan]"* && $out == *"STANDALONE WINDSCRIBE"* ]]; then
	pass "network-mode-manager.sh plan windscribe"
else
	fail "network-mode-manager.sh plan windscribe"
	echo "$out"
fi

# ---- destructive_ops helper ----
# shellcheck source=maintenance/lib/destructive_ops.sh
source "$REPO_ROOT/maintenance/lib/destructive_ops.sh"
export DRY_RUN=1
TARGET="$TEST_DIR/rm_target"
mkdir -p "$TARGET"
echo keep >"$TARGET/file.txt"
destructive_rm_rf "$TARGET"
if [[ -f $TARGET/file.txt ]]; then
	pass "destructive_rm_rf respects DRY_RUN"
else
	fail "destructive_rm_rf deleted under DRY_RUN"
fi

echo ""
echo "=== Results: $PASS passed, $FAIL failed ==="
[[ $FAIL -eq 0 ]]
