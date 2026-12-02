"""Stockfish analysis in a background thread, so the overlay never freezes.

Install the engine on macOS with:  brew install stockfish
"""
from __future__ import annotations

import os
import shutil
import threading

import chess
import chess.engine

CANDIDATES = ["/opt/homebrew/bin/stockfish", "/usr/local/bin/stockfish", "/usr/games/stockfish"]


def _looks_like_engine(p: str) -> bool:
    try:
        return (_is_executable_file(p) and os.path.getsize(p) > 3_000_000
                and not p.lower().endswith((".tar", ".gz", ".zip", ".dmg", ".nnue")))
    except OSError:
        return False


def _is_executable_file(path: str) -> bool:
    return os.path.isfile(path) and os.access(path, os.X_OK)


def find_stockfish(path: str | None = None) -> str | None:
    """Explicit path > $STOCKFISH > PATH > common install spots > engine folder, ~/Downloads, ~."""
    path = path or os.environ.get("STOCKFISH")
    if path:
        path = os.path.expanduser(path)
        return path if _is_executable_file(path) else None
    found = shutil.which("stockfish")
    if found and _is_executable_file(found):
        return found
    for p in CANDIDATES:
        if _is_executable_file(p):
            return p
    import glob
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    home = os.path.expanduser("~")
    patterns = [os.path.join(here, "engine", "*"), os.path.join(here, "stockfish*"),
                os.path.join(home, "Downloads", "stockfish*"),
                os.path.join(home, "Downloads", "stockfish*", "stockfish*"),
                os.path.join(home, "stockfish*"), os.path.join(home, "stockfish*", "stockfish*"),
                os.path.join(home, "Desktop", "stockfish*", "stockfish*"),
                "/Applications/Stockfish*/*"]
    for pat in patterns:
        for p in sorted(glob.glob(pat)):
            if _looks_like_engine(p):
                return p
    return None


class EngineAnalyzer:
    """Submit FENs from the UI thread; read the latest result without blocking."""

    def __init__(self, path: str, think: float = 0.4, threads: int = 2):
        if not _is_executable_file(path):
            raise ValueError(f"Stockfish must be an executable file: {path}")
        if think <= 0:
            raise ValueError("Engine thinking time must be greater than zero.")
        if threads < 1:
            raise ValueError("Engine thread count must be at least one.")
        self.path = path
        self.threads = threads
        self.engine = chess.engine.SimpleEngine.popen_uci(path)
        try:
            self.engine.configure({"Threads": threads})
        except chess.engine.EngineError:
            pass
        self.think = think
        self._cv = threading.Condition()
        self._wanted = None       # latest FEN asked for
        self._result = None       # dict for the last analysed FEN
        self._running = True
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def submit(self, fen: str):
        with self._cv:
            if fen != self._wanted:
                self._wanted = fen
                self._result = None
                self._cv.notify()

    def get(self, fen: str, timeout: float = 0):
        with self._cv:
            if timeout > 0:
                self._cv.wait_for(
                    lambda: self._result is not None and self._result["fen"] == fen,
                    timeout,
                )
            r = self._result
        return r if r and r["fen"] == fen else None

    def close(self):
        with self._cv:
            self._running = False
            self._cv.notify()
        try:
            self.engine.quit()
        except Exception:
            pass

    def _restart_engine(self):
        try:
            self.engine.quit()
        except Exception:
            pass
        self.engine = chess.engine.SimpleEngine.popen_uci(self.path)
        try:
            self.engine.configure({"Threads": self.threads})
        except chess.engine.EngineError:
            pass

    # ------------------------------------------------------------------
    def _loop(self):
        done = None
        while True:
            with self._cv:
                while self._running and (self._wanted is None or self._wanted == done):
                    self._cv.wait()
                if not self._running:
                    return
                fen = self._wanted
            done = fen
            try:
                result = self._analyse(fen)
            except Exception as e:          # never let the worker thread die silently
                result = {"fen": fen, "error": f"engine: {e}"}
            with self._cv:
                self._result = result
                self._cv.notify_all()

    def _analyse(self, fen: str) -> dict:
        board = chess.Board(fen)
        if not board.is_valid():
            return {"fen": fen, "error": "position not legal for this side to move"}
        if board.is_game_over():
            return {"fen": fen, "error": "game over"}
        try:
            info = self.engine.analyse(board, chess.engine.Limit(time=self.think))
        except Exception as first_error:
            try:
                self._restart_engine()
                info = self.engine.analyse(board, chess.engine.Limit(time=self.think))
            except Exception as retry_error:
                return {"fen": fen, "error": str(retry_error or first_error)}
        pv = info.get("pv") or []
        if not pv:
            return {"fen": fen, "error": "no move"}
        score = info["score"].white()
        best = pv[0]
        return {
            "fen": fen,
            "from": chess.square_name(best.from_square),
            "to": chess.square_name(best.to_square),
            "uci": best.uci(),
            "san": board.san(best),
            "cp": score.score(),          # centipawns, white point of view (None if mate)
            "mate": score.mate(),         # moves to mate, white point of view
        }


def eval_text(res: dict) -> str:
    if res.get("mate") is not None:
        m = res["mate"]
        return f"M{abs(m)}" if m > 0 else f"-M{abs(m)}"
    return f"{res['cp'] / 100:+.1f}"


def white_share(res: dict) -> float:
    """0..1 share of the eval bar for white."""
    if res.get("mate") is not None:
        return 1.0 if res["mate"] > 0 else 0.0
    cp = max(-1500, min(1500, res["cp"]))
    return 1.0 / (1.0 + 10 ** (-cp / 400.0))