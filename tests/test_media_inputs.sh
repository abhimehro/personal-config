#!/usr/bin/env bash
# Offline end-to-end checks for the media transfer and approval boundaries.
set -euo pipefail

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
TEST_DIR=$(mktemp -d)
trap 'rm -rf "$TEST_DIR"' EXIT
export HOME="$TEST_DIR/home"
export PATH="$TEST_DIR/bin:$PATH"
export CALLS="$TEST_DIR/calls"
export LISTING="$TEST_DIR/listing"
export REMOTES="$TEST_DIR/remotes"
SCRIPTS="$TEST_DIR/scripts"
QUEUE="$HOME/CloudMedia/approval_needed"
REVIEW="$HOME/CloudMedia/upload_stage/Movies"
mkdir -p "$SCRIPTS" "$TEST_DIR/bin" "$QUEUE"/{.approved,.pending} "$REVIEW"
: >"$CALLS"
printf 'alldebrid:\ngdrive:\nmedia:\n' >"$REMOTES"

# Keep launchd's hardcoded system paths from taking precedence over the mocks.
for script in sync-alldebrid.sh bulk-rename-cloud.sh rename-media.sh approve-download validate-jellyfin.sh; do
	sed 's/^[[:space:]]*export PATH=.*/:/' "$ROOT/media-streaming/scripts/$script" >"$SCRIPTS/$script"
done
cp "$ROOT/media-streaming/scripts/"{media_inputs.py,select-best-alldebrid-candidate.py} "$SCRIPTS/"
cat >"$TEST_DIR/bin/rclone" <<'MOCK'
#!/bin/bash
set -euo pipefail
case "$1" in
listremotes) cat "$REMOTES" ;;
lsjson)
	if [[ $2 == media:* && ${LIST_STATUS:-0} != 0 ]]; then exit "$LIST_STATUS"; fi
	cat "$LISTING"
	;;
size) echo '{"bytes": 1048576}' ;;
copy | move | deletefile)
	printf '%s\t%s\t%s\n' "$1" "$2" "${3-}" >>"$CALLS"
	if [[ $1 == move && $2 == "$HOME/CloudMedia/upload_stage/"* ]]; then
		mv "$2" "$HOME/uploaded.mp4"
	fi
	if [[ $1 == copy && $3 == /* ]]; then
		if [[ $2 == 'gdrive:Media/Movies/123_hd_missing.mp4' ]]; then exit 0; fi
		: >"$3${2##*/}"
	elif [[ $1 == copy && ${FAIL_UPLOAD:-0} == 1 ]]; then
		exit 1
	fi
	;;
*) exit 1 ;;
esac
MOCK
cat >"$TEST_DIR/bin/filebot" <<'MOCK'
#!/bin/bash
set -euo pipefail
while [[ $1 != --output ]]; do shift; done
: >"$2/Film \"One\"|Two.mp4"
MOCK
cat >"$TEST_DIR/bin/df" <<'MOCK'
#!/bin/bash
printf 'header\na b c 100\n'
MOCK
cat >"$TEST_DIR/bin/ifconfig" <<'MOCK'
#!/bin/bash
echo 'utun1:'
MOCK
cat >"$TEST_DIR/bin/curl" <<'MOCK'
#!/bin/bash
set -euo pipefail
[[ $* != *dummy-key* ]] || exit 1
case "$*" in
*/health) echo 200 ;;
*/System/Info/Public*) echo '{}' >"${!#}" ;;
*/Items*)
	[[ $* == *'-H @-'* ]]
	[[ $(cat) == 'Authorization: MediaBrowser Token=dummy-key' ]]
	echo '{"Items":[]}'
	;;
*) exit 1 ;;
esac
MOCK
printf '#!/bin/bash\nexit 0\n' >"$TEST_DIR/bin/pgrep"
cat >"$TEST_DIR/bin/terminal-notifier" <<'MOCK'
#!/bin/bash
# A failed desktop notification must not abort an unattended sync.
[[ $* != *'Download skipped'* ]]
MOCK
chmod +x "$TEST_DIR/bin/"*

reject() {
	if bash "$@" >"$TEST_DIR/output" 2>&1; then
		echo "Expected failure: $1" >&2
		exit 1
	fi
	[[ ! -s $CALLS ]]
}

