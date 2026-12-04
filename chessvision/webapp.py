"""Local web app: open http://localhost:8000, share any tab/window/screen that shows a chess
board, and the page reads the position and shows the best move.

The browser captures the screen (getDisplayMedia) and sends frames to this tiny server,
which runs the same detector as the CLI. Only the Python standard library is used for HTTP.
"""
from __future__ import annotations

import base64
import io
import ipaddress
import json
import os
import secrets
import signal
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from collections import deque
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

import cv2
import chess
import hashlib
import numpy as np
from PIL import Image, UnidentifiedImageError

from .board_detector import rectify_board_photo
from .game_library import GameLibrary, analyze_game
from .overlay_state import OverlayPosition, describe_invalid_position
from .pieces import (CUSTOM_TEMPLATES, GENERIC_TEMPLATES, LEARNED_TEMPLATES, Templates,
                     calibrate, learn_from_fen, looks_like_start)
from .pipeline import process
from .position import lichess_url, square_name, square_to_cell, to_board_map, to_fen
from .tracker import START_PLACEMENT, Tracker

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WEB_DIR = os.path.join(ROOT, "web")
LEARNED = LEARNED_TEMPLATES
MIN_TOKEN_LENGTH = 16
MAX_BODY = 25 * 1024 * 1024
MAX_IMAGE_PIXELS = 40_000_000
POST_HEADER = "X-Requested-With"
POST_HEADER_VALUE = "ChessBoardReader"
SOCKET_TIMEOUT = 10
LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1"})
EXTENSION_SCHEMES = frozenset({"chrome-extension", "moz-extension", "safari-web-extension"})

_TEMPLATE_FILES: dict[str, tuple[int, Templates | None]] = {}


def _load_templates_cached(path: str) -> Templates | None:
    """Load a template file once and reuse it until the file changes on disk."""
    try:
        mtime = os.stat(path).st_mtime_ns
    except OSError:
        _TEMPLATE_FILES.pop(path, None)
        return None
    cached = _TEMPLATE_FILES.get(path)
    if cached and cached[0] == mtime:
        return cached[1]
    templates = Templates.load(path)
    _TEMPLATE_FILES[path] = (mtime, templates)
    return templates


