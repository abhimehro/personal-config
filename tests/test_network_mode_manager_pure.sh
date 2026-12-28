#!/bin/bash
#
# Pure-function unit tests for network-mode-manager.sh
#
# These tests exercise check_reconcile_needed() and get_active_profile_name()
# without touching the network, real DNS, or the Control D daemon. They run
# entirely in a temporary directory and stub out any filesystem/env reads.

set -euo pipefail

TEST_DIR=$(mktemp -d)
trap 'rm -rf "$TEST_DIR"' EXIT

# Minimal stubs for functions the script sources or calls.
MOCK_BIN="$TEST_DIR/bin"
mkdir -p "$MOCK_BIN"
export PATH="$MOCK_BIN:$PATH"

cat >"$MOCK_BIN/sudo" <<'EOF'
#!/bin/bash
exec "$@"
EOF
chmod +x "$MOCK_BIN/sudo"

cat >"$MOCK_BIN/networksetup" <<'EOF'
#!/bin/bash
echo "MOCK_NETWORKSETUP: $*"
EOF
chmod +x "$MOCK_BIN/networksetup"

# Source the script under test in a way that loads only the pure functions.
# We source it with a dummy load_network_env and ensure_prereqs so it does not
# try to call real tools.
load_network_env() { :; }
ensure_not_root() { :; }
check_cmd() { :; }

# The script expects E_* variables for emoji output; provide safe defaults.
E_PRIVACY="🛡️"
E_BROWSING="🌐"
E_GAMING="🎮"
E_VPN="🔐"
E_INFO="ℹ️"

# Override the IPv6 manager path so it never runs.
IPV6_MANAGER="$MOCK_BIN/ipv6-manager.sh"
cat >"$IPV6_MANAGER" <<'EOF'
#!/bin/bash
echo "mock ipv6-manager: $*"
EOF
chmod +x "$IPV6_MANAGER"

# Source the script. This is safe because the functions we care about are pure
# and the entry-point guard prevents main() from running.
# shellcheck source=scripts/network-mode-manager.sh
source "./scripts/network-mode-manager.sh" >/dev/null 2>&1 || true

# Helper: assert a function returns 1 (false).
assert_false() {
	local name="$1"
	shift
	if "$@"; then
		echo "FAIL: $name expected false (non-zero), got true"
		return 1
	else
		echo "PASS: $name"
	fi
}

# Helper: assert a function returns 0 (true).
assert_true() {
	local name="$1"
	shift
	if "$@"; then
		echo "PASS: $name"
	else
		echo "FAIL: $name expected true (zero), got false"
		return 1
	fi
}

# Helper: assert string equality.
assert_eq() {
	local name="$1" expected="$2" actual="$3"
	if [[ $expected == "$actual" ]]; then
		echo "PASS: $name"
	else
		echo "FAIL: $name expected '$expected', got '$actual'"
		return 1
	fi
}

EXIT_CODE=0

# ---------------------------------------------------------------------------
# check_reconcile_needed tests
# ---------------------------------------------------------------------------

# VPN disconnected, ctrld running, IPv6 disabled, unknown mode => reconcile needed
assert_true "check_reconcile_needed: disconnected + ctrld + IPv6 disabled" \
	check_reconcile_needed "false" "true" "false" || EXIT_CODE=1

# VPN disconnected, ctrld running, IPv6 enabled => no reconcile
assert_false "check_reconcile_needed: disconnected + ctrld + IPv6 enabled" \
	check_reconcile_needed "false" "true" "true" || EXIT_CODE=1

# Intentional standalone doh-ipv4 (no VPN, IPv6 off) => no reconcile
assert_false "check_reconcile_needed: disconnected + ctrld + IPv6 disabled + doh-ipv4" \
	check_reconcile_needed "false" "true" "false" "doh-ipv4" || EXIT_CODE=1

# VPN connected, ctrld running, IPv6 disabled, doh-ipv4 => no reconcile
assert_false "check_reconcile_needed: connected + ctrld + IPv6 disabled + doh-ipv4" \
	check_reconcile_needed "true" "true" "false" "doh-ipv4" || EXIT_CODE=1

# VPN connected, ctrld running, IPv6 disabled, doh-ipv6 => reconcile needed
assert_true "check_reconcile_needed: connected + ctrld + IPv6 disabled + doh-ipv6" \
	check_reconcile_needed "true" "true" "false" "doh-ipv6" || EXIT_CODE=1

# VPN connected, ctrld running, IPv6 enabled, doh-ipv4 => reconcile needed
assert_true "check_reconcile_needed: connected + ctrld + IPv6 enabled + doh-ipv4" \
	check_reconcile_needed "true" "true" "true" "doh-ipv4" || EXIT_CODE=1

# VPN connected, ctrld running, IPv6 enabled, doh-ipv6 => no reconcile
assert_false "check_reconcile_needed: connected + ctrld + IPv6 enabled + doh-ipv6" \
	check_reconcile_needed "true" "true" "true" "doh-ipv6" || EXIT_CODE=1

