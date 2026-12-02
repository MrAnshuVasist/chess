"""Local PGN storage and post-game analysis helpers."""
from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import uuid

import chess
import chess.engine
import chess.pgn

MAX_PGN_BYTES = 2 * 1024 * 1024
MAX_REVIEW_PLIES = 160
PUZZLE_THRESHOLD_CP = 150


def _default_data_dir() -> str:
    override = os.environ.get("CHESSVISION_DATA_DIR")
    if override:
        return os.path.abspath(os.path.expanduser(override))
    if sys.platform == "darwin":
        root = os.path.join(os.path.expanduser("~"), "Library", "Application Support")
    elif os.name == "nt":
        root = os.environ.get("LOCALAPPDATA", os.path.join(os.path.expanduser("~"), "AppData", "Local"))
    else:
        root = os.environ.get("XDG_DATA_HOME", os.path.join(os.path.expanduser("~"), ".local", "share"))
    return os.path.join(root, "ChessVision", "games")


def _export_game(game: chess.pgn.Game) -> str:
    exporter = chess.pgn.StringExporter(headers=True, variations=True, comments=True, columns=80)
    return game.accept(exporter) + "\n"


def _parse_game(pgn: str) -> chess.pgn.Game:
    stream = io.StringIO(pgn)
    game = chess.pgn.read_game(stream)
    if game is None:
        raise ValueError("No valid PGN game was found.")
    if game.errors:
        raise ValueError(f"PGN contains an invalid move: {game.errors[0]}")
    if not game.end().ply():
        raise ValueError("PGN contains no moves.")
    if chess.pgn.read_game(stream) is not None:
        raise ValueError("Import one PGN game at a time.")
    return game


def _game_summary(game_id: str, game: chess.pgn.Game) -> dict:
    board = game.board()
    opening_moves = []
    for node in list(game.mainline())[:8]:
        move_number = board.fullmove_number
        san = board.san(node.move)
        opening_moves.append(f"{move_number}.{san}" if board.turn else san)
        board.push(node.move)
    return {
        "id": game_id,
        "white": game.headers.get("White", "Unknown"),
        "black": game.headers.get("Black", "Unknown"),
        "event": game.headers.get("Event", ""),
        "date": game.headers.get("Date", ""),
        "result": game.headers.get("Result", "*"),
        "plies": game.end().ply(),
        "opening": " ".join(opening_moves),
    }


