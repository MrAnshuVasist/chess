# Hosted ChessVision web app: board reading, Stockfish hints and the game library.
# The macOS overlay and live screen capture only work on your own computer.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    STOCKFISH=/usr/games/stockfish \
    CHESSVISION_DATA_DIR=/data/games \
    CHESSVISION_TEMPLATE_DIR=/data/templates \
    PORT=8000

RUN apt-get update \
    && apt-get install -y --no-install-recommends stockfish \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 10001 chess \
    && mkdir -p /data \
    && chown chess:chess /data

WORKDIR /app
COPY requirements-server.txt .
RUN pip install -r requirements-server.txt

COPY main.py ./
COPY chessvision ./chessvision
COPY web ./web
COPY templates/generic.npz ./templates/generic.npz
COPY deploy/entrypoint.sh ./deploy/entrypoint.sh

USER chess
VOLUME ["/data"]
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \
  CMD python -c "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:%s/healthz' % os.environ.get('PORT', '8000'), timeout=4)"

ENTRYPOINT ["/app/deploy/entrypoint.sh"]
