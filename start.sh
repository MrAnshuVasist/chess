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
if [ ! -f "$STAMP" ] || [ requirements.txt -nt "$STAMP" ] ||
   ! python -c 'import cv2, chess, mss, numpy, PIL, qrcode' >/dev/null 2>&1; then
  echo "Installing dependencies..."
  python -m pip install -q --upgrade pip
  python -m pip install -q -r requirements.txt
  touch "$STAMP"
fi

WEB_MODE=0
if [ "$#" -eq 0 ] || [ "${1:-}" = "web" ] || [[ "${1:-}" == -* ]]; then
  WEB_MODE=1
fi
for arg in "$@"; do
  if [ "$arg" = "-h" ] || [ "$arg" = "--help" ]; then
    WEB_MODE=0
  fi
done

if [ "$WEB_MODE" -eq 1 ]; then
  PORT=8000
  HOST=127.0.0.1
  NO_BROWSER=0
  ARGS=("$@")
  i=0
  if [ "${ARGS[0]:-}" = "web" ]; then i=1; fi
  while [ "$i" -lt "${#ARGS[@]}" ]; do
    case "${ARGS[$i]}" in
      --port)
        if [ "$((i + 1))" -lt "${#ARGS[@]}" ]; then
          PORT="${ARGS[$((i + 1))]}"
          i=$((i + 2))
          continue
        fi
        ;;
      --port=*) PORT="${ARGS[$i]#*=}" ;;
      --host)
        if [ "$((i + 1))" -lt "${#ARGS[@]}" ]; then
          HOST="${ARGS[$((i + 1))]}"
          i=$((i + 2))
          continue
        fi
        ;;
      --host=*) HOST="${ARGS[$i]#*=}" ;;
      --no-browser) NO_BROWSER=1 ;;
    esac
    i=$((i + 1))
  done

  if [[ "$PORT" =~ ^-?[0-9]+$ ]]; then
    PORT_RESULT="$(python - "$PORT" "$HOST" <<'PY'
import json
import socket
import sys
from urllib.request import urlopen
from urllib.error import URLError

base = int(sys.argv[1])
host = sys.argv[2]
if base < 0 or base > 65535:
    print("invalid")
    raise SystemExit
family = socket.AF_INET6 if ":" in host else socket.AF_INET

def existing_app(port):
    if host not in ("127.0.0.1", "localhost"):
        return False
    try:
        with urlopen(f"http://127.0.0.1:{port}/api/status", timeout=0.4) as response:
            data = json.loads(response.read(65536))
        return isinstance(data, dict) and {"engine", "pieces"} <= data.keys()
    except (OSError, URLError, ValueError):
        return False

if existing_app(base):
    print(f"running:{base}")
    raise SystemExit

for port in range(base, min(base + 100, 65536)):
    try:
        with socket.socket(family, socket.SOCK_STREAM) as probe:
            probe.bind((host, port))
    except OSError:
        continue
    print(f"free:{port}")
    break
else:
    try:
        with socket.socket(family, socket.SOCK_STREAM) as probe:
            probe.bind((host, 0))
            print(f"free:{probe.getsockname()[1]}")
    except OSError:
        print("none")
PY
)"
    case "$PORT_RESULT" in
      running:*)
        RUNNING_PORT="${PORT_RESULT#running:}"
        echo "ChessVision is already running at http://localhost:$RUNNING_PORT"
        if [ "$NO_BROWSER" -eq 0 ]; then
          python -c 'import sys, webbrowser; webbrowser.open(sys.argv[1])' \
            "http://localhost:$RUNNING_PORT"
        fi
        exit 0
        ;;
      free:*)
        AVAILABLE_PORT="${PORT_RESULT#free:}"
        if [ "$AVAILABLE_PORT" != "$PORT" ]; then
          echo "Port $PORT is busy; using free port $AVAILABLE_PORT."
        fi
        set -- "$@" --port "$AVAILABLE_PORT"
        ;;
      none)
        echo "No free port found in the next 100 ports starting at $PORT. Choose another port with --port." >&2
        exit 1
        ;;
      invalid)
        echo "Invalid port '$PORT'. Choose a port from 0 to 65535." >&2
        exit 1
        ;;
    esac
  fi
fi

if [ "$(uname)" = "Darwin" ] && [ "${1:-web}" != "web" ]; then
  echo "Reminder: overlay/live modes need Screen Recording permission for your terminal."
fi

exec python -u main.py "$@"
