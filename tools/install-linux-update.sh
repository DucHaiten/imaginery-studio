#!/bin/sh
set -eu
IMAGINERY_UPDATE_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
if [ "$#" -lt 1 ] || [ "${1:-}" = "--help" ]; then
    printf '%s\n' 'Usage: sh install-update.sh /path/to/imaginery-studio [--rollback]'
    exit 0
fi
IMAGINERY_UPDATE_TARGET=$(CDPATH= cd -- "$1" && pwd)
export LD_LIBRARY_PATH="$IMAGINERY_UPDATE_TARGET/runtime/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
exec "$IMAGINERY_UPDATE_TARGET/runtime/cpython/bin/python3.12" -I "$IMAGINERY_UPDATE_DIR/install_linux_update.py" "$@"
