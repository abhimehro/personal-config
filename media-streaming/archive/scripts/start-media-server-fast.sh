#!/bin/bash
#
# High-Performance Media Server (Longer Cache)
# Use this when VPN is OFF for best performance at home
#
# Credential file format: shell-quoted assignment (KEY='value')
# Example output written to ~/.config/media-server/credentials:
#   MEDIA_WEBDAV_USER='infuse'
#   MEDIA_WEBDAV_PASS='generated-secret'
# Consumers: strip surrounding single quotes when parsing values
#   raw=$(grep '^KEY=' file | cut -d'=' -f2-)
#   [[ $raw == \'*\' ]] && value=${raw:1:-1} || value=$raw
#   (tr -d "'" also works but removes embedded quotes; prefer the form above)

set -euo pipefail

BLUE='\033[0;34m'
GREEN='\033[0;32m'
NC='\033[0m'

info() { echo -e "${BLUE}ℹ️  [INFO]${NC}  $*"; }
ok() { echo -e "${GREEN}✅ [OK]${NC}    $*"; }

echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
echo "🚀 High-Performance Local Media Server"
echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
echo ""

# Stop existing servers
pkill -f "rclone serve webdav" 2>/dev/null || true

MEDIA_WEBDAV_USER="infuse"
MEDIA_WEBDAV_PASS=""
# shellcheck source=webdav-config.sh
source "$(dirname "${BASH_SOURCE[0]}")/webdav-config.sh" "$HOME/.config/media-server/credentials"

WIFI_IP=$(ipconfig getifaddr en0 2>/dev/null || echo "127.0.0.1")

info "Starting high-performance server..."
ok "Optimized for LOCAL network access"
echo ""
echo "📱 Infuse Configuration:"
echo "   Address: http://$WIFI_IP:8088"
echo "   Username: $MEDIA_WEBDAV_USER"
echo "   Password: see private credentials file"
echo ""
info "Press Ctrl+C to stop"
echo ""

# Start with AGGRESSIVE caching for better performance
RCLONE_USER="$MEDIA_WEBDAV_USER" RCLONE_PASS="$MEDIA_WEBDAV_PASS" exec rclone serve webdav media: \
	--addr "0.0.0.0:8088" \
	--dir-cache-time 2h \
	--poll-interval 10m \
	--vfs-cache-mode writes \
	--vfs-cache-max-age 24h \
	--vfs-cache-poll-interval 5m \
	--buffer-size 128M \
	--read-only \
	--log-level INFO
