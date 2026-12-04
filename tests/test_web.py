"""Web-app logic tests (no browser, no Stockfish needed).  python tests/test_web.py"""
import http.cookiejar
import json, os, sys, tempfile, threading, urllib.error, urllib.request
import struct
import zlib
import socket
from unittest.mock import patch

import cv2
import chess
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT); sys.path.insert(0, os.path.join(ROOT, "tools"))

from chessvision import webapp  # noqa: E402
from chessvision.board_detector import Board  # noqa: E402
from chessvision.pieces import CellInfo, Templates  # noqa: E402
from chessvision.pipeline import calibrate_starting_style, process  # noqa: E402
from chessvision.overlay_state import _board_map
from make_test_board import FONT, render  # noqa: E402

webapp.LEARNED = os.path.join(tempfile.mkdtemp(), "learned.npz")   # never touch real templates
webapp.CUSTOM_TEMPLATES = "/nonexistent"
START = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR"
POST_HEADERS = {"X-Requested-With": "ChessBoardReader"}


def starting_map():
    return {chess.square_name(sq): piece.symbol()
            for sq, piece in chess.Board().piece_map().items()}


def board_img(fen, **kw):
    pil, _ = render(fen + " w - - 0 1", cell=72, seed=3, **kw)
    return cv2.cvtColor(np.asarray(pil), cv2.COLOR_RGB2BGR)


def app_without_engine():
    with patch("chessvision.engine.find_stockfish", return_value=None):
        return webapp.App()


def test_repair_one_king_each():
    img = board_img(START)
    app = app_without_engine()
    # break the templates on purpose: knights/bishops/queens look like kings
    for k in ("N", "B", "Q"):
        for c in "wb":
            app.templates.data[c + k] = app.templates.data[c + "K"]
    res = process(img, app.templates, "white")
    fen = res["fen"].split()[0]
    assert fen.count("K") == 1 and fen.count("k") == 1, fen


def test_autocalibrate_start():
    img = board_img(START)
    app = app_without_engine()
    initial = process(img, app.templates, "auto")
    assert initial
    app._activate_style(app._style_id(initial["board"]))
    for k in ("N", "B", "Q"):
        for c in "wb":
            app.templates.data[c + k] = app.templates.data[c + "R"]
    out = app.analyze(img, side="off")
    assert out["found"]
    assert out["fen"].split()[0] == START, out["fen"]
    assert any("Learned" in n for n in out["notes"]), out["notes"]
    assert os.path.exists(webapp.LEARNED)


def test_overlay_start_calibration_recovers_misread_piece_style():
    img = board_img(START)
    blank = np.zeros((32, 32), np.float32)
    templates = Templates(
        {color + piece: [(blank, blank)]
         for color in "wb" for piece in "PNBRQK"},
        "test",
    )
    initial = process(img, templates, "auto")
    assert initial["fen"].split()[0] != START

    learned = calibrate_starting_style(img, initial, templates)
    assert learned is not None
    corrected = process(img, learned, "auto", initial["board"])
    assert corrected["fen"].split()[0] == START


def test_fen_teaching_preview_rejects_bad_colour_without_saving():
    asymmetric = "rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR"
    img = board_img(asymmetric)
    app = app_without_engine()
    folder = app._style_dir()
    before = {
        name: open(os.path.join(folder, name), "rb").read()
        for name in os.listdir(folder) if name.endswith(".npz")
    } if os.path.isdir(folder) else {}
    good = app.preview_fen(img, asymmetric + " w KQkq - 0 1")
    assert good["ok"], good
    after = {
        name: open(os.path.join(folder, name), "rb").read()
        for name in os.listdir(folder) if name.endswith(".npz")
    } if os.path.isdir(folder) else {}
    assert after == before

    swapped = asymmetric.translate(str.maketrans("PNBRQKpnbrqk", "pnbrqkPNBRQK"))
    bad = app.preview_fen(img, swapped)
    assert not bad["ok"]
    assert "colours disagree" in bad["message"]
    too_empty = app.preview_fen(img, "8/8/8/8/8/8/8/8")
    assert not too_empty["ok"] and "squares differ" in too_empty["message"]
    app.close()


