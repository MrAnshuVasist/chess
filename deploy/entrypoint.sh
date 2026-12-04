#!/bin/sh
# Container entry point for the hosted web app.
# Allowed public host names come from CHESSVISION_ALLOWED_HOSTS, or are detected on
# Render (RENDER_EXTERNAL_HOSTNAME), Hugging Face Spaces (SPACE_HOST) and Fly.io (FLY_APP_NAME).
set -eu

hosts="${CHESSVISION_ALLOWED_HOSTS:-}"
for detected in "${RENDER_EXTERNAL_HOSTNAME:-}" "${SPACE_HOST:-}" \
                "${FLY_APP_NAME:+${FLY_APP_NAME}.fly.dev}"; do
  if [ -n "$detected" ]; then
    hosts="${hosts:+$hosts,}$detected"
  fi
done
if [ -z "$hosts" ]; then
  echo "Set CHESSVISION_ALLOWED_HOSTS to the public host name, e.g. chess.example.com." >&2
  exit 1
fi
if [ -z "${CHESSVISION_ACCESS_TOKEN:-}" ]; then
  echo "Warning: CHESSVISION_ACCESS_TOKEN is not set; a new random token is made on every restart." >&2
fi
export CHESSVISION_ALLOWED_HOSTS="$hosts"

exec python -u main.py web --host 0.0.0.0 --port "${PORT:-8000}" --no-browser \
  --threads "${CHESSVISION_THREADS:-1}" --think "${CHESSVISION_THINK:-0.4}"
