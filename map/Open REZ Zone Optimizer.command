#!/bin/sh
set -eu
REZ_PROJECT_DIR="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
if [ ! -f "$REZ_PROJECT_DIR/outputs/optimizer/REZ Zone Optimizer.html" ]; then
  "$REZ_PROJECT_DIR/tools/run_python.sh" "$REZ_PROJECT_DIR/tools/optimizer/build_optimizer.py"
fi
exec open "$REZ_PROJECT_DIR/outputs/optimizer/REZ Zone Optimizer.html"
