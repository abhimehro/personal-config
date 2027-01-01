#!/bin/bash
# Shared by the archived launchers. Treat the fallback file as data, not code.
set -euo pipefail
umask 0077
CREDS_FILE="$1"

if [[ -z $MEDIA_WEBDAV_PASS ]]; then
	if [[ -L $CREDS_FILE ]]; then
		echo "Refusing symlinked credentials file" >&2
		exit 1
	elif [[ -f $CREDS_FILE ]]; then
		while IFS='=' read -r key value || [[ -n $key ]]; do
			# macOS Bash 3.2 does not support a negative substring length.
			if [[ $value == \'*\' ]]; then
				value=${value#\'}
				value=${value%\'}
			elif [[ $value == \"*\" ]]; then
				value=${value#\"}
				value=${value%\"}
			fi
			case "$key" in
			MEDIA_WEBDAV_USER) MEDIA_WEBDAV_USER=$value ;;
			MEDIA_WEBDAV_PASS) MEDIA_WEBDAV_PASS=$value ;;
			*) continue ;;
			esac
		done <"$CREDS_FILE"
	else
		mkdir -p "$(dirname "$CREDS_FILE")"
		MEDIA_WEBDAV_PASS=$(openssl rand -base64 18 | tr -dc 'a-zA-Z0-9')
		[[ -n $MEDIA_WEBDAV_PASS ]] || exit 1
		# SECURITY: Do not truncate an existing file if another launcher won the race.
		(
			set -C
			printf "MEDIA_WEBDAV_USER='%s'\nMEDIA_WEBDAV_PASS='%s'\n" \
				"$MEDIA_WEBDAV_USER" "$MEDIA_WEBDAV_PASS" >"$CREDS_FILE"
		)
	fi
fi

if [[ -z $MEDIA_WEBDAV_USER || -z $MEDIA_WEBDAV_PASS ]]; then
	echo "Incomplete WebDAV credentials" >&2
	exit 1
fi
