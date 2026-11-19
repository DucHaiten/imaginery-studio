#!/bin/sh
set -eu
IMAGINERY_MCP_ROOT=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
IMAGINERY_MCP_PROJECT=${1:-"$IMAGINERY_MCP_ROOT/projects/01_hallway"}
exec "$IMAGINERY_MCP_ROOT/run-studio.sh" --cli --project "$IMAGINERY_MCP_PROJECT" serve-mcp
