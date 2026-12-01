"""Render fake "screenshots" with a chess board, to test the detector.

  python tools/make_test_board.py out.png --theme green --fen "<fen>" [--flip]

Themes imitate common sites. The board is placed at a random spot on a
cluttered background with highlighted squares and coordinate labels.
"""
from __future__ import annotations

import argparse
import os
import random

from PIL import Image, ImageDraw, ImageFont

THEMES = {
    "green": ((238, 238, 210), (118, 150, 86)),     # chess.com default
    "brown": ((240, 217, 181), (181, 136, 99)),     # lichess default
    "blue": ((222, 227, 230), (140, 162, 173)),
    "gray": ((200, 200, 200), (120, 120, 120)),
    "purple": ((240, 230, 250), (150, 110, 180)),
}
GLYPH_SOLID = {"k": "♚", "q": "♛", "r": "♜", "b": "♝", "n": "♞", "p": "♟"}
GLYPH_OUTLINE = {"k": "♔", "q": "♕", "r": "♖", "b": "♗", "n": "♘", "p": "♙"}
START = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"
FONT_CANDIDATES = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/noto/NotoSansSymbols2-Regular.ttf",
    "/usr/share/fonts/truetype/freefont/FreeSerif.ttf",
    "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
    "/System/Library/Fonts/Apple Symbols.ttf",
    "C:/Windows/Fonts/seguisym.ttf",
)
CHESS_GLYPHS = "♚♛♜♝♞♟♔♕♖♗♘♙"


def _find_chess_font():
    for path in FONT_CANDIDATES:
        if not os.path.isfile(path):
            continue
        try:
            font = ImageFont.truetype(path, 16)
            missing = bytes(font.getmask("\U0010ffff"))
            if all(bytes(font.getmask(glyph)) != missing for glyph in CHESS_GLYPHS):
                return path
        except OSError:
            continue
    return None


FONT = _find_chess_font()


def parse_fen(fen):
    rows = fen.split()[0].split("/")
    grid = []
    for row in rows:
        r = []
        for ch in row:
            r += ["."] * int(ch) if ch.isdigit() else [ch]
        grid.append(r)
    return grid


def render(fen=START, theme="green", flip=False, cell=72, canvas=(1600, 1000), seed=None):
    if FONT is None:
        raise RuntimeError("No font with chess symbols found; install DejaVu Sans or Noto Sans Symbols.")
    rnd = random.Random(seed)
    light, dark = THEMES[theme]
    img = Image.new("RGB", canvas, (40, 42, 46))
    d = ImageDraw.Draw(img)
    # UI clutter: panels, buttons, text
    for _ in range(25):
        x, y = rnd.randrange(canvas[0]), rnd.randrange(canvas[1])
        w, h = rnd.randrange(30, 220), rnd.randrange(15, 90)
        d.rectangle([x, y, x + w, y + h], fill=tuple(rnd.randrange(30, 120) for _ in range(3)))
    small = ImageFont.truetype(FONT, 18)
    for _ in range(15):
        d.text((rnd.randrange(canvas[0]), rnd.randrange(canvas[1])), "Player 1500  10:00",
               fill=(220, 220, 220), font=small)

    size = cell * 8
    bx = rnd.randrange(20, canvas[0] - size - 20)
    by = rnd.randrange(20, canvas[1] - size - 20)
    grid = parse_fen(fen)
    font = ImageFont.truetype(FONT, int(cell * 0.85))
    lbl = ImageFont.truetype(FONT, max(10, cell // 6))
    hl = {(rnd.randrange(8), rnd.randrange(8)), (rnd.randrange(8), rnd.randrange(8))}
    for r in range(8):
        for c in range(8):
            x0, y0 = bx + c * cell, by + r * cell
            col = light if (r + c) % 2 == 0 else dark
            if (r, c) in hl:
                col = (246, 246, 105) if (r + c) % 2 == 0 else (186, 202, 43)
            d.rectangle([x0, y0, x0 + cell - 1, y0 + cell - 1], fill=col)
            br, bc = (7 - r, 7 - c) if flip else (r, c)
            p = grid[br][bc]
            if p != ".":
                k = p.lower()
                cx, cy = x0 + cell // 2, y0 + cell // 2
                if p.isupper():
                    d.text((cx, cy), GLYPH_SOLID[k], font=font, fill=(250, 250, 250), anchor="mm")
                    d.text((cx, cy), GLYPH_OUTLINE[k], font=font, fill=(20, 20, 20), anchor="mm")
                else:
                    d.text((cx, cy), GLYPH_SOLID[k], font=font, fill=(25, 25, 25), anchor="mm")
            tc = dark if (r + c) % 2 == 0 else light
            if c == 0:
                rank = r + 1 if flip else 8 - r
                d.text((x0 + 2, y0 + 1), str(rank), fill=tc, font=lbl)
            if r == 7:
                f = "hgfedcba"[c] if flip else "abcdefgh"[c]
                d.text((x0 + cell - cell // 6, y0 + cell - cell // 5), f, fill=tc, font=lbl)
    return img, (bx, by, size, size)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--fen", default=START)
    ap.add_argument("--theme", default="green", choices=list(THEMES))
    ap.add_argument("--flip", action="store_true")
    ap.add_argument("--cell", type=int, default=72)
    ap.add_argument("--seed", type=int)
    a = ap.parse_args()
    im, rect = render(a.fen, a.theme, a.flip, a.cell, seed=a.seed)
    im.save(a.out)
    print("saved", a.out, "board rect", rect)
