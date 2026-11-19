#!/bin/sh
set -eu
IMAGINERY_UPDATE_PACKAGE=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
if [ "$#" -lt 1 ]; then
    echo 'Usage: sh install-application-update.sh /path/to/existing/studio [--check-only|--rollback]' >&2
    exit 1
fi
IMAGINERY_UPDATE_STUDIO=$(CDPATH= cd -- "$1" && pwd)
shift
unset PYTHONHOME PYTHONPATH
export PYTHONNOUSERSITE=1 PYTHONDONTWRITEBYTECODE=1 PYTHONUTF8=1
export LD_LIBRARY_PATH="$IMAGINERY_UPDATE_STUDIO/runtime/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
exec "$IMAGINERY_UPDATE_STUDIO/runtime/cpython/bin/python3.12" -I "$IMAGINERY_UPDATE_PACKAGE/install_application_update.py" "$IMAGINERY_UPDATE_STUDIO" --package "$IMAGINERY_UPDATE_PACKAGE" "$@"
