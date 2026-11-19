#!/bin/sh
set -eu
IMAGINERY_APP_ROOT=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
export IMAGINERY_ROOT="$IMAGINERY_APP_ROOT"
export IMAGINERY_NODE="$IMAGINERY_APP_ROOT/runtime/bin/node"
export DRJIT_LIBLLVM_PATH="$IMAGINERY_APP_ROOT/runtime/lib/libLLVM.so.19.1"
export LD_LIBRARY_PATH="$IMAGINERY_APP_ROOT/runtime/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
export PATH="$IMAGINERY_APP_ROOT/runtime/bin:$PATH"
export PYTHONNOUSERSITE=1
unset PYTHONPATH PYTHONHOME
if [ -z "${DISPLAY:-}" ] && [ -z "${WAYLAND_DISPLAY:-}" ]; then
    export QT_QPA_PLATFORM="${QT_QPA_PLATFORM:-offscreen}"
fi
cd "$IMAGINERY_APP_ROOT"
exec "$IMAGINERY_APP_ROOT/runtime/cpython/bin/python3.12" -I "$IMAGINERY_APP_ROOT/launch.py" "$@"