# VPN connected, ctrld running, IPv6 disabled (legacy 3-arg) => no reconcile
assert_false "check_reconcile_needed: connected + ctrld + IPv6 disabled (legacy)" \
	check_reconcile_needed "true" "true" "false" || EXIT_CODE=1

# ctrld stopped, DNS localhost => reconcile needed.
# We stub system_dns_has_localhost by mocking networksetup to return 127.0.0.1.
cat >"$MOCK_BIN/networksetup" <<'EOF'
#!/bin/bash
if [[ "$1" == "-getdnsservers" ]]; then
	echo "127.0.0.1"
fi
EOF
chmod +x "$MOCK_BIN/networksetup"
assert_true "check_reconcile_needed: ctrld stopped + DNS localhost" \
	check_reconcile_needed "false" "false" "true" || EXIT_CODE=1

# ctrld stopped, DNS not localhost => no reconcile.
cat >"$MOCK_BIN/networksetup" <<'EOF'
#!/bin/bash
if [[ "$1" == "-getdnsservers" ]]; then
	echo "There aren't any DNS Servers set on $2."
fi
EOF
chmod +x "$MOCK_BIN/networksetup"
assert_false "check_reconcile_needed: ctrld stopped + DNS DHCP" \
	check_reconcile_needed "false" "false" "true" || EXIT_CODE=1

# ---------------------------------------------------------------------------
# resolve_network_profile_mode tests (from network-core.sh)
# ---------------------------------------------------------------------------
assert_eq "resolve_network_profile_mode: doh+disable => doh-ipv4" \
	"doh-ipv4" "$(resolve_network_profile_mode doh disable)" || EXIT_CODE=1
assert_eq "resolve_network_profile_mode: doh+enable => doh-ipv6" \
	"doh-ipv6" "$(resolve_network_profile_mode doh enable)" || EXIT_CODE=1
assert_eq "resolve_network_profile_mode: doh3+enable => doh3-ipv6" \
	"doh3-ipv6" "$(resolve_network_profile_mode doh3 enable)" || EXIT_CODE=1
assert_eq "resolve_network_profile_mode: doh3+disable => doh3-ipv6 (DoH3 keeps IPv6 mode label)" \
	"doh3-ipv6" "$(resolve_network_profile_mode doh3 disable)" || EXIT_CODE=1

# ---------------------------------------------------------------------------
# vpn_supports_ipv6 override tests
# ---------------------------------------------------------------------------
WINDSCRIBE_IPV6=1
assert_true "vpn_supports_ipv6: WINDSCRIBE_IPV6=1 forces true" vpn_supports_ipv6 || EXIT_CODE=1
WINDSCRIBE_IPV6=0
assert_false "vpn_supports_ipv6: WINDSCRIBE_IPV6=0 forces false" vpn_supports_ipv6 || EXIT_CODE=1
unset WINDSCRIBE_IPV6

# ---------------------------------------------------------------------------
# Dry-run IPv6 policy must match live windscribe+profile resolution (#2862 P1)
# ---------------------------------------------------------------------------
is_vpn_connected() { return 1; }
unset WINDSCRIBE_IPV6
assert_eq "combined ipv6 policy: disconnected + unset => disable" \
	"disable" "$(resolve_windscribe_combined_ipv6_policy)" || EXIT_CODE=1
assert_eq "effective ipv6: policy=disable => disable" \
	"disable" "$(resolve_effective_ipv6_policy disable)" || EXIT_CODE=1

is_vpn_connected() { return 0; }
# Connected + WINDSCRIBE_IPV6 unset => auto; capable override forces enable.
WINDSCRIBE_IPV6=1
assert_eq "combined ipv6 policy: connected + WINDSCRIBE_IPV6=1 => auto" \
	"auto" "$(resolve_windscribe_combined_ipv6_policy)" || EXIT_CODE=1
assert_eq "effective ipv6: auto + WINDSCRIBE_IPV6=1 => enable" \
	"enable" "$(resolve_effective_ipv6_policy auto)" || EXIT_CODE=1

# Preview output must advertise enable (not disable) when VPN is up + capable.
PLAN_OUT="$(print_mode_plan windscribe privacy)"
if printf '%s\n' "$PLAN_OUT" | grep -Eq 'IPv6:    enable \(policy=auto(, source=[^)]+)?\)'; then
	echo "PASS: print_mode_plan windscribe privacy shows enable when VPN capable"
else
	echo "FAIL: print_mode_plan windscribe privacy mismatched IPv6 preview"
	printf '%s\n' "$PLAN_OUT"
	EXIT_CODE=1
fi
unset WINDSCRIBE_IPV6

# Invalid profile/protocol must fail the plan path (no successful preview).
# Run in a subshell: error() exits the process.
if (print_mode_plan windscribe privcy) >/dev/null 2>&1; then
	echo "FAIL: print_mode_plan accepted invalid profile privcy"
	EXIT_CODE=1
else
	echo "PASS: print_mode_plan rejects invalid profile"
