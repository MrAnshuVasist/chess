import http.cookiejar
import io
import json
import signal
import threading
import urllib.error
import urllib.request
from email.message import Message
from types import SimpleNamespace
from unittest.mock import PropertyMock, patch

from chessvision import webapp


POST_HEADERS = {"X-Requested-With": "ChessBoardReader"}


class FakeProcess:
    def __init__(self):
        self.stdout = io.StringIO()
        self.returncode = None
        self.signals = []

    def poll(self):
        return self.returncode

    def send_signal(self, value):
        self.signals.append(value)
        self.returncode = 0

    def wait(self, timeout=None):
        return self.returncode


def test_overlay_launches_existing_mac_command_and_stops_cleanly():
    process = FakeProcess()
    with patch.object(webapp.App, "overlay_supported",
                      new_callable=PropertyMock, return_value=True):
        with patch("chessvision.engine.find_stockfish", return_value=None):
            app = webapp.App()
        try:
            with patch("chessvision.webapp.subprocess.Popen", return_value=process) as popen:
                started = app.start_overlay()
                command = popen.call_args.args[0]
                assert command[-4:] == ["overlay", "--side", "bottom", "--panel"]
                assert popen.call_args.kwargs["start_new_session"]
                assert started["running"]
                assert app.overlay_status()["running"]

                stopped = app.stop_overlay()
                assert process.signals == [signal.SIGINT]
                assert not stopped["running"]
        finally:
            app.close()


def test_overlay_controls_are_limited_to_localhost():
    handler = object.__new__(webapp.Handler)
    handler.client_address = ("192.168.1.40", 54321)
    handler.headers = Message()
    handler.headers["Host"] = "localhost:8765"
    handler.server = SimpleNamespace(server_port=8765)
    assert not handler._local_overlay_request()

    handler.client_address = ("127.0.0.1", 54321)
    assert handler._local_overlay_request()


def test_overlay_api_explains_mac_limit_and_rejects_bad_side():
    with patch.object(webapp.App, "overlay_supported",
                      new_callable=PropertyMock, return_value=False):
        with patch("chessvision.engine.find_stockfish", return_value=None):
            app = webapp.App()
        server, port = webapp.make_server(app, 0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{port}"
        try:
            with urllib.request.urlopen(base + "/api/overlay/status") as response:
                status = json.loads(response.read())
            assert not status["supported"] and status["local_control"]
            assert status["engine_available"] == (app.engine is not None)

            invalid = urllib.request.Request(
                base + "/api/overlay/start?side=invalid", data=b"",
                headers=POST_HEADERS, method="POST",
            )
            try:
                urllib.request.urlopen(invalid)
                raise AssertionError("Invalid overlay side should be rejected.")
            except urllib.error.HTTPError as error:
                assert error.code == 400

            unsupported = urllib.request.Request(
                base + "/api/overlay/start?side=bottom", data=b"",
                headers=POST_HEADERS, method="POST",
            )
            try:
                urllib.request.urlopen(unsupported)
                raise AssertionError("Overlay start should fail clearly off macOS.")
            except urllib.error.HTTPError as error:
                assert error.code == 501
        finally:
            server.shutdown()
            thread.join(timeout=2)
            server.server_close()
            app.close()


def test_phone_access_qr_is_local_and_requires_lan_mode():
    with patch("chessvision.engine.find_stockfish", return_value=None):
        app = webapp.App()
    server, port = webapp.make_server(app, 0, host="0.0.0.0", access_token="phone-token")
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{port}"
    try:
        with patch("chessvision.webapp._lan_ipv4", return_value="192.168.1.25"):
            with urllib.request.urlopen(base + "/api/phone-access") as response:
                access = json.loads(response.read())
            assert access == {
                "available": True,
                "url": f"http://192.168.1.25:{port}/?token=phone-token",
            }

            with urllib.request.urlopen(base + "/api/phone-access/qr.png") as response:
                assert response.headers["Content-Type"] == "image/png"
                assert response.read().startswith(b"\x89PNG\r\n\x1a\n")
    finally:
        server.shutdown()
        thread.join(timeout=2)
        server.server_close()
        app.close()

    with patch("chessvision.engine.find_stockfish", return_value=None):
        app = webapp.App()
    server, port = webapp.make_server(app, 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/phone-access") as response:
            access = json.loads(response.read())
        assert not access["available"]
        assert "0.0.0.0" in access["message"]
    finally:
        server.shutdown()
        thread.join(timeout=2)
        server.server_close()
        app.close()


def test_phone_access_keeps_tokenized_url_after_authentication():
    with patch("chessvision.engine.find_stockfish", return_value=None):
        app = webapp.App()
    server, port = webapp.make_server(app, 0, access_token="phone-token")
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{port}/?token=phone-token"
    cookie_jar = http.cookiejar.CookieJar()

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            return None

    opener = urllib.request.build_opener(
        NoRedirect(), urllib.request.HTTPCookieProcessor(cookie_jar))
    try:
        with opener.open(url) as response:
            page = response.read()
        assert response.status == 200
        assert response.geturl() == url
        assert b"ChessVision" in page
        assert any(cookie.name == "chess_access" for cookie in cookie_jar)
        with opener.open(f"http://127.0.0.1:{port}/api/status") as response:
            assert response.status == 200
    finally:
        server.shutdown()
        thread.join(timeout=2)
        server.server_close()
        app.close()
