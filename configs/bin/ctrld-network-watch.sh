#!/bin/bash
# Watches for network interface state changes and validates ctrld health
# on every transition. Falls back to DHCP DNS if ctrld is unresponsive.
# Dynamically detects available network interfaces.
#
# REQUIREMENT: Passwordless sudo must be configured for the following commands:
#   - networksetup -setdnsservers *
#   - dscacheutil -flushcache
#   - killall -HUP mDNSResponder
#   - ctrld service restart
#
# To configure, add to /etc/sudoers (use visudo):
#   username ALL=(ALL) NOPASSWD: /usr/sbin/networksetup,/usr/bin/dscacheutil,/usr/bin/killall,/usr/local/bin/ctrld
#
# NOTE: `scutil --watch` is NOT a valid flag (macOS prints usage and exits).
# Use `scutil -w` on Global/IPv4 keys. KeepAlive on the LaunchAgent previously
# crash-looped this script ~1300 times because of the bad flag.
set -euo pipefail

LOG="${HOME:?HOME is required}/Public/Scripts/controld_monitor.log"
mkdir -p "$(dirname "$LOG")" 2>/dev/null || true

# Function to get all active network services dynamically
# Uses the same pattern as scripts/lib/network-utils.sh
get_network_services() {
	# grep exits 1 when every service line is the asterisk header. That is "none", not a crash.
	networksetup -listallnetworkservices 2>/dev/null | grep -v "^An asterisk" || true
}

# Function to set DNS servers for all active interfaces
set_dns_all_interfaces() {
	local dns_value="${1:?dns value is required}"
	local services
	services="$(get_network_services || true)"

	if [[ -z $services ]]; then
		echo "$(date): No network services found" 2>/dev/null >>"$LOG" || true
		return 1
	fi

	while IFS= read -r iface; do
		[[ -z $iface ]] && continue
		# One interface refusing the change must not skip the rest or the cache flush.
		sudo networksetup -setdnsservers "$iface" "$dns_value" 2>/dev/null || true
	done <<<"$services"
	return 0
}

# One health check + optional recovery. Debounced so rapid scutil events
# during profile switches do not thrash `ctrld service restart`.
check_and_recover() {
	sleep 3 # allow interface / ctrld start to stabilize

	# Foreign :53 (Colima limactl) — do not restart thrash; leave DHCP.
	if command -v lsof >/dev/null 2>&1; then
		if lsof -nP -iUDP:53 -iTCP:53 2>/dev/null | awk 'NR>1 && $1 !~ /ctrld/ {found=1} END{exit !found}'; then
			echo "$(date): foreign :53 holder present — skipping ctrld restart (free port first)" 2>/dev/null >>"$LOG" || true
			return 0
		fi
	fi

	if dig +time=3 +tries=1 @127.0.0.1 verify.controld.com &>/dev/null; then
		return 0
	fi

	echo "$(date): ctrld unresponsive after network event — falling back to DHCP" 2>/dev/null >>"$LOG" || true
	set_dns_all_interfaces "Empty" || true
	sudo dscacheutil -flushcache 2>/dev/null || true
	sudo killall -HUP mDNSResponder 2>/dev/null || true
	# Attempt service recovery (do not background-race overlapping restarts)
	sudo ctrld service restart >/dev/null 2>&1 || true
	sleep 5
	if dig +time=3 +tries=1 @127.0.0.1 verify.controld.com &>/dev/null; then
		echo "$(date): ctrld recovered — re-enforcing 127.0.0.1 DNS" 2>/dev/null >>"$LOG" || true
		set_dns_all_interfaces "127.0.0.1" || true
	else
		echo "$(date): ctrld failed to recover — DHCP DNS remains active" 2>/dev/null >>"$LOG" || true
	fi
}

# Block until Global IPv4 changes, then re-check. Loop forever for KeepAlive.
while true; do
	# -w waits for the key to change (or appear). Timeout keeps us from wedging
	# forever if the key never updates; we still re-check periodically.
	scutil -w State:/Network/Global/IPv4 -t 300 >/dev/null 2>&1 || true
	check_and_recover
done