sync="$SCRIPTS/sync-alldebrid.sh"
bulk="$SCRIPTS/bulk-rename-cloud.sh"
rename="$SCRIPTS/rename-media.sh"
approve="$SCRIPTS/approve-download"
cat >"$LISTING" <<'JSON'
[
  {"Path":"../escape.mp4"}, {"Path":"/outside.mp4"}, {"Path":"--flag.mkv"},
  {"Path":"123_hd/../../escape.mp4"}, {"Path":"123_hd\\bad.mp4"},
  {"Path":"123_hd:bad.mp4"}, {"Path":"123_hd\u0000bad.mp4"},
  {"Path":"bad\n123_hd_forged.mp4"}, {"Path":"bad\rforged.avi"},
  {"Path":"bad\tname.mkv"}, {"Path":"bad\u001b.mp4"}, {"Path":null},
  {"Path":"123_hd.mp4","Name":"different.mp4"}, {"Path":"123_hd.mp4","IsDir":true}
]
JSON
bash "$sync" >"$TEST_DIR/output" 2>&1
grep -q 'No video files' "$TEST_DIR/output"
grep -q 'Skipped 14 unsafe or non-video rclone entries' "$TEST_DIR/output"
printf 'y\n' | bash "$bulk" >"$TEST_DIR/output"
[[ ! -s $CALLS ]]
printf 'not-alldebrid:\nalldebrid:other\ngdrive:other\n' >"$REMOTES"
reject "$sync"
reject "$bulk" --dry-run
printf 'alldebrid:\ngdrive:\nmedia:\n' >"$REMOTES"
printf '[{"Path":"123_hd.mp4"},' >"$LISTING"
reject "$sync"
reject "$bulk" --dry-run
printf '[{"Path":"123_hd.mp4","Path":"renamed.mp4"}]' >"$LISTING"
reject "$sync"
reject "$bulk" --dry-run

# A bad entry should not hide a valid file in a scan. The duplicate check
# below must still hold the upload when the listing is incomplete.
printf '[null,{},{"Path":"123_hd.mp4"}]' >"$LISTING"
for script in "$sync" "$bulk"; do
	bash "$script" --dry-run >"$TEST_DIR/output" 2>&1
	grep -q 'Skipped 2 unsafe or non-video rclone entries' "$TEST_DIR/output"
	grep -Fq '123_hd.mp4' "$TEST_DIR/output"
done
[[ ! -s $CALLS ]]

candidate="$QUEUE/.approved/Film.mp4.candidate.json"
printf '[]' >"$LISTING"
for data in '{' '[]' '{}' '{"filename":"Film.mp4"}' \
	'{"filename":42,"alldebrid_path":"alldebrid:links/Film.mp4"}' \
	'{"filename":"../Film.mp4","alldebrid_path":"alldebrid:links/../Film.mp4"}' \
	'{"filename":"Film.mp4","alldebrid_path":"other:Film.mp4"}' \
	'{"filename":"Film.mp4","alldebrid_path":"alldebrid:links/other.mp4"}' \
	'{"filename":"Film.mp4","alldebrid_path":"alldebrid:links/Film.mp4","size_bytes":NaN}' \
	'{"filename":"Film.mp4","filename":"Film.mp4","alldebrid_path":"alldebrid:links/Film.mp4"}'; do
	printf '%s\n' "$data" >"$candidate"
	bash "$sync" >"$TEST_DIR/output" 2>&1
	grep -q 'Invalid approved candidate' "$TEST_DIR/output"
	grep -q 'Scanning Alldebrid' "$TEST_DIR/output"
	[[ -f $candidate && ! -s $CALLS ]]
done
mv "$candidate" "$QUEUE/.pending/"
reject "$approve" Film.mp4
reject "$approve" ../Film.mp4
[[ -f "$QUEUE/.pending/Film.mp4.candidate.json" ]]