class App:
    """All state of the single local user: learned pieces, tracker, engine."""

    def __init__(self, stockfish=None, think=0.4, threads=2, stable=2):
        self.lock = threading.RLock()
        self.board = None
        self.wb = None
        self.flip_n = 0
        self.tracker = Tracker(stable)
        self.position = OverlayPosition()
        self.manual_overrides: dict[str, str | None] = {}
        self.auto_cool = 0.0
        self.learned_styles: dict[str, dict] = {}
        self.active_style = None
        self.learned: dict = {}
        self._built = None            # (generic, custom, learned) objects the templates came from
        self._last_grid = []
        if os.path.exists(LEARNED):
            self.learned_styles["legacy"] = Templates.load(LEARNED).data
        style_dir = self._style_dir()
        if os.path.isdir(style_dir):
            for name in os.listdir(style_dir):
                if name.endswith(".npz"):
                    self.learned_styles[name[:-4]] = Templates.load(
                        os.path.join(style_dir, name)).data
        self._rebuild(self.active_style)
        self.engine, self.engine_msg = None, ""
        self.stockfish_path = None
        self.games = GameLibrary()
        self.overlay_lock = threading.RLock()
        self.overlay_process = None
        self.overlay_output = deque(maxlen=40)
        self._start_engine(stockfish, think, threads)

    # ---------------- setup ----------------
    @staticmethod
    def _style_dir():
        return os.path.join(os.path.dirname(LEARNED), "learned_styles")

    @staticmethod
    def _style_id(board):
        palette = bytes(int(np.clip(round(v / 16) * 16, 0, 255))
                        for color in (board.light, board.dark) for v in color)
        return hashlib.sha256(palette).hexdigest()[:16]

    def _rebuild(self, style=None) -> bool:
        """Rebuild the active templates; returns False when nothing they depend on changed."""
        base = _load_templates_cached(GENERIC_TEMPLATES)
        custom = _load_templates_cached(CUSTOM_TEMPLATES)
        data = self.learned_styles.get(style)
        if data is None and set(self.learned_styles) <= {"legacy"}:
            data = self.learned_styles.get("legacy")
        data = data or {}
        self.learned = data
        key = (base, custom, data or None)
        if self._built is not None and all(a is b for a, b in zip(self._built, key)):
            return False
        self._built = key
        learned = Templates(data, "learned") if data else None
        source = "learned" if learned else "custom" if custom else "generic"
        self.templates = Templates.merge(
            [template for template in (base, custom, learned) if template is not None],
            source,
        )
        return True

    def _save_learned(self):
        if self.learned:
            os.makedirs(self._style_dir(), exist_ok=True)
            path = os.path.join(self._style_dir(), f"{self.active_style}.npz")
            Templates(self.learned, "learned").save(path)
            self.learned_styles[self.active_style] = self.learned
            # Keep the legacy location populated for existing installs and integrations.
            Templates(self.learned, LEARNED).save(LEARNED)

    def _activate_style(self, style) -> bool:
        """Switch piece style; True when the active templates actually changed."""
        if self.active_style == style:
            return False
        self.active_style = style
        return self._rebuild(style)

    @staticmethod
    def _merge_samples(current, additions, cap=30):
        merged = {key: list(values) for key, values in current.items()}
        for key, samples in additions.items():
            target = merged.setdefault(key, [])
            for sample in samples:
                if not any(np.array_equal(sample[0], old[0])
                           and np.array_equal(sample[1], old[1]) for old in target):
                    target.append(sample)
            merged[key] = target[-cap:]
        return merged

    def _start_engine(self, stockfish, think, threads):
        try:
            from .engine import EngineAnalyzer, find_stockfish
        except ImportError:
            self.engine_msg = "Move hints need the 'chess' package: pip install chess"
            return
        path = find_stockfish(stockfish)
        self.stockfish_path = path
        if not path:
            requested = stockfish or os.environ.get("STOCKFISH")
            if requested:
                self.engine_msg = f"Stockfish is not an executable file: {os.path.expanduser(requested)}"
            else:
                self.engine_msg = ("Stockfish not found. Install it or start with "
                                   "--stockfish PATH; move hints will be disabled.")
            return
        try:
            self.engine = EngineAnalyzer(path, think, threads)
            self.engine_msg = f"Stockfish: {os.path.basename(path)}"
        except Exception as e:
            self.engine_msg = f"Stockfish failed to start: {e}"

    def review_game(self, game_id):
        cached = self.games.get_review(game_id)
        if cached is not None:
            return cached
        if self.stockfish_path is None:
            raise RuntimeError("Install Stockfish to review games and create puzzles.")
        game = self.games.get_game(game_id)
        review = analyze_game(game_id, game, self.stockfish_path)
        self.games.save_review(game_id, review)
        return review

    def close(self):
        self.stop_overlay()
        if self.engine:
            self.engine.close()

    @property
    def overlay_supported(self):
        return sys.platform == "darwin"

    def overlay_status(self):
        if not self.overlay_supported:
            return {"supported": False, "running": False,
                    "message": "The on-screen overlay is available only on macOS."}
        with self.overlay_lock:
            process = self.overlay_process
            output = list(self.overlay_output)
        if process is None:
            return {"supported": True, "running": False, "message": "Overlay is stopped."}
        exit_code = process.poll()
        if exit_code is None:
            return {"supported": True, "running": True, "message": "On-screen overlay is running."}
        with self.overlay_lock:
            if self.overlay_process is process:
                self.overlay_process = None
            output = list(self.overlay_output)
        message = f"Overlay stopped unexpectedly (exit code {exit_code})."
        if output:
            message += " " + " ".join(output[-5:])
        return {"supported": True, "running": False, "message": message}

    def _read_overlay_output(self, process):
        if process.stdout is None:
            return
        for line in process.stdout:
            text = line.strip()
            if text:
                with self.overlay_lock:
                    self.overlay_output.append(text)

    def start_overlay(self, side="bottom"):
        if side not in ("off", "bottom", "white", "black"):
            raise ValueError("Choose bottom, White, Black, or Off.")
        if not self.overlay_supported:
            raise RuntimeError("The on-screen overlay is available only on macOS.")
        with self.overlay_lock:
            if self.overlay_process and self.overlay_process.poll() is None:
                return {"ok": True, "running": True, "message": "On-screen overlay is already running."}
            self.overlay_output.clear()
            command = [sys.executable, "-u", os.path.join(ROOT, "main.py"),
                       "overlay", "--side", side, "--panel"]
            if self.stockfish_path:
                command.extend(["--stockfish", self.stockfish_path])
            try:
                process = subprocess.Popen(
                    command, cwd=ROOT, stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                    bufsize=1, start_new_session=True)
            except OSError as error:
                raise RuntimeError(f"Could not start the on-screen overlay: {error}") from error
            self.overlay_process = process
            threading.Thread(target=self._read_overlay_output, args=(process,), daemon=True).start()
        return {"ok": True, "running": True,
                "message": "On-screen overlay starting. Use its small panel to choose a side."}

    def stop_overlay(self):
        with self.overlay_lock:
            process = self.overlay_process
            if process is None:
                return {"ok": True, "running": False, "message": "Overlay is already stopped."}
            if process.poll() is not None:
                self.overlay_process = None
                return {"ok": True, "running": False, "message": "On-screen overlay has stopped."}
            try:
                process.send_signal(signal.SIGINT)
            except ProcessLookupError:
                pass
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            process.terminate()
            try:
                process.wait(timeout=1)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        with self.overlay_lock:
            if self.overlay_process is process:
                self.overlay_process = None
        return {"ok": True, "running": False, "message": "On-screen overlay stopped."}

    # ---------------- analysis ----------------
    def _orientation(self, res, orient):
        if orient == "white":
            self.wb, self.flip_n = True, 0
        elif orient == "black":
            self.wb, self.flip_n = False, 0
        else:
            det = res["white_bottom"]
            n = sum(1 for row in res["grid"] for i in row if i.occupied)
            if self.wb is None:
                self.wb = det
            elif det != self.wb and n >= 28:           # only trust auto-detection near the start
                self.flip_n += 1
                if self.flip_n >= 3:
                    self.wb, self.flip_n = det, 0
            else:
                self.flip_n = 0
        return self.wb

    def _maybe_autocalibrate(self, img, res) -> bool:
        """Starting position on screen but misread -> learn this site's piece style."""
        if time.time() < self.auto_cool or not looks_like_start(res["grid"]):
            return False
        if res["fen"].split()[0] == START_PLACEMENT:
            return False
        self.auto_cool = time.time() + 10
        try:
            t, _ = calibrate(img, res["board"])
        except ValueError:
            return False
        self.learned = self._merge_samples(self.learned, t.data)
        self._save_learned()
        self._rebuild(self.active_style)
        self.tracker.reset()
        self.position.reset()
        return True

    def _suggest(self, cur_map, wb, side_opt, wait=0, assume_castling=True):
        if side_opt == "off":
            return None, None, "Hints are off."
        side = {"white": "w", "black": "b"}.get(side_opt, "w" if wb else "b")
        name = "White" if side == "w" else "Black"
        if self.position.stm is None or self.position.turn_assumed:
            self.position.assume_turn(side)
        if self.position.stm is None:
            return None, None, "Turn unknown - waiting for the next move."
        assumption_note = (
            f"Assuming {name} to move; verify the selected turn. "
            if self.position.turn_assumed else ""
        )
        uncertain = []
        for r, row in enumerate(self._last_grid):
            for c, info in enumerate(row):
                if not info.occupied:
                    continue
                scores = sorted((info.scores or {}).values(), reverse=True)
                if (getattr(info, "forced", False) or len(scores) < 2 or info.conf < 0.55
                        or scores[0] - scores[1] < 0.12):
                    uncertain.append(square_name(r, c, wb))
        if self.position.stm != side:
            fen = self.position.fen(cur_map, self.position.stm,
                                    assume_castling=assume_castling)
            return None, fen, "Waiting for the opponent's move..."
        fen = self.position.fen(cur_map, side, assume_castling=assume_castling)
        try:
            position = chess.Board(fen)
        except ValueError as exc:
            return None, fen, f"{assumption_note}Illegal position for {side}: {exc}"
        if not position.is_valid():
            return None, fen, (
                f"{assumption_note}Illegal position for {side}: "
                f"{describe_invalid_position(position)}"
            )
        if self.engine is None:
            status = assumption_note + self.engine_msg
            if uncertain:
                status += f" Warning: uncertain pieces on {', '.join(uncertain)}."
            return None, fen, status
        self.engine.submit(fen)
        r = self.engine.get(fen, timeout=wait)
        if r is None:
            status = assumption_note + "Thinking..."
            if uncertain:
                status += f" Warning: uncertain pieces on {', '.join(uncertain)}."
            return None, fen, status
        if "error" in r:
            return None, fen, (
                f"{assumption_note}{r['error']} - the board may be misread "
                "(see 'Pieces look wrong?')"
            )
        status = assumption_note
        if uncertain:
            status += f"Warning: uncertain pieces on {', '.join(uncertain)}."
        return r, fen, status

    def analyze(self, img, side="bottom", orient="auto", snapshot=False,
                assume_castling=True) -> dict:
        with self.lock:
            res = process(img, self.templates, "auto", self.board)
            if res is None:
                self.board, self.wb = None, None
                return {"found": False, "status": "I cannot see a chess board on the shared screen."}
            style = self._style_id(res["board"])
            if self._activate_style(style):
                res = process(img, self.templates, "auto", res["board"])
                if res is None:
                    return {"found": False, "status": "Board lost while selecting piece style."}
            notes = []
            if self._maybe_autocalibrate(img, res):
                res = process(img, self.templates, "auto", None)
                if res is None:
                    return {"found": False, "status": "Board lost after learning, try again."}
                notes.append("Learned this site's piece style from the starting position.")
            self.board = res["board"]
            wb = self._orientation(res, orient)
            if wb != res["white_bottom"]:
                res["white_bottom"] = wb
                res["map"] = to_board_map(res["grid"], wb)
            placement = to_fen(res["map"]).split()[0]
            old_placement = self.tracker.placement
            accepted = self.tracker.update(res["map"], placement, stable=1 if snapshot else None)
            if accepted:
                if old_placement is not None and old_placement != placement:
                    self.manual_overrides.clear()
                self.position.update(res["map"], placement)
            cur_map = dict(self.position.map or res["map"])
            for square, piece in self.manual_overrides.items():
                if piece is None:
                    cur_map.pop(square, None)
                else:
                    cur_map[square] = piece
                r, c = square_to_cell(square, wb)
                info = res["grid"][r][c]
                info.occupied = piece is not None
                info.color = ("w" if piece.isupper() else "b") if piece else None
                info.piece = piece.upper() if piece else None
                info.conf = 1.0
                info.forced = False
                info.scores = ({info.piece: 1.0,
                                next((p for p in "PNBRQK" if p != info.piece), "P"): 0.0}
                               if piece else None)
            self._last_grid = res["grid"]

            b = res["board"]
            if self.tracker.pending is not None and not snapshot:
                best, fen, status = None, None, "Waiting for the board position to stay still..."
            else:
                best, fen, status = self._suggest(
                    cur_map, wb, side, wait=2 if snapshot else 0,
                    assume_castling=assume_castling)
            arrow, best_out = None, None
            if best:
                from .engine import eval_text, white_share

                def center(sq):
                    r, c = square_to_cell(sq, wb)
                    x, y, w, h = b.cell_rect(r, c)
                    return x + w / 2, y + h / 2

                (x1, y1), (x2, y2) = center(best["from"]), center(best["to"])
                arrow = [round(x1), round(y1), round(x2), round(y2)]
                best_out = {"san": best["san"], "from": best["from"], "to": best["to"],
                            "eval": eval_text(best), "share": white_share(best)}
            changed = []
            for sq in sorted(self.position.changed):
                r, c = square_to_cell(sq, wb)
                changed.append(list(b.cell_rect(r, c)))
            if fen is None:
                if self.position.stm is not None:
                    fen = self.position.fen(cur_map, self.position.stm,
                                            assume_castling=assume_castling)
                elif side == "off":
                    fen = self.position.fen(cur_map, "w",
                                            assume_castling=assume_castling)
            return {
                "found": True,
                "board": {"x": b.x, "y": b.y, "w": b.w, "h": b.h},
                "img": {"w": int(img.shape[1]), "h": int(img.shape[0])},
                "white_bottom": bool(wb),
                "map": cur_map,
                "fen": fen,
                "stm": self.position.stm,
                "castling_assumed": self.position.castling_assumed and assume_castling,
                "changed": changed,
                "changed_names": sorted(self.position.changed),
                "arrow": arrow,
                "best": best_out,
                "status": status,
                "notes": notes,
                "lichess": lichess_url(fen) if fen else None,
                "pieces": self.templates.source,
                "engine": self.engine_msg,
            }

    # ---------------- teaching ----------------
    def correct_square(self, square, piece):
        try:
            square = chess.square_name(chess.parse_square(square.lower()))
        except (AttributeError, ValueError):
            return {"ok": False, "message": "Square must be a1 through h8."}
        if piece not in (None, "", *"PNBRQKpnbrqk"):
            return {"ok": False, "message": "Piece must be empty or a chess piece symbol."}
        with self.lock:
            self.manual_overrides[square] = piece or None
            return {"ok": True, "message": f"Correction saved for {square}."}

    def learn_start(self, img) -> dict:
        with self.lock:
            res = process(img, self.templates, "auto", None)
            if res is None:
                return {"ok": False, "message": "I cannot see a chess board."}
            self._activate_style(self._style_id(res["board"]))
            try:
                t, wb = calibrate(img, res["board"])
            except ValueError as e:
                return {"ok": False, "message": str(e)}
            self.learned = self._merge_samples(self.learned, t.data)
            self._save_learned()
            self._rebuild(self.active_style)
            self.tracker.reset()
            self.position.reset()
            return {"ok": True, "message": "Learned the pieces from the starting position."}

    def learn_fen(self, img, fen) -> dict:
        with self.lock:
            res = process(img, self.templates, "auto", None)
            if res is None:
                return {"ok": False, "message": "I cannot see a chess board."}
            self._activate_style(self._style_id(res["board"]))
            try:
                data, wb, n = learn_from_fen(img, res["board"], fen, self.learned)
            except ValueError as e:
                return {"ok": False, "message": str(e)}
            self.learned = data
            self._save_learned()
            self._rebuild(self.active_style)
            self.tracker.reset()
            self.position.reset()
            return {"ok": True, "message": f"Learned {n} pieces from this position."}

    def preview_fen(self, img, fen) -> dict:
        with self.lock:
            res = process(img, self.templates, "auto", None)
            if res is None:
                return {"ok": False, "message": "I cannot see a chess board."}
            self._activate_style(self._style_id(res["board"]))
            try:
                _data, _wb, count = learn_from_fen(img, res["board"], fen, self.learned)
            except ValueError as exc:
                return {"ok": False, "message": str(exc)}
            return {"ok": True, "message": f"Preview: {count} piece samples will be learned.",
                    "placement": fen.split()[0], "samples": count}

    def forget(self, which="learned") -> dict:
        with self.lock:
            targets = {"learned": (LEARNED,), "custom": (CUSTOM_TEMPLATES,)}
            if which not in targets:
                return {"ok": False, "message": "Choose learned or custom templates to forget."}
            for path in targets[which]:
                if os.path.exists(path):
                    os.remove(path)
            if which == "learned":
                self.learned_styles.clear()
                self.learned = {}
                if os.path.isdir(self._style_dir()):
                    for name in os.listdir(self._style_dir()):
                        if name.endswith(".npz"):
                            os.remove(os.path.join(self._style_dir(), name))
            self._rebuild(self.active_style)
            self.tracker.reset()
            self.position.reset()
            return {"ok": True, "message": f"Forgot {which} piece templates."}


