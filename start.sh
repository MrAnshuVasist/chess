#!/usr/bin/env bash
# One-command launcher: creates the venv, installs dependencies (only when needed), then runs main.py.
#   ./start.sh                      -> web app: opens http://localhost:8000 (default, any OS)
#   ./start.sh overlay --side white -> macOS on-board overlay with move suggestions for White
#   ./start.sh live --no-window     -> any subcommand/options are passed straight to main.py
#   ./start.sh calibrate            -> learn your site's piece set
set -euo pipefail
cd "$(dirname "$0")"

PY="${PYTHON:-python3}"
command -v "$PY" >/dev/null 2>&1 || { echo "python3 not found. Install it first (brew install python)."; exit 1; }

if ! "$PY" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)'; then
  echo "Python 3.10+ is required. Install a newer Python and set PYTHON to its executable if needed."
  exit 1
fi

if [ -e .venv ] && {
  [ ! -x .venv/bin/python ] ||
  ! .venv/bin/python -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' >/dev/null 2>&1
}; then
  echo "The existing .venv is not usable. Remove that environment manually, then run this script again."
  exit 1
fi

if [ ! -e .venv ]; then
  echo "Creating virtual environment (.venv)..."
  "$PY" -m venv .venv
fi

# shellcheck disable=SC1091
source .venv/bin/activate

STAMP=".venv/.deps_installed"
if [ ! -f "$STAMP" ] || [ requirements.txt -nt "$STAMP" ]; then
  echo "Installing dependencies..."
  python -m pip install -q --upgrade pip
  python -m pip install -q -r requirements.txt
  touch "$STAMP"
fi

if [ "$(uname)" = "Darwin" ] && [ "${1:-web}" != "web" ]; then
  echo "Reminder: overlay/live modes need Screen Recording permission for your terminal."
fi

exec python -u main.py "$@"