# A bad entry must not prevent bulk approval or a later valid download.
sync_dir="$HOME/dev/personal-config/media-streaming/scripts"
mkdir -p "$sync_dir" "$HOME/Library/Logs"
printf '#!/bin/bash\nexit 0\n' >"$sync_dir/sync-alldebrid.sh"
valid="Z Film.mp4.candidate.json"
printf '{"filename":"Z Film.mp4","alldebrid_path":"alldebrid:links/Z Film.mp4"}' >"$QUEUE/.pending/$valid"
bash "$approve" --fetch >"$TEST_DIR/output" 2>&1
[[ -f "$QUEUE/.pending/Film.mp4.candidate.json" && -f "$QUEUE/.approved/$valid" ]]
mv "$QUEUE/.pending/Film.mp4.candidate.json" "$candidate"
# Symlinks do not count as active downloads. Skip just the conflicting target.
blocked="$QUEUE/.approved/A Film.mp4.candidate.json"
printf '{"filename":"A Film.mp4","alldebrid_path":"alldebrid:links/A Film.mp4"}' >"$blocked"
ln -s "$TEST_DIR/outside.mp4" "$QUEUE/.downloading/A Film.mp4"
bash "$sync" >"$TEST_DIR/output" 2>&1
grep -q 'Download destination already exists' "$TEST_DIR/output"
[[ -L "$QUEUE/.downloading/A Film.mp4" && ! -e "$TEST_DIR/outside.mp4" && -f $blocked ]]
[[ -f "$QUEUE/Z Film.mp4" && -f $candidate && ! -e "$QUEUE/.approved/$valid" ]]
[[ $(wc -l <"$CALLS") -eq 1 ]]
grep -Fq 'alldebrid:links/Z Film.mp4' "$CALLS"
mv "$QUEUE/Z Film.mp4" "$TEST_DIR/"
mv "$candidate" "$TEST_DIR/"
mv "$blocked" "$TEST_DIR/"
mv "$QUEUE/.downloading/A Film.mp4" "$TEST_DIR/"
: >"$CALLS"

media="$REVIEW/Film.mp4"
proposal="$media.proposal.json"
: >"$media"
for data in '{' 'null' '{}' \
	"{\"proposed_path\":\"$media\",\"target_remote\":\"media:Movies\"}" \
	"{\"proposed_path\":\"$media\",\"target_remote\":\"media:Movies\",\"duplicate_remote_match\":0}" \
	"{\"proposed_path\":\"$media\",\"target_remote\":\"other:Movies\",\"duplicate_remote_match\":false}" \
	"{\"proposed_path\":\"$media\",\"target_remote\":\"media:../Movies\",\"duplicate_remote_match\":false}" \
	"{\"proposed_path\":\"$HOME/other.mp4\",\"target_remote\":\"media:Movies\",\"duplicate_remote_match\":false}"; do
	printf '%s\n' "$data" >"$proposal"
	reject "$rename" --approve-ready "$proposal"
	[[ -f $proposal && -f $media ]]
done
reject "$rename" --approve-ready
bash "$rename" --list-pending >"$TEST_DIR/output" 2>&1
grep -q 'Skipping invalid' "$TEST_DIR/output"
printf '{"proposed_path":"%s","target_remote":"media:Movies","duplicate_remote_match":false}' "$media" >"$proposal"
printf 'media:other\nother-media:\n' >"$REMOTES"
reject "$rename" --approve-ready "$proposal"
[[ -f $proposal && -f $media ]]
printf 'alldebrid:\ngdrive:\nmedia:\n' >"$REMOTES"

# A valid proposal pointing at a symlink must not move its target.
ln -s "$media" "$REVIEW/Link.mp4"
printf '{"proposed_path":"%s","target_remote":"media:Movies","duplicate_remote_match":false}' "$REVIEW/Link.mp4" >"$REVIEW/Link.mp4.proposal.json"
reject "$rename" --approve-ready "$REVIEW/Link.mp4.proposal.json"
mkdir -p "$TEST_DIR/outside/Movies"
outside="$TEST_DIR/outside/Movies/Film.mp4"
: >"$outside"
printf '{"proposed_path":"%s","target_remote":"media:Movies","duplicate_remote_match":false}' "$outside" >"$outside.proposal.json"
reject "$rename" --approve-ready "$outside.proposal.json"