# --------------------------------------------------------------------------
# HTTP
# --------------------------------------------------------------------------
class Handler(BaseHTTPRequestHandler):
    app: App = None
    access_token: str | None = None
    allowed_hosts: frozenset = frozenset()   # public host names when served behind a proxy

    def log_message(self, *a):
        pass

    def _bearer_authorized(self) -> bool:
        """Token sent as `Authorization: Bearer ...` (the browser extension uses this)."""
        if self.access_token is None:
            return False
        scheme, _, value = self.headers.get("Authorization", "").partition(" ")
        return (scheme.lower() == "bearer"
                and secrets.compare_digest(value.strip().encode(), self.access_token.encode()))

    def _authorized(self) -> bool:
        if self.access_token is None:
            return True
        if self._bearer_authorized():
            return True
        cookies = SimpleCookie()
        try:
            cookies.load(self.headers.get("Cookie", ""))
        except CookieError:
            return False
        cookie = cookies.get("chess_access")
        return bool(cookie and secrets.compare_digest(cookie.value, self.access_token))

    def _valid_request_origin(self) -> bool:
        raw_host = self.headers.get("Host", "")
        try:
            host_url = urlparse("//" + raw_host)
            host_name, host_port = host_url.hostname, host_url.port
        except ValueError:
            return False
        public = bool(host_name) and host_name in self.allowed_hosts
        if public:
            # A hosting proxy forwards the public name, usually without a port.
            if host_port not in (None, 80, 443, self.server.server_port):
                return False
        elif host_port != self.server.server_port:
            return False
        # Only probe the network address when the request is not for a loopback name.
        elif host_name not in LOOPBACK_HOSTS and (not host_name or host_name != _lan_ipv4()):
            return False
        origin = self.headers.get("Origin")
        if not origin:
            return True
        parsed = urlparse(origin)
        if parsed.scheme in EXTENSION_SCHEMES:
            # The board-hints extension: it needs the token, except on a local-only server.
            # (A header token cannot be forged cross-site, unlike a cookie.)
            if self.access_token is None:
                return host_name in LOOPBACK_HOSTS
            return self._bearer_authorized()
        schemes = ("http", "https") if public else ("http",)
        try:
            return (parsed.scheme in schemes and parsed.hostname == host_name
                    and parsed.port == host_port and not parsed.username and not parsed.password)
        except ValueError:
            return False

    def _request_allowed(self, post=False) -> bool:
        if not self._valid_request_origin():
            self._json({"error": "invalid Host or Origin"}, 403)
            return False
        if post and self.headers.get(POST_HEADER) != POST_HEADER_VALUE:
            self._json({"error": f"{POST_HEADER} header required"}, 403)
            return False
        return True

    def _local_overlay_request(self) -> bool:
        try:
            client_ip = ipaddress.ip_address(self.client_address[0])
            host = urlparse("//" + self.headers.get("Host", ""))
            return (client_ip.is_loopback and host.hostname in LOOPBACK_HOSTS
                    and host.port == self.server.server_port)
        except (TypeError, ValueError):
            return False

    def _behind_https(self) -> bool:
        return (bool(self.allowed_hosts)
                and self.headers.get("X-Forwarded-Proto", "").split(",")[0].strip() == "https")

    def _phone_access_url(self) -> str | None:
        if not self.access_token or self.allowed_hosts:
            return None
        host = self.server.server_address[0]
        if host == "0.0.0.0":
            host = _lan_ipv4()
        if not host:
            return None
        try:
            if ipaddress.ip_address(host).is_loopback:
                return None
        except ValueError:
            pass
        return f"http://{host}:{self.server.server_port}/?token={self.access_token}"

    def _send(self, code, body: bytes, ctype="application/json"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj).encode())

    def do_GET(self):
        if urlparse(self.path).path == "/healthz":     # for hosting health checks: no data exposed
            return self._send(200, b"ok", "text/plain; charset=utf-8")
        if not self._request_allowed():
            return
        parsed = urlparse(self.path)
        path = parsed.path
        parts = path.strip("/").split("/")
        q = parse_qs(parsed.query, keep_blank_values=True)
        if path in ("/", "/index.html"):
            if self.access_token is not None and not self._authorized():
                supplied = _query_token(parsed.query)
                if not secrets.compare_digest(supplied.encode(), self.access_token.encode()):
                    return self._send(403, TOKEN_PAGE, "text/html; charset=utf-8")
                with open(os.path.join(WEB_DIR, "index.html"), "rb") as f:
                    body = f.read()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                secure = "; Secure" if self._behind_https() else ""
                self.send_header("Set-Cookie",
                                 f"chess_access={self.access_token}; HttpOnly; SameSite=Strict; "
                                 f"Path=/{secure}")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)
                return
            with open(os.path.join(WEB_DIR, "index.html"), "rb") as f:
                self._send(200, f.read(), "text/html; charset=utf-8")
        elif path == "/api/status":
            if not self._authorized():
                return self._json({"error": "LAN access token required"}, 403)
            self._json({"engine": self.app.engine_msg, "pieces": self.app.templates.source})
        elif path == "/api/overlay/status":
            if not self._authorized():
                return self._json({"error": "LAN access token required"}, 403)
            status = self.app.overlay_status()
            status["local_control"] = self._local_overlay_request()
            status["engine_available"] = self.app.engine is not None
            self._json(status)
        elif path in ("/api/phone-access", "/api/phone-access/qr.png"):
            if not self._local_overlay_request():
                return self._json(
                    {"error": "Phone access details are only available on this computer."}, 403)
            phone_url = self._phone_access_url()
            if path == "/api/phone-access":
                if phone_url:
                    return self._json({"available": True, "url": phone_url})
                message = (
                    "Phone access is off. Start with ./start.sh web --host 0.0.0.0."
                    if not self.access_token or self.allowed_hosts
                    else "Could not find a network address. Connect this computer to Wi-Fi and reload."
                )
                return self._json({
                    "available": False,
                    "message": message,
                })
            if not phone_url:
                return self._json({"error": "Phone access is not enabled."}, 409)
            import qrcode
            image = qrcode.make(phone_url)
            output = io.BytesIO()
            image.save(output, format="PNG")
            self._send(200, output.getvalue(), "image/png")
        elif path == "/api/games":
            if not self._authorized():
                return self._json({"error": "LAN access token required"}, 403)
            self._json({"games": self.app.games.list_games()})
        elif path == "/api/openings":
            if not self._authorized():
                return self._json({"error": "LAN access token required"}, 403)
            self._json({"openings": self.app.games.opening_stats()})
        elif path == "/api/puzzles":
            if not self._authorized():
                return self._json({"error": "LAN access token required"}, 403)
            self._json({"puzzles": self.app.games.list_puzzles()})
        elif len(parts) == 4 and parts[:2] == ["api", "games"] and parts[3] == "export":
            if not self._authorized():
                return self._json({"error": "LAN access token required"}, 403)
            game_id = parts[2]
            try:
                pgn = self.app.games.get_pgn(game_id, q.get("annotated", ["0"])[0] == "1")
            except KeyError as error:
                return self._json({"error": str(error)}, 404)
            except ValueError as error:
                return self._json({"error": str(error)}, 400)
            self._send(200, pgn.encode("utf-8"), "application/x-chess-pgn; charset=utf-8")
        else:
            self._send(404, b"not found", "text/plain")

    def do_POST(self):
        if not self._request_allowed(post=True):
            return
        if not self._authorized():
            return self._json({"error": "LAN access token required"}, 403)
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query, keep_blank_values=True).items()}
        if u.path in ("/api/overlay/start", "/api/overlay/stop") and not self._local_overlay_request():
            return self._json({"error": "Use the localhost page on this Mac to control the overlay."}, 403)
        if self.headers.get("Transfer-Encoding") is not None:
            return self._json({"error": "transfer encoding is not supported"}, 400)
        raw_length = self.headers.get("Content-Length", "0")
        if not raw_length.isdecimal():
            return self._json({"error": "invalid content length"}, 400)
        n = int(raw_length)
        if n > MAX_BODY:
            return self._json({"error": "too big"}, 413)
        body = self.rfile.read(n) if n else b""
        if len(body) != n:
            return self._json({"error": "incomplete request body"}, 400)
        try:
            if u.path == "/api/overlay/start":
                try:
                    return self._json(self.app.start_overlay(q.get("side", "bottom")))
                except ValueError as error:
                    return self._json({"error": str(error)}, 400)
                except RuntimeError as error:
                    code = 501 if not self.app.overlay_supported else 503
                    return self._json({"error": str(error)}, code)
            if u.path == "/api/overlay/stop":
                return self._json(self.app.stop_overlay())
            if u.path == "/api/games":
                try:
                    payload = json.loads(body.decode("utf-8"))
                    if not isinstance(payload, dict) or not isinstance(payload.get("pgn"), str):
                        raise ValueError("Send PGN text in a 'pgn' field.")
                    return self._json(self.app.games.import_pgn(payload["pgn"]), 201)
                except (UnicodeDecodeError, json.JSONDecodeError) as error:
                    return self._json({"error": f"Invalid PGN request: {error}"}, 400)
                except ValueError as error:
                    return self._json({"error": str(error)}, 400)
            parts = u.path.strip("/").split("/")
            if len(parts) == 4 and parts[:2] == ["api", "games"] and parts[3] == "review":
                try:
                    return self._json(self.app.review_game(parts[2]))
                except KeyError as error:
                    return self._json({"error": str(error)}, 404)
                except ValueError as error:
                    return self._json({"error": str(error)}, 400)
                except RuntimeError as error:
                    return self._json({"error": str(error)}, 503)
            if len(parts) == 4 and parts[:2] == ["api", "games"] and parts[3] == "delete":
                try:
                    self.app.games.delete_game(parts[2])
                    return self._json({"ok": True})
                except KeyError as error:
                    return self._json({"error": str(error)}, 404)
                except ValueError as error:
                    return self._json({"error": str(error)}, 400)
            if len(parts) == 4 and parts[:2] == ["api", "puzzles"] and parts[3] == "attempt":
                try:
                    payload = json.loads(body.decode("utf-8"))
                    if not isinstance(payload, dict) or not isinstance(payload.get("move"), str):
                        raise ValueError("Send a move in UCI or SAN notation.")
                    return self._json(self.app.games.check_puzzle(
                        unquote(parts[2]), payload["move"]))
                except (UnicodeDecodeError, json.JSONDecodeError) as error:
                    return self._json({"error": f"Invalid puzzle answer: {error}"}, 400)
                except KeyError as error:
                    return self._json({"error": str(error)}, 404)
                except ValueError as error:
                    return self._json({"error": str(error)}, 400)
            if u.path == "/api/reset":
                return self._json(self.app.forget(q.get("which", "learned")))
            if u.path == "/api/correct":
                if "piece" not in q:
                    return self._json({"ok": False, "message": "Piece value is required."}, 400)
                return self._json(self.app.correct_square(q.get("square", ""), q.get("piece")))
            try:
                with Image.open(io.BytesIO(body)) as uploaded:
                    if uploaded.width * uploaded.height > MAX_IMAGE_PIXELS:
                        return self._json({"error": "image dimensions are too large"}, 413)
            except Image.DecompressionBombError:
                return self._json({"error": "image dimensions are too large"}, 413)
            except (UnidentifiedImageError, OSError):
                return self._json({"error": "bad image"}, 400)
            img = cv2.imdecode(np.frombuffer(body, np.uint8), cv2.IMREAD_COLOR)
            if img is None:
                return self._json({"error": "bad image"}, 400)
            if u.path == "/api/physical/analyze":
                try:
                    corners = json.loads(q.get("corners", ""))
                    rectified = rectify_board_photo(img, corners)
                except (json.JSONDecodeError, ValueError) as error:
                    return self._json({"error": str(error) or "Invalid board corners."}, 400)
                ok, preview = cv2.imencode(".jpg", rectified, [cv2.IMWRITE_JPEG_QUALITY, 88])
                if not ok:
                    return self._json({"error": "Could not encode the rectified board."}, 500)
                result = self.app.analyze(
                    rectified, q.get("side", "bottom"), q.get("orient", "auto"),
                    snapshot=True, assume_castling=q.get("castling", "1") != "0")
                result["rectified"] = base64.b64encode(preview).decode("ascii")
                return self._json(result)
            if u.path == "/api/analyze":
                return self._json(self.app.analyze(
                    img, q.get("side", "bottom"), q.get("orient", "auto"),
                    snapshot=q.get("snapshot") == "1",
                    assume_castling=q.get("castling", "1") != "0"))
            if u.path == "/api/learn":
                if q.get("mode") == "fen":
                    if q.get("preview") == "1":
                        return self._json(self.app.preview_fen(img, q.get("fen", "")))
                    return self._json(self.app.learn_fen(img, q.get("fen", "")))
                return self._json(self.app.learn_start(img))
            self._json({"error": "unknown endpoint"}, 404)
        except Exception as e:                         # never kill the server on one bad frame
            import traceback
            traceback.print_exc()
            self._json({"error": str(e)}, 500)


