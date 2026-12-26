#!/usr/bin/env bash
# validate-jellyfin.sh — prove Jellyfin is up and can see CloudMedia content
#
# Exit codes:
#   0 = healthy enough for LAN use (HTTP up + mount readable + optional API items)
#   1 = hard failure (no HTTP / mount empty)
#   2 = soft: server up but wizard/auth not finished (expected pre-HITL)
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
export PYTHONPATH="$REPO_ROOT${PYTHONPATH:+:$PYTHONPATH}"

# Prefer repo venv python (has requests for lib.safe_http); Homebrew python
# lacks it and previously shadowed the venv, breaking the SSRF check silently.
_VENV_BIN="$REPO_ROOT/.venv/bin"
if [ -x "$_VENV_BIN/python3" ]; then
	export PATH="$_VENV_BIN:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:$PATH"
else
	export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:$PATH"
fi

BASE_URL="${JELLYFIN_URL:-http://127.0.0.1:8096}"
MOUNT_POINT="${JELLYFIN_MEDIA_ROOT:-$HOME/CloudMedia/mounted}"
API_KEY="${JELLYFIN_API_KEY-}" # optional; never commit real keys
TMP_BODY="$(mktemp)"
TMP_INFO="$(mktemp)"
trap 'rm -f "$TMP_BODY" "$TMP_INFO"' EXIT

pass=0
fail=0
soft=0

ok() {
	echo "✅ $*"
	pass=$((pass + 1))
}
bad() {
	echo "❌ $*"
	fail=$((fail + 1))
}
warn() {
	echo "⚠️  $*"
	soft=$((soft + 1))
}

echo "=== Jellyfin validation ==="
echo "URL:   $BASE_URL"
echo "Mount: $MOUNT_POINT"
echo

# SSRF guard: validate JELLYFIN_URL before any curl sends credentials to it.
host="$(python3 -c "import urllib.parse, sys; print(urllib.parse.urlsplit(sys.argv[1]).hostname or '')" "$BASE_URL")"
is_loopback=0
case "$host" in
127.0.0.1 | localhost | ::1) is_loopback=1 ;;
esac

ssrf_args=("--check-url" "$BASE_URL")
if [[ $is_loopback -eq 1 ]]; then
	ssrf_args+=("--allow-loopback")
fi
if [[ -n ${JELLYFIN_ALLOWED_HOSTS-} ]]; then
	ssrf_args+=("--allowed-hosts" "$JELLYFIN_ALLOWED_HOSTS")
	ssrf_args+=("--allow-private" "--allow-link-local" "--allow-cgnat")
fi
if [[ $is_loopback -eq 0 && ${JELLYFIN_ALLOW_INSECURE:-0} != "1" ]]; then
	ssrf_args+=("--require-https")
fi
if ! python3 -m lib.safe_http "${ssrf_args[@]}" >/dev/null 2>&1; then
	bad "JELLYFIN_URL failed SSRF validation (host=$host; check JELLYFIN_ALLOWED_HOSTS / JELLYFIN_ALLOW_INSECURE)"
	echo "Summary: pass=$pass soft=$soft fail=$fail"
	exit 1
fi
ok "JELLYFIN_URL passed SSRF validation"

# 1) Mount readable
if [[ -d $MOUNT_POINT ]] && [[ -n "$(find "$MOUNT_POINT" -mindepth 1 -maxdepth 1 -print -quit 2>/dev/null || true)" ]]; then
	ok "CloudMedia mount has entries"
	find "$MOUNT_POINT" -mindepth 1 -maxdepth 1 -print 2>/dev/null | head -20 | sed 's/^/    /'
else
	bad "CloudMedia mount empty or missing — Jellyfin cannot see library files"
fi