# Valid quoted names survive JSON creation and approval. Dry runs never consume a queue.
name='123_hd "Film"|Two.mp4'
printf '[{"Path":"123_hd \\"Film\\"|Two.mp4"}]' >"$LISTING"
bash "$sync" >"$TEST_DIR/output"
[[ -f "$QUEUE/.approved/$name.candidate.json" ]]
bash "$sync" --dry-run >"$TEST_DIR/output"
[[ ! -s $CALLS && -f "$QUEUE/.approved/$name.candidate.json" ]]
printf '[]' >"$LISTING"
bash "$sync" >"$TEST_DIR/output"
grep -Fq "alldebrid:links/$name" "$CALLS"
[[ -f "$QUEUE/$name" ]]
# Resolution-only names were previewed, not automatically replaced.
printf '[{"Path":"123_1080p.mp4"}]' >"$LISTING"
bash "$bulk" --dry-run >"$TEST_DIR/output"
grep -Fq '123_1080p.mp4 (manual review only)' "$TEST_DIR/output"
printf 'y\n' | bash "$bulk" >"$TEST_DIR/output"
if grep -Fq '123_1080p.mp4' "$CALLS"; then exit 1; fi
printf '[{"Path":"123_hd_missing.mp4"},{"Path":"123_hd.mp4"}]' >"$LISTING"
printf 'y\n' | bash "$bulk" >"$TEST_DIR/output"
grep -q 'Unsafe or missing download' "$TEST_DIR/output"
grep -Fq "deletefile"$'\t'"gdrive:Media/Movies/123_hd.mp4" "$CALLS"
[[ $(grep -c '^deletefile' "$CALLS") == 1 ]]
: >"$CALLS"
printf '[{"Path":"123_hd.mp4"},{"Path":"123_hd/../bad.mp4"}]' >"$LISTING"
if printf 'y\n' | FAIL_UPLOAD=1 bash "$bulk" >"$TEST_DIR/output" 2>&1; then
	echo "Failed upload must not report success" >&2
	exit 1
fi
[[ -z $(find "$HOME/CloudMedia/bulk-rename-temp" -mindepth 1 -print -quit) ]]
if grep -q '^deletefile' "$CALLS"; then exit 1; fi
printf 'y\n' | bash "$bulk" >"$TEST_DIR/output"
grep -Fq 'gdrive:Media/Movies/123_hd.mp4' "$CALLS"
[[ $(grep -c '^deletefile' "$CALLS") == 1 ]]
printf '[]' >"$LISTING"
bash "$rename" "$media" >"$TEST_DIR/output"
renamed="$REVIEW/Film \"One\"|Two.mp4"
[[ -f "$renamed.proposal.json" ]]
bash "$rename" --approve-ready "$renamed" >"$TEST_DIR/output"
grep -Fq "move"$'\t'"$renamed"$'\t'"media:Movies" "$CALLS"
[[ ! -e "$renamed.proposal.json" ]]

# First upload into a missing directory is safe. Other failures hold the file.
: >"$CALLS"
LIST_STATUS=3 bash "$rename" --auto-upload "$media" >"$TEST_DIR/output"
grep -Fq "move"$'\t'"$renamed"$'\t'"media:Movies" "$CALLS"
[[ ! -e "$renamed.proposal.json" ]]
: >"$CALLS"
LIST_STATUS=5 bash "$rename" --auto-upload "$media" >"$TEST_DIR/output"
grep -q 'Could not verify the remote listing' "$TEST_DIR/output"
[[ ! -s $CALLS ]]
printf '[{},{"Path":"123_hd.mp4"}]' >"$LISTING"
bash "$rename" --auto-upload "$media" >"$TEST_DIR/output" 2>&1
grep -q 'Could not verify the remote listing' "$TEST_DIR/output"
[[ ! -s $CALLS ]]

export JELLYFIN_MEDIA_ROOT="$QUEUE"
export PYTHONPATH="$ROOT"
JELLYFIN_API_KEY=dummy-key bash "$SCRIPTS/validate-jellyfin.sh" >"$TEST_DIR/output"
grep -q 'Authenticated Items query returned' "$TEST_DIR/output"
: >"$CALLS"
JELLYFIN_API_KEY=$'dummy-key\nInjected: test' reject "$SCRIPTS/validate-jellyfin.sh"
grep -q 'Invalid Jellyfin API key' "$TEST_DIR/output"
echo "Media input and credential transport checks passed"