def _query_token(query: str) -> str:
    """The raw ?token= value. '+' stays '+' (tokens may be base64), unlike parse_qs."""
    for part in query.split("&"):
        name, _, value = part.partition("=")
        if name == "token":
            return unquote(value).strip()
    return ""


TOKEN_PAGE = b"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>ChessVision access</title>
<style>
body{font:16px system-ui,sans-serif;margin:0;min-height:100vh;display:grid;place-items:center;
background:#f4f4f5;color:#18181b}
form{background:#fff;padding:24px;border-radius:12px;box-shadow:0 1px 4px #0002;
width:min(420px,calc(100vw - 32px));box-sizing:border-box}
h1{font-size:20px;margin:0 0 8px}p{color:#52525b;margin:0 0 16px}
input,button{font:inherit;width:100%;box-sizing:border-box;padding:10px;border-radius:8px}
input{border:1px solid #d4d4d8;margin-bottom:12px}
button{border:0;background:#16a34a;color:#fff;cursor:pointer}
@media (prefers-color-scheme:dark){body{background:#18181b;color:#f4f4f5}
form{background:#27272a}p{color:#a1a1aa}input{background:#18181b;color:#f4f4f5;border-color:#3f3f46}}
</style></head><body>
<form method="get" action="/">
<h1>Access token required</h1>
<p>Paste the ChessVision access token. On a hosted server it is the
CHESSVISION_ACCESS_TOKEN setting; on your own computer it is in the URL the server printed.</p>
<input name="token" type="password" autocomplete="current-password" required autofocus
aria-label="Access token">
<button type="submit">Open ChessVision</button>
</form></body></html>
"""


def make_server(app: App, port=8000, tries=20, host="127.0.0.1", access_token=None,
                allowed_hosts=()):
    Handler.app = app
    Handler.access_token = access_token
    Handler.allowed_hosts = frozenset(h.strip().lower() for h in allowed_hosts if h.strip())

    class TimedHTTPServer(ThreadingHTTPServer):
        daemon_threads = True

        def get_request(self):
            request, address = super().get_request()
            request.settimeout(SOCKET_TIMEOUT)
            return request, address

    for p in range(port, port + tries):
        try:
            server = TimedHTTPServer((host, p), Handler)
            return server, server.server_address[1]
        except OSError:
            continue
    raise SystemExit(f"No free port found near {port}.")


def _lan_ipv4() -> str | None:
    """Find the IPv4 address selected for the default network route without sending data."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("192.0.2.1", 80))
        address = sock.getsockname()[0]
        return address if not ipaddress.ip_address(address).is_loopback else None
    except OSError:
        return None
    finally:
        sock.close()


def run(args):
    app = App(getattr(args, "stockfish", None), getattr(args, "think", 0.4),
              getattr(args, "threads", 2), getattr(args, "stable", 2))
    server = None
    try:
        host = getattr(args, "host", "127.0.0.1")
        try:
            is_loopback = ipaddress.ip_address(host).is_loopback
        except ValueError:
            is_loopback = host.lower() == "localhost"
        allowed_hosts = list(getattr(args, "allowed_host", None) or [])
        allowed_hosts += os.environ.get("CHESSVISION_ALLOWED_HOSTS", "").split(",")
        allowed_hosts = [h.strip().lower() for h in allowed_hosts if h.strip()]
        fixed_token = os.environ.get("CHESSVISION_ACCESS_TOKEN", "").strip() or None
        if fixed_token and len(fixed_token) < MIN_TOKEN_LENGTH:
            raise SystemExit(
                f"CHESSVISION_ACCESS_TOKEN must be at least {MIN_TOKEN_LENGTH} characters.")
        if allowed_hosts and is_loopback:
            raise SystemExit("--allowed-host needs a public bind address such as --host 0.0.0.0.")
        access_token = None if is_loopback else (fixed_token or secrets.token_urlsafe(24))
        server, port = make_server(app, getattr(args, "port", 8000), host=host,
                                   access_token=access_token, allowed_hosts=allowed_hosts)
        if allowed_hosts:
            print(f"ChessVision is serving {', '.join(allowed_hosts)} on port {port}.")
            if fixed_token:
                print("Open https://<your-host>/?token=<CHESSVISION_ACCESS_TOKEN> once per browser.")
            else:
                print(f"Open https://{allowed_hosts[0]}/?token={access_token} once per browser.")
                print("This token changes on every restart; set CHESSVISION_ACCESS_TOKEN to keep one.")
        local_host = "localhost" if host == "0.0.0.0" else host
        url = f"http://{local_host}:{port}"
        if access_token and not fixed_token:
            url += f"/?token={access_token}"
        print(f"Chess board reader is running at {url}")
        if access_token and not allowed_hosts and not fixed_token:
            lan_host = _lan_ipv4() if host == "0.0.0.0" else host
            if lan_host:
                print(f"Phone access URL (same Wi-Fi): http://{lan_host}:{port}/?token={access_token}")
            else:
                print("LAN access is enabled. Find this computer's Wi-Fi IPv4 address and open:")
                print(f"http://<laptop-wifi-ip>:{port}/?token={access_token}")
            print("Keep this URL private. Do not forward this port on your router.")
        print(app.engine_msg or "Hints off")
        if not allowed_hosts:
            print("Open the local address in a desktop browser or the phone URL on the same Wi-Fi.")
        if not getattr(args, "no_browser", False):
            threading.Timer(0.8, lambda: webbrowser.open(url)).start()
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
    finally:
        if server is not None:
            server.server_close()
        app.close()
    return 0
