#!/bin/sh
# Reassemble and verify the complete v0.5 Linux installation before extraction.
set -eu
archive_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
destination=${1:-"$archive_dir"}
archive_name=Imaginery_Studio_v0.5.0_Linux_x86_64.zip
archive="$archive_dir/$archive_name"
temporary="$archive.partial.$$"
trap 'rm -f -- "$temporary"' EXIT HUP INT TERM
command -v sha256sum >/dev/null
command -v unzip >/dev/null
if [ -e "$destination/Imaginery-Studio" ]; then
    printf '%s\n' 'Destination already contains Imaginery-Studio. Choose an empty destination.' >&2
    exit 1
fi
if [ ! -f "$archive" ]; then
    set -- "$archive".part[0-9][0-9][0-9]
    [ -f "$1" ] || { printf '%s\n' 'No complete archive or numbered archive parts were found.' >&2; exit 1; }
    index=1
    for part do
        expected=$(printf '%s.part%03d' "$archive" "$index")
        [ "$part" = "$expected" ] || { printf '%s\n' 'An archive part is missing.' >&2; exit 1; }
        index=$((index + 1))
    done
    cat -- "$@" > "$temporary"
    expected=$(awk 'NR == 1 { print $1 }' "$archive.sha256")
    actual=$(sha256sum -- "$temporary")
    [ "${actual%% *}" = "$expected" ] || { printf '%s\n' 'Archive SHA-256 verification failed.' >&2; exit 1; }
    mv -- "$temporary" "$archive"
fi
(cd -- "$archive_dir" && sha256sum -c -- "$archive_name.sha256")
mkdir -p -- "$destination"
unzip -q -- "$archive" -d "$destination"
app="$destination/Imaginery-Studio"
chmod u+x "$app/run-studio.sh" "$app/runtime/cpython/bin/python3.12" \
    "$app/runtime/bin/ffmpeg" "$app/runtime/bin/ffprobe" "$app/runtime/bin/node"
printf '%s\n' "Restored verified application: $app" "Launch: $app/run-studio.sh"
