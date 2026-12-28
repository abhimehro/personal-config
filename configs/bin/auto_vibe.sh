#!/bin/bash
set -euo pipefail

# Ensure Homebrew and standard system binaries are on PATH for launchd/cron
export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"

MODE="${1:-rotate}"
REAL_HOME="/Users/speedybee"
CONFIG_FILE="$REAL_HOME/.config/borders/bordersrc"
THEMES=("pink" "cyber" "space")

detect_current_theme() {
	local active_color
	active_color=$(awk '$1 ~ /^active_color=/ { value = $1 } END { print value }' "$CONFIG_FILE" 2>/dev/null || true)
	case "$active_color" in
	*0xccFF007C*) printf 'pink' ;;
	*0xcc00FFFF*) printf 'cyber' ;;
	*0xcc4B0082*) printf 'space' ;;
	*) printf 'unknown' ;;
	esac
}

CURRENT_THEME="$(detect_current_theme)"

case "$MODE" in
"pink" | "cyber" | "space")
	THEME="$MODE"
	;;
"rotate" | "next")
	case "$CURRENT_THEME" in
	"pink") THEME="cyber" ;;
	"cyber") THEME="space" ;;
	*) THEME="pink" ;;
	esac
	;;
"modulo")
	# Force base-10 with 10# so days 008/009 are not parsed as invalid octal
	DAY_OF_YEAR=$((10#$(date +%j)))
	HOUR_MIN=$((10#$(date +%H%M)))
	if ((HOUR_MIN >= 2331 || HOUR_MIN < 731)); then
		SLOT=2
	elif ((HOUR_MIN >= 1531)); then
		SLOT=1
	else
		SLOT=0
	fi
	INDEX=$(((DAY_OF_YEAR * 3 + SLOT) % ${#THEMES[@]}))
	THEME="${THEMES[$INDEX]}"
	;;
*)
	printf 'Usage: %s [pink|cyber|space|rotate|modulo]\n' "$(basename "$0")" >&2
	exit 1
	;;
esac

case "$THEME" in
"pink")
	ACTIVE="gradient(top_left=0xccFF007C,bottom_right=0xcc4400FF)"
	INACTIVE="gradient(top_left=0xccFF007C,bottom_right=0xcc4400FF)"
	;;
"cyber")
	ACTIVE="gradient(top_left=0xcc00FFFF,bottom_right=0xccFF00FF)"
	INACTIVE="gradient(top_left=0xcc00FFFF,bottom_right=0xccFF00FF)"
	;;
"space")
	ACTIVE="gradient(top_left=0xcc4B0082,bottom_right=0xcc9370DB)"
	INACTIVE="gradient(top_left=0xcc4B0082,bottom_right=0xcc9370DB)"
	;;
esac

# 1. Update the config file for persistence
sed -i '' "s|^\([[:blank:]]*\)active_color=.*|\1active_color=\"$ACTIVE\"|" "$CONFIG_FILE"
sed -i '' "s|^\([[:blank:]]*\)inactive_color=.*|\1inactive_color=\"$INACTIVE\"|" "$CONFIG_FILE"

# 2. Apply the persisted config to the running daemon in place.
# JankyBorders updates an existing instance when borders is invoked again,
# so executing bordersrc reconfigures it without terminating the launchd
# job (no SIGTERM, so launchd does not record a -15 exit). Only start the
# agent when it is not already running.
UID_NUM="$(id -u)"
DOMAIN="gui/$UID_NUM"
LABEL="com.abhimehro.jankyborders"
PLIST="$REAL_HOME/Library/LaunchAgents/${LABEL}.plist"

if pgrep -x "borders" >/dev/null 2>&1; then
	"$CONFIG_FILE"
elif launchctl print "$DOMAIN/$LABEL" >/dev/null 2>&1; then
	launchctl kickstart "$DOMAIN/$LABEL"
else
	launchctl bootstrap "$DOMAIN" "$PLIST" 2>/dev/null || launchctl load "$PLIST"
fi

printf '[%s] Switched borders theme (%s): %s -> %s\n' \
	"$(date '+%Y-%m-%d %H:%M:%S')" "$MODE" "$CURRENT_THEME" "$THEME"
