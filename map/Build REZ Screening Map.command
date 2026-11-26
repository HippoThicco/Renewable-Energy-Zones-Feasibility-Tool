#!/bin/sh
set -eu
REZ_PROJECT_DIR="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
exec "$REZ_PROJECT_DIR/tools/run_python.sh" "$REZ_PROJECT_DIR/build_map.py" "$@"
