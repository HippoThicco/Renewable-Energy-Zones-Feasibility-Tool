#!/bin/sh
set -eu
REZ_PROJECT_ROOT="$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)"
cd "$REZ_PROJECT_ROOT"
exec "$REZ_PROJECT_ROOT/tools/run_python.sh" -B "$REZ_PROJECT_ROOT/tools/screening/provincial.py"
