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

# ---- fix_drafts: --dry-run --yes must stay preview (never live) ----
out=$(bash "$REPO_ROOT/fix_drafts.sh" --dry-run --yes owner/repo 99 2>&1 || true)
if [[ $out == *"[DRY RUN]"* && $out != *"Marking owner/repo#99 ready"* ]]; then
	pass "fix_drafts.sh --dry-run --yes stays preview"
else
	fail "fix_drafts.sh --dry-run --yes escaped to live path"
	echo "$out"
fi
out=$(bash "$REPO_ROOT/fix_drafts.sh" --yes --dry-run owner/repo 99 2>&1 || true)
if [[ $out == *"[DRY RUN]"* ]]; then
	pass "fix_drafts.sh --yes --dry-run still preview (order-independent)"
else
	fail "fix_drafts.sh --yes --dry-run order broke preview"
	echo "$out"
fi

# ---- close_prs: --dry-run --yes stays preview ----
out=$(bash "$REPO_ROOT/close_prs.sh" --dry-run --yes 2>&1 || true)
if [[ $out == *"[DRY RUN]"* && $out == *"Would close"* ]]; then
	pass "close_prs.sh --dry-run --yes stays preview"
else
	fail "close_prs.sh --dry-run --yes"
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

# ---- execute_cleanup: paths with spaces must not abort dry-run preview ----
TMP_SPACE="$TEST_DIR/tmp space"
mkdir -p "$TMP_SPACE"
touch "$TMP_SPACE/old cache"
# Age the file so -mtime +0 matches (touch -t may not work on all FS; use find friendly age).
touch -d '2 days ago' "$TMP_SPACE/old cache" 2>/dev/null || touch -t 202001010000 "$TMP_SPACE/old cache" 2>/dev/null || true
out=$(HOME="$HOME_EXEC" TMPDIR="$TMP_SPACE" bash "$REPO_ROOT/maintenance/bin/execute_cleanup.sh" --dry-run 2>&1 || true)
rc=0
HOME="$HOME_EXEC" TMPDIR="$TMP_SPACE" bash "$REPO_ROOT/maintenance/bin/execute_cleanup.sh" --dry-run >/dev/null 2>&1 || rc=$?
if [[ $rc -eq 0 && -f $TMP_SPACE/old\ cache ]]; then
	pass "execute_cleanup.sh dry-run handles spaced temp paths"
else
	fail "execute_cleanup.sh dry-run failed on spaced temp paths (rc=$rc)"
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

# Trailing preview flag must not apply live.
out=$(bash "$REPO_ROOT/scripts/network-mode-manager.sh" windscribe privacy --dry-run 2>&1 || true)
if [[ $out == *"[DRY RUN / plan]"* && $out == *"WINDSCRIBE + CONTROL D"* ]]; then
	pass "trailing --dry-run windscribe privacy stays preview"
else
	fail "trailing --dry-run windscribe privacy escaped preview"
	echo "$out"
fi
out=$(bash "$REPO_ROOT/scripts/network-mode-manager.sh" reconcile privacy --dry-run 2>&1 || true)
if [[ $out == *"[DRY RUN / plan]"* && $out == *"reconcile_network_state"* ]]; then
	pass "trailing --dry-run reconcile privacy stays preview"
else
	fail "trailing --dry-run reconcile privacy escaped preview"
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

# Truthy aliases must not fall through to live deletes.
for truthy in true TRUE yes YES on ON; do
	TARGET2="$TEST_DIR/rm_truthy_$truthy"
	mkdir -p "$TARGET2"
	echo keep >"$TARGET2/file.txt"
	DRY_RUN="$truthy"
	if destructive_is_dry_run && destructive_rm_rf "$TARGET2" && [[ -f $TARGET2/file.txt ]]; then
		pass "DRY_RUN=$truthy treated as dry-run"
	else
		fail "DRY_RUN=$truthy not honored as dry-run"
	fi
done

# Ambiguous DRY_RUN must abort (never live).
TARGET3="$TEST_DIR/rm_ambiguous"
mkdir -p "$TARGET3"
echo keep >"$TARGET3/file.txt"
if DRY_RUN=maybe bash -c '
	source "'"$REPO_ROOT"'/maintenance/lib/destructive_ops.sh"
	destructive_is_dry_run
	destructive_rm_rf "'"$TARGET3"'"
' 2>"$TEST_DIR/ambiguous.err"; then
	fail "ambiguous DRY_RUN=maybe did not abort"
else
	if [[ -f $TARGET3/file.txt ]]; then
		pass "ambiguous DRY_RUN=maybe aborts without deleting"
	else
		fail "ambiguous DRY_RUN=maybe deleted before abort"
	fi
fi

# ---- network plan validates profile/protocol ----
if bash "$REPO_ROOT/scripts/network-mode-manager.sh" plan windscribe privcy >/dev/null 2>"$TEST_DIR/bad_profile.err"; then
	fail "plan windscribe privcy should reject invalid profile"
else
	pass "plan windscribe privcy rejects invalid profile"
fi
if bash "$REPO_ROOT/scripts/network-mode-manager.sh" plan controld privacy foo >/dev/null 2>"$TEST_DIR/bad_proto.err"; then
	fail "plan controld privacy foo should reject invalid protocol"
else
	pass "plan controld privacy foo rejects invalid protocol"
fi

# Readable controld.env CONTROLD_IPV6 must influence plan without sourcing.
CONTROLD_DIR="$TEST_DIR/controld_env"
mkdir -p "$CONTROLD_DIR"
printf 'CONTROLD_IPV6=enable\n' >"$CONTROLD_DIR/controld.env"
unset CONTROLD_IPV6 || true
out=$(CONTROLD_DIR="$CONTROLD_DIR" bash "$REPO_ROOT/scripts/network-mode-manager.sh" plan controld privacy doh 2>&1 || true)
if [[ $out == *"IPv6:     enable (source=controld.env)"* ]]; then
	pass "plan controld doh reads CONTROLD_IPV6 from controld.env"
else
	fail "plan controld doh missed controld.env CONTROLD_IPV6"
	echo "$out"
fi

# File enable must beat process disable (same as load_network_env source order).
out=$(CONTROLD_DIR="$CONTROLD_DIR" CONTROLD_IPV6=disable bash "$REPO_ROOT/scripts/network-mode-manager.sh" plan controld privacy doh 2>&1 || true)
if [[ $out == *"IPv6:     enable (source=controld.env)"* ]]; then
	pass "plan controld doh file overrides process CONTROLD_IPV6"
else
	fail "plan controld doh process incorrectly beat file"
	echo "$out"
fi

# Ambiguous DRY_RUN=01 must abort (never live).
if DRY_RUN=01 bash -c '
	source "'"$REPO_ROOT"'/maintenance/lib/destructive_ops.sh"
	destructive_is_dry_run
' 2>/dev/null; then
	fail "ambiguous DRY_RUN=01 did not abort"
else
	pass "ambiguous DRY_RUN=01 aborts"
fi

echo ""
echo "=== Results: $PASS passed, $FAIL failed ==="
[[ $FAIL -eq 0 ]]