class GameLibrary:
    def __init__(self, directory: str | None = None):
        self.directory = os.path.abspath(directory or _default_data_dir())
        os.makedirs(self.directory, mode=0o700, exist_ok=True)
        self._summaries: dict[str, tuple[int, int, dict]] = {}   # id -> (mtime_ns, size, summary)

    def _id(self, game_id: str) -> str:
        try:
            return str(uuid.UUID(game_id))
        except (ValueError, AttributeError, TypeError) as exc:
            raise ValueError("Invalid game ID.") from exc

    def _path(self, game_id: str, suffix: str) -> str:
        return os.path.join(self.directory, f"{self._id(game_id)}{suffix}")

    def _atomic_write(self, path: str, data: bytes) -> None:
        fd, temporary = tempfile.mkstemp(prefix=".chessvision-", dir=self.directory)
        try:
            with os.fdopen(fd, "wb") as target:
                target.write(data)
                target.flush()
                os.fsync(target.fileno())
            os.replace(temporary, path)
        except Exception:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass
            raise

    def import_pgn(self, pgn: str) -> dict:
        if not isinstance(pgn, str) or not pgn.strip():
            raise ValueError("Choose a non-empty PGN file.")
        if len(pgn.encode("utf-8")) > MAX_PGN_BYTES:
            raise ValueError("PGN file is too large (maximum 2 MB).")
        game = _parse_game(pgn)
        game_id = str(uuid.uuid4())
        self._atomic_write(self._path(game_id, ".pgn"), _export_game(game).encode("utf-8"))
        return _game_summary(game_id, game)

    def get_game(self, game_id: str) -> chess.pgn.Game:
        path = self._path(game_id, ".pgn")
        try:
            if os.path.getsize(path) > MAX_PGN_BYTES:
                raise ValueError("Stored PGN exceeds the 2 MB limit.")
            with open(path, encoding="utf-8") as source:
                return _parse_game(source.read(MAX_PGN_BYTES + 1))
        except FileNotFoundError as exc:
            raise KeyError("Game not found.") from exc

    def get_pgn(self, game_id: str, annotated: bool = False) -> str:
        game = self.get_game(game_id)
        if annotated:
            review = self.get_review(game_id)
            if review is None:
                raise ValueError("Review this game before exporting annotations.")
            for node, result in zip(game.mainline(), review["moves"]):
                comment = (
                    f"Engine best: {result['best_san'] or '—'}; "
                    f"played: {result['played_san']}; "
                    f"evaluation loss: {result['loss_cp'] / 100:.1f} pawns."
                )
                node.comment = f"{node.comment} {comment}".strip()
                if result["loss_cp"] >= 300:
                    node.nags.add(chess.pgn.NAG_BLUNDER)
                elif result["loss_cp"] >= PUZZLE_THRESHOLD_CP:
                    node.nags.add(chess.pgn.NAG_MISTAKE)
        return _export_game(game)

    def _summary(self, game_id: str) -> dict | None:
        """Parsed game summary, cached until the PGN file changes; None if unreadable."""
        try:
            stat = os.stat(self._path(game_id, ".pgn"))
            cached = self._summaries.get(game_id)
            if cached and cached[:2] == (stat.st_mtime_ns, stat.st_size):
                return dict(cached[2])
            game = self.get_game(game_id)
        except (OSError, KeyError, ValueError):
            self._summaries.pop(game_id, None)
            return None
        summary = _game_summary(game_id, game)
        self._summaries[game_id] = (stat.st_mtime_ns, stat.st_size, summary)
        return dict(summary)

    def list_games(self) -> list[dict]:
        games = []
        for name in os.listdir(self.directory):
            if not name.endswith(".pgn"):
                continue
            game_id = name[:-4]
            summary = self._summary(game_id)
            if summary is None:          # skip a corrupt or foreign file instead of failing all
                continue
            summary["reviewed"] = os.path.exists(self._path(game_id, ".review.json"))
            games.append(summary)
        return sorted(games, key=lambda item: (item["date"], item["id"]), reverse=True)

    def delete_game(self, game_id: str) -> None:
        game_id = self._id(game_id)
        path = self._path(game_id, ".pgn")
        try:
            os.remove(path)
        except FileNotFoundError as exc:
            raise KeyError("Game not found.") from exc
        self._summaries.pop(game_id, None)
        for suffix in (".review.json",):
            try:
                os.remove(self._path(game_id, suffix))
            except FileNotFoundError:
                pass
        self._save_solved({
            item for item in self._load_solved()
            if not item.startswith(f"{game_id}:")
        })

    def save_review(self, game_id: str, review: dict) -> None:
        self._atomic_write(
            self._path(game_id, ".review.json"),
            json.dumps(review, separators=(",", ":")).encode("utf-8"),
        )

    def get_review(self, game_id: str) -> dict | None:
        try:
            with open(self._path(game_id, ".review.json"), encoding="utf-8") as source:
                review = json.load(source)
        except (FileNotFoundError, ValueError):     # missing or corrupt: review again
            return None
        return review if isinstance(review, dict) else None

    def list_puzzles(self) -> list[dict]:
        solved = self._load_solved()
        puzzles = []
        for name in os.listdir(self.directory):
            if not name.endswith(".review.json"):
                continue
            game_id = name[:-12]
            review = self.get_review(game_id)
            if review is None:
                continue
            for puzzle in review.get("puzzles", []):
                puzzles.append({
                    key: puzzle[key]
                    for key in ("id", "fen", "turn", "loss_cp", "played_san", "best_san")
                    if key != "best_san" and key in puzzle
                } | {
                    "game_id": game_id,
                    "solved": puzzle["id"] in solved,
                })
        return sorted(puzzles, key=lambda item: (-item["loss_cp"], item["id"]))

    def check_puzzle(self, puzzle_id: str, move_text: str) -> dict:
        puzzle = next((p for p in self._all_puzzles() if p["id"] == puzzle_id), None)
        if puzzle is None:
            raise KeyError("Puzzle not found.")
        board = chess.Board(puzzle["fen"])
        text = move_text.strip()
        try:
            move = chess.Move.from_uci(text.lower())
        except ValueError:
            move = None
        if move is None or move not in board.legal_moves:
            try:
                move = board.parse_san(text)
            except ValueError:
                return {"correct": False, "message": "That is not a legal move in this position."}
        correct = move.uci() == puzzle["best_uci"]
        if correct:
            solved = self._load_solved()
            solved.add(puzzle_id)
            self._save_solved(solved)
        return {
            "correct": correct,
            "message": "Correct!" if correct else "Not the best move. Try again.",
            "solution": puzzle["best_san"] if correct else None,
        }

    def opening_stats(self) -> list[dict]:
        grouped: dict[str, dict] = {}
        for game_info in self.list_games():
            line = game_info["opening"] or "No moves"
            record = grouped.setdefault(line, {"line": line, "games": 0, "white_wins": 0,
                                                "draws": 0, "black_wins": 0})
            record["games"] += 1
            result = game_info["result"]
            if result == "1-0":
                record["white_wins"] += 1
            elif result == "0-1":
                record["black_wins"] += 1
            elif result == "1/2-1/2":
                record["draws"] += 1
        return sorted(grouped.values(), key=lambda item: (-item["games"], item["line"]))

    def _all_puzzles(self) -> list[dict]:
        puzzles = []
        for name in os.listdir(self.directory):
            if name.endswith(".review.json"):
                review = self.get_review(name[:-12])
                if review:
                    puzzles.extend(review.get("puzzles", []))
        return puzzles

    def _solved_path(self) -> str:
        return os.path.join(self.directory, "solved.json")

    def _load_solved(self) -> set[str]:
        try:
            with open(self._solved_path(), encoding="utf-8") as source:
                value = json.load(source)
        except FileNotFoundError:
            return set()
        if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
            raise ValueError("Puzzle progress file is invalid.")
        return set(value)

    def _save_solved(self, solved: set[str]) -> None:
        data = json.dumps(sorted(solved), separators=(",", ":")).encode("utf-8")
        self._atomic_write(self._solved_path(), data)


