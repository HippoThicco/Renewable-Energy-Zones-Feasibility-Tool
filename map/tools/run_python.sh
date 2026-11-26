#!/bin/sh
# Use an existing interpreter; never install packages during an ordinary launch.
set -eu
MAP_PROJECT_ROOT="$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)"
export PYTHONDONTWRITEBYTECODE=1
export PYTHONUTF8=1
if [ -n "${MAP_PYTHON:-}" ]; then exec "$MAP_PYTHON" "$@"; fi
if [ -x "$MAP_PROJECT_ROOT/.venv/bin/python" ]; then exec "$MAP_PROJECT_ROOT/.venv/bin/python" "$@"; fi
if [ -n "${VIRTUAL_ENV:-}${CONDA_PREFIX:-}" ] && command -v python >/dev/null 2>&1; then exec python "$@"; fi
# Optional convenience for this Mac; a copied project does not require this path.
if [ -x "$HOME/Code/mapping/.venv/bin/python" ]; then exec "$HOME/Code/mapping/.venv/bin/python" "$@"; fi
if command -v python3 >/dev/null 2>&1; then exec python3 "$@"; fi
if command -v python >/dev/null 2>&1; then exec python "$@"; fi
printf '%s\n' 'Python 3.9 or newer is required. Select an interpreter with MAP_PYTHON.' >&2
exit 1