def test_learned_templates_are_persisted_separately_by_style():
    app = app_without_engine()
    sil_a = np.full((32, 32), 0.25, np.float32)
    sil_b = np.full((32, 32), 0.75, np.float32)
    gray = np.zeros((32, 32), np.float32)
    app.active_style = "style-a"
    app.learned = {"wP": [(sil_a, gray)]}
    app._save_learned()
    app.active_style = "style-b"
    app.learned = {"wP": [(sil_b, gray)]}
    app._save_learned()

    folder = app._style_dir()
    stored_a = Templates.load(os.path.join(folder, "style-a.npz"))
    stored_b = Templates.load(os.path.join(folder, "style-b.npz"))
    assert stored_a.data["wP"][0][0][0, 0] == 0.25
    assert stored_b.data["wP"][0][0][0, 0] == 0.75
    app.close()


def test_learn_from_fen_bundled_midgame_sample():
    img = cv2.imread(os.path.join(ROOT, "samples", "game_brown_flipped.png"))
    fen = "r1bqkb1r/pppp1ppp/2n2n2/4p2Q/2B1P3/8/PPPP1PPP/RNB1K1NR"
    app = app_without_engine()
    preview = app.preview_fen(img, fen + " w - - 0 1")
    assert preview["ok"], preview
    r = app.learn_fen(img, fen + " w - - 0 1")
    assert r["ok"], r
    app.board = None
    after = app.analyze(img, side="off")["fen"].split()[0]
    assert after == fen
    bad = app.learn_fen(img, "8/8/8/8/8/8/8/8")
    assert not bad["ok"]


def test_http_smoke():
    img = board_img(START)
    app = app_without_engine()
    srv, port = webapp.make_server(app, 8765)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    try:
        ok, buf = cv2.imencode(".jpg", img)
        assert ok
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/analyze?side=off", buf.tobytes(),
            headers=POST_HEADERS, method="POST")
        with urllib.request.urlopen(req) as response:
            d = json.loads(response.read())
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/") as response:
            page = response.read()
        assert d["found"] and d["fen"].split()[0] == START and b"Share screen" in page
    finally:
        srv.shutdown()
        thread.join(timeout=2)
        srv.server_close()
        app.close()


def test_lan_access_requires_token_and_accepts_phone_upload():
    img = board_img(START)
    app = app_without_engine()
    srv, port = webapp.make_server(app, 0, host="0.0.0.0", access_token="test-phone-token")
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{port}"
    try:
        try:
            urllib.request.urlopen(base + "/")
            raise AssertionError("LAN page was accessible without a token")
        except urllib.error.HTTPError as e:
            assert e.code == 403
        reset = urllib.request.Request(base + "/api/reset", data=b"",
                                       headers=POST_HEADERS, method="POST")
        try:
            urllib.request.urlopen(reset)
            raise AssertionError("LAN reset was accessible without a token")
        except urllib.error.HTTPError as e:
            assert e.code == 403

        opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        page = opener.open(base + "/?token=test-phone-token").read()
        assert b"Choose screenshot" in page
        ok, buf = cv2.imencode(".jpg", img)
        assert ok
        req = urllib.request.Request(base + "/api/analyze?side=off", buf.tobytes(),
                                     headers=POST_HEADERS, method="POST")
        result = json.loads(opener.open(req).read())
        assert result["found"] and result["fen"].split()[0] == START
    finally:
        srv.shutdown()
        srv.server_close()
        app.close()


def test_http_rejects_invalid_and_oversized_content_lengths():
    app = app_without_engine()
    srv, port = webapp.make_server(app, 0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{port}"
    try:
        for length, expected in (("-1", 400), ("invalid", 400),
                                 (str(webapp.MAX_BODY + 1), 413)):
            req = urllib.request.Request(
                base + "/api/analyze",
                data=b"",
                headers={**POST_HEADERS, "Content-Length": length},
                method="POST",
            )
            try:
                urllib.request.urlopen(req)
                raise AssertionError(f"Content-Length {length} should be rejected")
            except urllib.error.HTTPError as e:
                assert e.code == expected, (length, e.code)
    finally:
        srv.shutdown()
        srv.server_close()
        app.close()


def test_http_rejects_oversized_image_dimensions_before_decode():
    def chunk(name, data):
        body = name + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)

    width = webapp.MAX_IMAGE_PIXELS + 1
    header = struct.pack(">IIBBBBB", width, 1, 8, 2, 0, 0, 0)
    image = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header)
             + chunk(b"IDAT", zlib.compress(b"\x00\x00\x00\x00"))
             + chunk(b"IEND", b""))
    app = app_without_engine()
    srv, port = webapp.make_server(app, 0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/analyze",
            data=image,
            headers=POST_HEADERS,
            method="POST",
        )
        try:
            urllib.request.urlopen(req)
            raise AssertionError("Oversized image dimensions should be rejected")
        except urllib.error.HTTPError as e:
            assert e.code == 413
    finally:
        srv.shutdown()
        srv.server_close()
        app.close()