# Sample media file existence (non-destructive)
sample_file="$(find "$MOUNT_POINT" \( -name '*.mkv' -o -name '*.mp4' -o -name '*.m4v' \) 2>/dev/null | head -1 || true)"
if [[ -n $sample_file ]]; then
	ok "Sample media file visible: $sample_file"
	# Read first 1KB to confirm fuse-t serves bytes (not just dir listing)
	if dd if="$sample_file" of=/dev/null bs=1024 count=1 2>/dev/null; then
		ok "Sample file readable via fuse-t (1KB probe)"
	else
		bad "Sample file listed but not readable — mount/VFS issue"
	fi
else
	warn "No mkv/mp4 under mount (depth-limited find) — check remote or path names"
fi

# 2) HTTP health / startup
http_code="$(curl -sS -o "$TMP_BODY" -w '%{http_code}' --connect-timeout 5 --max-time 5 --proto '=http,https' --max-redirs 0 "$BASE_URL/health" 2>/dev/null || echo '000')"
if [[ $http_code == 200 ]]; then
	ok "GET /health → 200"
elif [[ $http_code == 000 ]]; then
	http_code="$(curl -sS -o "$TMP_BODY" -w '%{http_code}' --connect-timeout 5 --max-time 5 --proto '=http,https' --max-redirs 0 "$BASE_URL/" 2>/dev/null || echo '000')"
	if [[ $http_code == 2* || $http_code == 3* ]]; then
		warn "Server responds on / (HTTP $http_code) but /health not ready — finish wizard?"
	else
		bad "Jellyfin not reachable at $BASE_URL (HTTP $http_code)"
	fi
else
	warn "GET /health → HTTP $http_code"
fi

# 3) Public system info (no auth)
if curl -fsS --connect-timeout 5 --max-time 5 --proto '=http,https' --max-redirs 0 "$BASE_URL/System/Info/Public" -o "$TMP_INFO" 2>/dev/null; then
	ok "System/Info/Public reachable"
	if command -v python3 >/dev/null 2>&1; then
		set +e
		python3 - "$TMP_INFO" <<'PY'
import json, sys
with open(sys.argv[1]) as f:
    d = json.load(f)
print(
    f"    ServerName={d.get('ServerName')} Version={d.get('Version')} "
    f"StartupWizardCompleted={d.get('StartupWizardCompleted')}"
)
sys.exit(3 if d.get("StartupWizardCompleted") is False else 0)
PY
		wiz_ec=$?
		set -e
		if [[ $wiz_ec -eq 3 ]]; then
			warn "Startup wizard not completed — HITL admin setup required"
		fi
	fi
else
	warn "System/Info/Public unavailable (server down or not installed yet)"
fi

# 4) Optional authenticated Items count
if [[ -n $API_KEY ]]; then
	# SECURITY: Read the header from stdin, not argv. Reject header injection.
	if [[ $API_KEY == *[[:cntrl:]]* ]]; then
		bad "Invalid Jellyfin API key"
		exit 1
	fi
	items_json="$(printf 'Authorization: MediaBrowser Token=%s\n' "$API_KEY" |
		curl --disable -fsS --connect-timeout 5 --max-time 15 --proto '=http,https' --max-redirs 0 \
			-H @- "$BASE_URL/Items?Recursive=true&IncludeItemTypes=Movie,Episode&Limit=5" 2>/dev/null || true)"
	if [[ -n $items_json ]] && echo "$items_json" | grep -q '"Items"'; then
		ok "Authenticated Items query returned payload"
		if command -v python3 >/dev/null 2>&1; then
			printf '%s' "$items_json" | python3 -c '
import json, sys
d = json.load(sys.stdin)
names = [i.get("Name") for i in d.get("Items", [])[:3]]
print("    TotalRecordCount=%s sample=%s" % (d.get("TotalRecordCount"), names))
'
		fi
	else
		bad "API key set but Items query failed"
	fi
else
	warn "JELLYFIN_API_KEY unset — skip library item count (set after wizard for full proof)"
fi

echo
echo "Summary: pass=$pass soft=$soft fail=$fail"
if [[ $fail -gt 0 ]]; then
	exit 1
fi
if [[ $soft -gt 0 ]]; then
	exit 2
fi
exit 0
