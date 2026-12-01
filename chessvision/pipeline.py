"""Shared detect -> read pipeline (used by the web app, overlay and CLI)."""
from __future__ import annotations

from .board_detector import detect_board, refine_locked_board, verify_board
from .pieces import analyze_board, white_at_bottom
from .position import to_board_map, to_fen
from .repair import repair


def process(img, templates, orientation="auto", board=None):
    """Detect the board (unless given) and read the position. Returns a dict or None."""
    if board is not None and verify_board(img, board):
        board = refine_locked_board(img, board)
    else:
        board = None
    if board is None:
        board = detect_board(img)
    if board is None:
        return None
    grid = analyze_board(img, board, templates)
    if orientation == "white":
        wb = True
    elif orientation == "black":
        wb = False
    else:
        wb = white_at_bottom(grid)
    repair(grid)
    bmap = to_board_map(grid, wb)
    return {"board": board, "grid": grid, "white_bottom": wb, "map": bmap, "fen": to_fen(bmap)}