def test_http_rejects_bad_host_origin_and_missing_post_header():
    app = app_without_engine()
    srv, port = webapp.make_server(app, 0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{port}"
    try:
        requests = (
            urllib.request.Request(base + "/api/status", headers={"Host": f"attacker.invalid:{port}"}),
            urllib.request.Request(base + "/api/status", headers={"Origin": f"http://attacker.invalid:{port}"}),
            urllib.request.Request(base + "/api/reset", data=b"", method="POST",
                                   headers={"Host": f"127.0.0.1:{port}"}),
        )
        for request in requests:
            try:
                urllib.request.urlopen(request)
                raise AssertionError("Invalid request should be rejected")
            except urllib.error.HTTPError as error:
                assert error.code == 403
    finally:
        srv.shutdown()
        srv.server_close()
        app.close()


def test_accepted_http_connection_has_body_read_timeout():
    app = app_without_engine()
    srv, port = webapp.make_server(app, 0)
    client = socket.create_connection(("127.0.0.1", port))
    try:
        connection, _ = srv.get_request()
        assert connection.gettimeout() == webapp.SOCKET_TIMEOUT
        connection.close()
    finally:
        client.close()
        srv.server_close()
        app.close()


def test_snapshot_upload_replaces_previous_position_immediately():
    app = app_without_engine()
    start = board_img(START)
    app.analyze(start, side="off")
    current = app.analyze(start, side="off")
    assert current["map"] == app.tracker.map

    puzzle_fen = "5k2/6p1/pb1q3p/2B5/2Q5/7P/P5P1/6K1"
    uploaded = app.analyze(board_img(puzzle_fen), side="off", snapshot=True)

    assert uploaded["found"]
    assert uploaded["map"] != current["map"]
    assert uploaded["map"] == app.tracker.map
    assert uploaded["stm"] is None
    app.close()


def test_web_app_recovers_midgame_turn_after_one_legal_move():
    game = chess.Board()
    for move in ("e2e4", "e7e5", "g1f3", "b8c6"):
        game.push_uci(move)

    def result(position):
        board_map = _board_map(position)
        grid = [[CellInfo(False) for _ in range(8)] for _ in range(8)]
        for r in range(8):
            for c in range(8):
                square = chess.square_name(chess.square(c, 7 - r))
                piece = position.piece_at(chess.square(c, 7 - r))
                if piece:
                    symbol = piece.symbol().upper()
                    grid[r][c] = CellInfo(
                        True, color="w" if piece.color else "b", piece=symbol,
                        conf=0.95, scores={symbol: 0.95, "P" if symbol != "P" else "N": 0.3})
        placement = position.board_fen()
        return {
            "board": Board(0, 0, 512, 512, 1.0, (240, 240, 240), (20, 20, 20)),
            "grid": grid, "map": board_map, "fen": placement + " w - - 0 1",
            "white_bottom": True,
        }

    first, second = result(game), None
    game.push_uci("f1b5")
    second = result(game)
    app = app_without_engine()
    app.tracker.stable = 1
    image = np.zeros((512, 512, 3), np.uint8)
    # no learned styles: switching style id must not re-read the same frame
    with patch("chessvision.webapp.process", side_effect=[first, second]):
        initial = app.analyze(image, side="off", snapshot=True)
        after = app.analyze(image, side="off", snapshot=True)
    assert initial["stm"] is None
    assert after["stm"] == "b"
    app.close()


def test_uncertain_piece_warning_does_not_suppress_suggestion():
    app = app_without_engine()
    app.position.stm = "w"
    board_map = starting_map()
    app._last_grid = [[CellInfo(True, conf=0.51, scores={"P": 0.51, "N": 0.32})]]

    class Engine:
        def submit(self, fen):
            self.fen = fen

        def get(self, fen, timeout=0):
            return {"fen": fen, "from": "e2", "to": "e4", "san": "e4", "cp": 20, "mate": None}

        def close(self):
            pass

    app.engine = Engine()
    best, fen, status = app._suggest(board_map, True, "white")
    assert best and fen
    assert "uncertain" in status and "a8" in status
    app.close()


def test_explicit_wrong_side_never_submits_engine_move():
    app = app_without_engine()
    app.position.stm = "w"
    called = []

    class Engine:
        def submit(self, fen):
            called.append(fen)

        def close(self):
            pass

    app.engine = Engine()
    app._last_grid = [[CellInfo(True, conf=0.95, scores={"P": 0.95, "N": 0.3})]]
    best, fen, status = app._suggest(starting_map(), True, "black")
    assert best is None
    assert "Waiting for the opponent" in status
    assert not called
    app.close()


def test_illegal_side_to_move_position_is_reported():
    app = app_without_engine()
    app.position.stm = "w"
    board_map = starting_map()
    board_map.pop("e1")
    app._last_grid = []

    best, fen, status = app._suggest(board_map, True, "white")
    assert best is None and fen
    assert "Illegal position" in status
    app.close()


def test_square_correction_updates_the_engine_position():
    app = app_without_engine()
    image = board_img(START)
    app.analyze(image, side="off", snapshot=True)
    assert app.correct_square("e2", "Q")["ok"]
    submitted = []

    class Engine:
        def submit(self, fen):
            submitted.append(fen)

        def get(self, fen, timeout=0):
            return {"fen": fen, "from": "d1", "to": "d2", "san": "Qd2", "cp": 20, "mate": None}

        def close(self):
            pass

    app.engine = Engine()
    result = app.analyze(image, side="white", snapshot=True)
    assert result["map"]["e2"] == "Q"
    assert submitted and "Q" in submitted[0].split()[0]
    assert app.manual_overrides["e2"] == "Q"
    app.close()


def test_bottom_side_requires_known_turn_for_still_position():
    app = app_without_engine()
    app._last_grid = [[CellInfo(True, conf=0.95, scores={"P": 0.95, "N": 0.3})]]
    best, fen, status = app._suggest({}, True, "bottom")
    assert best is None and fen is None
    assert "Turn unknown" in status
    app.close()


def test_explicit_colour_waits_for_unknown_turn_instead_of_assuming_it():
    app = app_without_engine()
    app._last_grid = [[CellInfo(True, conf=0.95, scores={"P": 0.95, "N": 0.3})]]
    best, fen, status = app._suggest(starting_map(), True, "white")
    assert best is None and fen is None
    assert status == "Turn unknown - waiting for the next move."
    app.close()


def test_selected_colour_is_assumed_when_joining_midgame():
    app = app_without_engine()
    game = chess.Board()
    for move in ("e2e4", "e7e5", "g1f3"):
        game.push_uci(move)
    board_map = _board_map(game)
    app.position.update(board_map, game.board_fen())
    app._last_grid = []

    best, fen, status = app._suggest(board_map, True, "black")
    assert best is None and fen and fen.split()[1] == "b"
    assert app.position.stm == "b"
    assert app.position.turn_assumed
    assert "Assuming Black to move" in status
    assert "Turn unknown" not in status
    app.close()


def test_snapshot_waits_for_engine_result():
    app = app_without_engine()
    app.position.stm = "w"
    board_map = starting_map()
    app._last_grid = [[CellInfo(True, conf=0.95, scores={"P": 0.95, "N": 0.3})]]

    class DelayedEngine:
        def submit(self, fen):
            self.fen = fen

        def get(self, fen, timeout=0):
            assert timeout == 2
            return {"fen": fen, "from": "e2", "to": "e4", "san": "e4", "cp": 20, "mate": None}

        def close(self):
            pass

    app.engine = DelayedEngine()
    best, fen, status = app._suggest(board_map, True, "white", wait=2)
    assert best and best["san"] == "e4"
    assert fen and not status
    app.close()


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn(); print("ok", name)


def test_hosted_mode_accepts_public_host_behind_https_proxy():
    import http.client

    app = app_without_engine()
    srv, port = webapp.make_server(app, 0, host="0.0.0.0", access_token="hosted-token-1234567",
                                   allowed_hosts=["Chess.Example.com"])
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    def get(path, headers):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        try:
            conn.request("GET", path, headers=headers)
            response = conn.getresponse()
            return response.status, dict(response.getheaders()), response.read()
        finally:
            conn.close()

    public = {"Host": "chess.example.com", "X-Forwarded-Proto": "https"}
    try:
        status, _, body = get("/healthz", {"Host": "internal-probe"})
        assert (status, body) == (200, b"ok")
        assert get("/", {"Host": "evil.example.com"})[0] == 403
        assert get("/", public)[0] == 403                          # token still required
        status, headers, page = get("/?token=hosted-token-1234567", public)
        assert status == 200 and b"Choose screenshot" in page
        cookie = headers["Set-Cookie"]
        assert "HttpOnly" in cookie and "Secure" in cookie
        authed = dict(public, Cookie=cookie.split(";")[0])
        assert get("/api/status", authed)[0] == 200
        assert get("/api/status", dict(authed, Origin="https://chess.example.com"))[0] == 200
        assert get("/api/status", dict(authed, Origin="https://evil.example.com"))[0] == 403
        assert get("/api/status", dict(authed, Host="chess.example.com:8443"))[0] == 403
    finally:
        srv.shutdown()
        srv.server_close()
        app.close()


def test_token_with_plus_sign_is_accepted_and_form_is_shown():
    import http.client

    token = "abc+def/ghi=jklmnopq"
    app = app_without_engine()
    srv, port = webapp.make_server(app, 0, host="0.0.0.0", access_token=token,
                                   allowed_hosts=["chess.example.com"])
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    def get(path):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        try:
            conn.request("GET", path, headers={"Host": "chess.example.com"})
            response = conn.getresponse()
            return response.status, response.read()
        finally:
            conn.close()

    try:
        status, body = get("/")
        assert status == 403 and b'name="token"' in body
        assert get("/?token=abc+def/ghi=jklmnopq")[0] == 200          # pasted raw
        assert get("/?token=abc%2Bdef%2Fghi%3Djklmnopq")[0] == 200    # submitted by the form
        assert get("/?token=abc%20def/ghi=jklmnopq")[0] == 403
    finally:
        srv.shutdown()
        srv.server_close()
        app.close()


def test_extension_uses_bearer_token_and_extension_origin():
    import http.client

    def run(token, host, allowed):
        app = app_without_engine()
        srv, port = webapp.make_server(app, 0, host="0.0.0.0" if token else "127.0.0.1",
                                       access_token=token, allowed_hosts=allowed)
        threading.Thread(target=srv.serve_forever, daemon=True).start()

        def status(headers, method="GET", path="/api/status"):
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            try:
                conn.request(method, path, body=b"" if method == "POST" else None,
                             headers=dict({"Host": host or f"localhost:{port}"}, **headers))
                response = conn.getresponse()
                response.read()
                return response.status
            finally:
                conn.close()
        return app, srv, status

    ext = {"Origin": "chrome-extension://abcdefghijklmnop"}
    app, srv, status = run("ext-token-123456789", "chess.example.com", ["chess.example.com"])
    try:
        assert status(ext) == 403                                          # no token
        assert status(dict(ext, Authorization="Bearer wrong-token-000000")) == 403
        good = dict(ext, Authorization="Bearer ext-token-123456789")
        assert status(good) == 200
        assert status(dict(good, **POST_HEADERS), "POST", "/api/reset?which=learned") == 200
        assert status({"Origin": "https://evil.example.com",
                       "Authorization": "Bearer ext-token-123456789"}) == 403
    finally:
        srv.shutdown(); srv.server_close(); app.close()

    app, srv, status = run(None, None, [])                                # local, no token
    try:
        assert status(ext) == 200
    finally:
        srv.shutdown(); srv.server_close(); app.close()
