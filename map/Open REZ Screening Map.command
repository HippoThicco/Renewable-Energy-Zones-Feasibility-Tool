#!/bin/sh
set -eu
REZ_PROJECT_DIR="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
if [ ! -f "$REZ_PROJECT_DIR/outputs/Ontario REZ Screening Map.html" ]; then
  "$REZ_PROJECT_DIR/Build REZ Screening Map.command"
fi
exec "$REZ_PROJECT_DIR/tools/run_python.sh" "$REZ_PROJECT_DIR/tools/map_viewer.py" "$@"
