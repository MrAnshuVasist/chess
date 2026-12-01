import json
import tempfile
import threading
import urllib.error
import urllib.parse
import urllib.request
from unittest.mock import patch

import cv2
import numpy as np

from chessvision import webapp
from chessvision.game_library import GameLibrary


PGN = b'[White "A"]\n[Black "B"]\n[Result "1-0"]\n\n1. e4 e5 1-0\n'
POST_HEADERS = {"X-Requested-With": "ChessBoardReader"}


def test_local_pgn_library_http_flow():
    with patch("chessvision.engine.find_stockfish", return_value=None):
        app = webapp.App()
    app.games = GameLibrary(tempfile.mkdtemp())
    server, port = webapp.make_server(app, 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{port}"
    try:
        request = urllib.request.Request(
            base + "/api/games",
            data=json.dumps({"pgn": PGN.decode()}).encode(),
            headers={**POST_HEADERS, "Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(request) as response:
            assert response.status == 201
            saved = json.loads(response.read())

        with urllib.request.urlopen(base + "/api/games") as response:
            assert json.loads(response.read())["games"][0]["id"] == saved["id"]
        with urllib.request.urlopen(base + "/api/openings") as response:
            assert json.loads(response.read())["openings"][0]["games"] == 1
        with urllib.request.urlopen(base + "/api/puzzles") as response:
            assert json.loads(response.read())["puzzles"] == []

        export_url = f"{base}/api/games/{saved['id']}/export"
        with urllib.request.urlopen(export_url) as response:
            assert b"1. e4 e5" in response.read()

        review_request = urllib.request.Request(
            f"{base}/api/games/{saved['id']}/review", data=b"",
            headers=POST_HEADERS, method="POST",
        )
        try:
            urllib.request.urlopen(review_request)
            raise AssertionError("Review without Stockfish should fail explicitly.")
        except urllib.error.HTTPError as error:
            assert error.code == 503

        delete_request = urllib.request.Request(
            f"{base}/api/games/{saved['id']}/delete", data=b"",
            headers=POST_HEADERS, method="POST",
        )
        with urllib.request.urlopen(delete_request) as response:
            assert json.loads(response.read())["ok"]
        with urllib.request.urlopen(base + "/api/games") as response:
            assert json.loads(response.read())["games"] == []
    finally:
        server.shutdown()
        thread.join(timeout=2)
        server.server_close()
        app.close()


def test_pgn_api_rejects_malformed_input():
    with patch("chessvision.engine.find_stockfish", return_value=None):
        app = webapp.App()
    app.games = GameLibrary(tempfile.mkdtemp())
    server, port = webapp.make_server(app, 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        request = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/games",
            data=b'{"pgn":"not a PGN"}',
            headers={**POST_HEADERS, "Content-Type": "application/json"},
            method="POST",
        )
        try:
            urllib.request.urlopen(request)
            raise AssertionError("Malformed PGN should be rejected.")
        except urllib.error.HTTPError as error:
            assert error.code == 400
    finally:
        server.shutdown()
        server.server_close()
        app.close()


def test_physical_photo_api_rejects_invalid_corner_order():
    with patch("chessvision.engine.find_stockfish", return_value=None):
        app = webapp.App()
    app.games = GameLibrary(tempfile.mkdtemp())
    server, port = webapp.make_server(app, 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        ok, image = cv2.imencode(".jpg", np.zeros((400, 400, 3), dtype=np.uint8))
        assert ok
        corners = [[30, 30], [350, 350], [30, 350], [350, 30]]
        query = urllib.parse.urlencode({"corners": json.dumps(corners)})
        request = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/physical/analyze?{query}",
            data=image.tobytes(), headers=POST_HEADERS, method="POST",
        )
        try:
            urllib.request.urlopen(request)
            raise AssertionError("Crossed board corners should be rejected.")
        except urllib.error.HTTPError as error:
            assert error.code == 400
    finally:
        server.shutdown()
        server.server_close()
        app.close()
