"""Shared detect -> read pipeline (used by the web app, overlay and CLI)."""
from __future__ import annotations

from .board_detector import detect_board, refine_locked_board, verify_board
from .pieces import Templates, analyze_board, calibrate, looks_like_start, white_at_bottom
from .position import to_board_map, to_fen
from .repair import repair
from .tracker import START_PLACEMENT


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


def calibrate_starting_style(img, res, templates):
    """Learn a site's piece style when the starting layout is recognized but misread."""
    if (res["fen"].split()[0] == START_PLACEMENT or not looks_like_start(res["grid"])):
        return None
    learned, _ = calibrate(img, res["board"])
    candidates = [candidate for candidate in (templates, learned) if candidate is not None]
    return Templates.merge(candidates, "learned")
