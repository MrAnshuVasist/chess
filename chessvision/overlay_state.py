"""Track legal move history for the on-screen overlay."""
from __future__ import annotations

import chess

from .position import castling_rights, to_fen
from .tracker import START_PLACEMENT


def _board_map(board: chess.Board) -> dict[str, str]:
    return {chess.square_name(square): piece.symbol()
            for square, piece in board.piece_map().items()}


def describe_invalid_position(board: chess.Board) -> str:
    status = board.status()
    return ", ".join(flag.name.replace("_", " ").lower()
                     for flag in chess.Status if flag and status & flag)


class OverlayPosition:
    """Keep turn and special-move rights only while every observed move is verified."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.board: chess.Board | None = None
        self.map: dict[str, str] | None = None
        self.stm: str | None = None
        self.turn_assumed = False
        self.changed: set[str] = set()
        self.castling_assumed = False

    @property
    def history_known(self) -> bool:
        return self.board is not None

    def assume_turn(self, side: str) -> bool:
        if side not in ("w", "b"):
            raise ValueError(f"Invalid side to move: {side!r}")
        if self.map is None or self.board is not None:
            return False
        self.stm = side
        self.turn_assumed = True
        return True

    def update(self, cur: dict[str, str], placement: str) -> bool:
        self.changed = set()
        if placement == START_PLACEMENT:
            self.board = chess.Board()
            self.map = cur.copy()
            self.stm = "w"
            self.turn_assumed = False
            self.castling_assumed = False
            return True

        if self.map is None:
            self.board = None
            self.map = cur.copy()
            self.stm = None
            self.turn_assumed = False
            self.castling_assumed = castling_rights(cur) != "-"
            return False

        diff = {sq for sq in set(self.map) | set(cur) if self.map.get(sq) != cur.get(sq)}
        matches = []
        if self.board is not None:
            boards = [self.board]
        else:
            rights = castling_rights(self.map)
            self.castling_assumed = rights != "-"
            boards = []
            for turn in ("w", "b"):
                candidate = chess.Board(to_fen(self.map, turn, rights))
                if candidate.is_valid():
                    boards.append(candidate)
        for previous in boards:
            for move in previous.legal_moves:
                candidate = previous.copy(stack=False)
                candidate.push(move)
                if _board_map(candidate) == cur:
                    matches.append(candidate)

        self.map = cur.copy()
        if len(matches) != 1:
            self.board = None
            self.stm = None
            self.turn_assumed = False
            self.castling_assumed = False
            return False

        self.board = matches[0]
        self.stm = "w" if self.board.turn else "b"
        self.turn_assumed = False
        self.changed = diff
        return True

    def fen(self, cur: dict[str, str], side: str, assume_castling: bool = True) -> str:
        if self.board is not None and _board_map(self.board) == cur:
            board = self.board
            if not assume_castling and self.castling_assumed:
                board = self.board.copy(stack=False)
                board.castling_rights = 0
            return board.fen()
        if self.board is not None:
            board = self.board.copy(stack=False)
            for square in set(_board_map(board)) | set(cur):
                symbol = cur.get(square)
                board.set_piece_at(
                    chess.parse_square(square),
                    chess.Piece.from_symbol(symbol) if symbol else None,
                )
            if not assume_castling and self.castling_assumed:
                board.castling_rights = 0
            return board.fen()
        rights = castling_rights(cur) if assume_castling else "-"
        return to_fen(cur, side, rights)