def analyze_game(game_id: str, game: chess.pgn.Game, engine_path: str,
                 think: float = 0.08) -> dict:
    moves = list(game.mainline())
    if len(moves) > MAX_REVIEW_PLIES:
        raise ValueError(f"Game is too long to review (maximum {MAX_REVIEW_PLIES} plies).")
    if not 0.02 <= think <= 0.5:
        raise ValueError("Review time per move must be between 0.02 and 0.5 seconds.")

    board = game.board()
    positions = [board.copy(stack=False)]
    played_moves = []
    for node in moves:
        if node.move not in board.legal_moves:
            raise ValueError("PGN contains an illegal move.")
        played_moves.append(node.move)
        board.push(node.move)
        positions.append(board.copy(stack=False))

    evaluations = []
    with chess.engine.SimpleEngine.popen_uci(engine_path) as engine:
        for position in positions:
            outcome = position.outcome(claim_draw=True)
            if outcome:
                cp = 0 if outcome.winner is None else (100000 if outcome.winner else -100000)
                evaluations.append({"cp": cp, "best": None})
                continue
            info = engine.analyse(position, chess.engine.Limit(time=think))
            score = info.get("score")
            pv = info.get("pv") or []
            evaluations.append({
                "cp": score.white().score(mate_score=100000) if score else 0,
                "best": pv[0] if pv else None,
            })

    reviewed_moves = []
    puzzles = []
    board = game.board()
    for index, played in enumerate(played_moves):
        before, after = evaluations[index], evaluations[index + 1]
        best = before["best"]
        mover_white = board.turn
        played_san = board.san(played)
        best_san = board.san(best) if best is not None else None
        before_for_mover = before["cp"] if mover_white else -before["cp"]
        after_for_mover = after["cp"] if mover_white else -after["cp"]
        loss_cp = max(0, before_for_mover - after_for_mover)
        record = {
            "ply": index + 1,
            "turn": "white" if mover_white else "black",
            "fen": board.fen(),
            "played_uci": played.uci(),
            "played_san": played_san,
            "best_uci": best.uci() if best is not None else None,
            "best_san": best_san,
            "score_before_cp": before["cp"],
            "score_after_cp": after["cp"],
            "loss_cp": loss_cp,
        }
        reviewed_moves.append(record)
        if best is not None and played != best and loss_cp >= PUZZLE_THRESHOLD_CP:
            puzzles.append({
                "id": f"{game_id}:{index + 1}",
                "fen": board.fen(),
                "turn": record["turn"],
                "played_san": played_san,
                "best_uci": best.uci(),
                "best_san": best_san,
                "loss_cp": loss_cp,
            })
        board.push(played)

    return {"game_id": game_id, "moves": reviewed_moves, "puzzles": puzzles}