fi
if (print_mode_plan controld privacy foo) >/dev/null 2>&1; then
	echo "FAIL: print_mode_plan accepted invalid protocol foo"
	EXIT_CODE=1
else
	echo "PASS: print_mode_plan rejects invalid protocol"
fi

# Readable controld.env CONTROLD_IPV6 without process env.
CONTROLD_DIR="$TEST_DIR/controld_peek"
mkdir -p "$CONTROLD_DIR"
printf 'CONTROLD_IPV6=enable\n' >"$CONTROLD_DIR/controld.env"
unset CONTROLD_IPV6 || true
PLAN_CD="$(print_mode_plan controld privacy doh)"
if printf '%s\n' "$PLAN_CD" | grep -q 'IPv6:     enable (source=controld.env)'; then
	echo "PASS: print_mode_plan reads CONTROLD_IPV6 from controld.env"
else
	echo "FAIL: print_mode_plan missed controld.env IPv6"
	printf '%s\n' "$PLAN_CD"
	EXIT_CODE=1
fi

# Process CONTROLD_IPV6=disable must lose to readable file enable (live source order).
CONTROLD_IPV6=disable
PLAN_CD2="$(print_mode_plan controld privacy doh)"
if printf '%s\n' "$PLAN_CD2" | grep -q 'IPv6:     enable (source=controld.env)'; then
	echo "PASS: print_mode_plan file CONTROLD_IPV6 overrides process disable"
else
	echo "FAIL: print_mode_plan process env incorrectly beat controld.env"
	printf '%s\n' "$PLAN_CD2"
	EXIT_CODE=1
fi
unset CONTROLD_IPV6 || true

# File WINDSCRIBE_IPV6 must influence windscribe plan when process unset.
printf 'WINDSCRIBE_IPV6=1\n' >"$CONTROLD_DIR/controld.env"
unset WINDSCRIBE_IPV6 || true
is_vpn_connected() { return 1; }
vpn_supports_ipv6() {
	case "${WINDSCRIBE_IPV6-}" in
	1 | true | TRUE | yes | YES | on | ON) return 0 ;;
	*) return 1 ;;
	esac
}
PLAN_WS="$(print_mode_plan windscribe privacy)"
if printf '%s\n' "$PLAN_WS" | grep -Eq 'IPv6:    enable \(policy=auto, source=controld.env\)'; then
	echo "PASS: print_mode_plan reads WINDSCRIBE_IPV6 from controld.env"
else
	echo "FAIL: print_mode_plan missed file WINDSCRIBE_IPV6"
	printf '%s\n' "$PLAN_WS"
	EXIT_CODE=1
fi
unset WINDSCRIBE_IPV6 || true

# Restore default VPN probe for later tests (disconnected).
is_vpn_connected() { return 1; }

# ---------------------------------------------------------------------------
# get_active_profile_name tests
# ---------------------------------------------------------------------------

# Stub /etc/controld with a temporary directory.
CONTROLD_DIR="$TEST_DIR/controld"
mkdir -p "$CONTROLD_DIR/profiles"

# Case 1: active_profile file exists and names a profile.
cat >"$CONTROLD_DIR/active_profile" <<'EOF'
PROFILE_NAME=privacy
PROFILE_ID=testprivacyid
PROTOCOL=doh3
LISTENER_IP=127.0.0.1
EOF
assert_eq "get_active_profile_name: from active_profile" \
	"Privacy" "$(get_active_profile_name)" || EXIT_CODE=1

# Case 2: active_profile missing, symlink points to ctrld.browsing.toml.
rm -f "$CONTROLD_DIR/active_profile"
ln -sf "$CONTROLD_DIR/profiles/ctrld.browsing.toml" "$CONTROLD_DIR/ctrld.toml"
assert_eq "get_active_profile_name: from symlink" \
	"Browsing" "$(get_active_profile_name)" || EXIT_CODE=1

# Case 3: active_profile missing, symlink points to fallback config.
ln -sf "$CONTROLD_DIR/profiles/ctrld.gaming.fallback.toml" "$CONTROLD_DIR/ctrld.toml"
assert_eq "get_active_profile_name: from fallback symlink" \
	"Gaming" "$(get_active_profile_name)" || EXIT_CODE=1

# Case 4: nothing useful present => Unknown.
rm -f "$CONTROLD_DIR/active_profile" "$CONTROLD_DIR/ctrld.toml"
assert_eq "get_active_profile_name: unknown state" \
	"Unknown" "$(get_active_profile_name)" || EXIT_CODE=1

# Case 5: active_profile file exists but is empty; symlink should win.
cat >"$CONTROLD_DIR/active_profile" <<'EOF'
EOF
ln -sf "$CONTROLD_DIR/profiles/ctrld.privacy.toml" "$CONTROLD_DIR/ctrld.toml"
assert_eq "get_active_profile_name: empty active_profile falls back to symlink" \
	"Privacy" "$(get_active_profile_name)" || EXIT_CODE=1

exit $EXIT_CODE
