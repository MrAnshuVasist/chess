"""Turn the screen grid into chess terms: square names, FEN, ASCII board."""
from __future__ import annotations

FILES = "abcdefgh"


def square_name(row: int, col: int, white_bottom: bool) -> str:
    """Screen cell (row 0 = top, col 0 = left) -> algebraic name like 'e4'."""
    if white_bottom:
        return f"{FILES[col]}{8 - row}"
    return f"{FILES[7 - col]}{row + 1}"


def to_board_map(grid, white_bottom: bool) -> dict[str, str]:
    """{'e1': 'K', 'e8': 'k', ...} uppercase = white."""
    out = {}
    for r in range(8):
        for c in range(8):
            i = grid[r][c]
            if i.occupied:
                sym = i.piece if i.color == "w" else i.piece.lower()
                out[square_name(r, c, white_bottom)] = sym
    return out


def square_to_cell(square: str, white_bottom: bool) -> tuple[int, int]:
    """Algebraic name like 'e4' -> screen cell (row 0 = top, col 0 = left)."""
    f, rank = FILES.index(square[0]), int(square[1])
    if white_bottom:
        return 8 - rank, f
    return rank - 1, 7 - f


def castling_rights(board_map: dict[str, str]) -> str:
    """Best guess: castling allowed if king and rook are still on their home squares."""
    r = ""
    if board_map.get("e1") == "K":
        r += "K" if board_map.get("h1") == "R" else ""
        r += "Q" if board_map.get("a1") == "R" else ""
    if board_map.get("e8") == "k":
        r += "k" if board_map.get("h8") == "r" else ""
        r += "q" if board_map.get("a8") == "r" else ""
    return r or "-"


def to_fen(board_map: dict[str, str], side_to_move: str = "w", castling: str = "-") -> str:
    rows = []
    for rank in range(8, 0, -1):
        row, empty = "", 0
        for f in FILES:
            p = board_map.get(f"{f}{rank}")
            if p:
                if empty:
                    row += str(empty)
                    empty = 0
                row += p
            else:
                empty += 1
        if empty:
            row += str(empty)
        rows.append(row)
    return "/".join(rows) + f" {side_to_move} {castling} - 0 1"


def ascii_board(board_map: dict[str, str]) -> str:
    lines = ["   a b c d e f g h", "  +---------------+"]
    for rank in range(8, 0, -1):
        cells = [board_map.get(f"{f}{rank}", ".") for f in FILES]
        lines.append(f"{rank} |{' '.join(cells)}| {rank}")
    lines += ["  +---------------+", "   a b c d e f g h"]
    return "\n".join(lines)


def lichess_url(fen: str) -> str:
    return "https://lichess.org/analysis/" + fen.replace(" ", "_")