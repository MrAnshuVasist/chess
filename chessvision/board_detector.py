"""Find a chess board (8x8 checker grid) anywhere in a screenshot.

Works for any 2D board theme (chess.com, lichess, chess24, custom colors)
as long as the board is axis-aligned, which is always the case on screen.

Pipeline:
  1. Generate candidate rectangles:
       - big square-ish contours (the board outline)
       - a lattice inferred from many same-sized small squares (the cells)
       - the full image (when the screenshot is already cropped to the board)
  2. Refine every candidate so the 7+7 internal grid lines sit exactly on
     the strongest light/dark edges.
  3. Score each refined candidate with a checker-pattern test and keep the best.
"""
from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

WORK_MAX_DIM = 1400          # detection runs on a downscaled copy for speed
MIN_BOARD_SIDE = 96          # px in the working image
ACCEPT_SCORE = 0.35

_PARITY = (np.add.outer(np.arange(8), np.arange(8)) % 2).astype(bool)


@dataclass
class Board:
    x: int
    y: int
    w: int
    h: int
    score: float
    light: tuple            # BGR median color of light squares
    dark: tuple             # BGR median color of dark squares

    @property
    def rect(self):
        return self.x, self.y, self.w, self.h

    def cell_rect(self, row: int, col: int):
        """Screen-space rect of a cell (row 0 = top, col 0 = left)."""
        cw, ch = self.w / 8, self.h / 8
        x0 = int(round(self.x + col * cw))
        y0 = int(round(self.y + row * ch))
        x1 = int(round(self.x + (col + 1) * cw))
        y1 = int(round(self.y + (row + 1) * ch))
        return x0, y0, x1 - x0, y1 - y0


# --------------------------------------------------------------------------
# Checker-pattern scoring
# --------------------------------------------------------------------------
def _cell_corner_colors(img: np.ndarray, x: float, y: float, w: float, h: float) -> np.ndarray | None:
    """Median color of each cell, sampled from the 4 cell corners.

    Corners are used because pieces usually sit in the middle of a square.
    """
    H, W = img.shape[:2]
    if x < 0 or y < 0 or x + w > W + 1 or y + h > H + 1 or w < 16 or h < 16:
        return None
    cw, ch = w / 8, h / 8
    p = max(1, int(min(cw, ch) * 0.14))
    off = max(1, int(min(cw, ch) * 0.07))
    out = np.zeros((8, 8, 3), np.float32)
    for r in range(8):
        for c in range(8):
            x0, y0 = x + c * cw, y + r * ch
            pts = ((x0 + off, y0 + off), (x0 + cw - off - p, y0 + off),
                   (x0 + off, y0 + ch - off - p), (x0 + cw - off - p, y0 + ch - off - p))
            pix = []
            for px, py in pts:
                px, py = int(round(px)), int(round(py))
                patch = img[max(py, 0):py + p, max(px, 0):px + p]
                if patch.size:
                    pix.append(patch.reshape(-1, 3))
            if not pix:
                return None
            out[r, c] = np.median(np.concatenate(pix), axis=0)
    return out


def checker_score(img: np.ndarray, x: float, y: float, w: float, h: float):
    """Return (score 0..1, light_bgr, dark_bgr) for a candidate rectangle."""
    vals = _cell_corner_colors(img, x, y, w, h)
    if vals is None:
        return 0.0, None, None
    a, b = vals[~_PARITY], vals[_PARITY]          # (r+c) even / odd cells
    ma, mb = np.median(a, axis=0), np.median(b, axis=0)
    sep = float(np.linalg.norm(ma - mb))
    if sep < 15:
        return 0.0, None, None
    da_own, da_oth = np.linalg.norm(a - ma, axis=1), np.linalg.norm(a - mb, axis=1)
    db_own, db_oth = np.linalg.norm(b - mb, axis=1), np.linalg.norm(b - ma, axis=1)
    frac = ((da_own < da_oth).sum() + (db_own < db_oth).sum()) / 64.0
    spread = float(np.median(np.concatenate([da_own, db_own])))
    score = frac ** 2 * sep / (sep + 2 * spread + 1)
    if frac < 0.8:
        score *= 0.5
    light, dark = (ma, mb) if ma.mean() > mb.mean() else (mb, ma)
    return float(score), tuple(int(v) for v in light), tuple(int(v) for v in dark)


# --------------------------------------------------------------------------
# Grid-line refinement
# --------------------------------------------------------------------------
class _GridEnergy:
    """Edge strength along the 9 vertical + 9 horizontal grid lines of a candidate.

    The two axes are independent: vertical lines depend only on (x, w) and
    horizontal lines only on (y, h), so each axis is searched exhaustively.
    """

    _WT = np.array([0.5, 1, 1, 1, 1, 1, 1, 1, 0.5], np.float32)   # outer border may lack an edge

    def __init__(self, gray: np.ndarray):
        g = cv2.GaussianBlur(gray, (3, 3), 0).astype(np.float32)
        gx = np.abs(cv2.Sobel(g, cv2.CV_32F, 1, 0, ksize=3))
        gy = np.abs(cv2.Sobel(g, cv2.CV_32F, 0, 1, ksize=3))
        # cumulative sums let us sum a column/row segment in O(1)
        self.cx = np.vstack([np.zeros((1, gx.shape[1]), np.float32), np.cumsum(gx, axis=0)])
        self.cy = np.hstack([np.zeros((gy.shape[0], 1), np.float32), np.cumsum(gy, axis=1)])
        self.H, self.W = gray.shape

    def _axis(self, profile: np.ndarray, pos: float, size: float, radius: int):
        """Best (pos, size) for 9 equally spaced lines on a 1D edge profile."""
        n = len(profile)
        ps = np.arange(pos - radius, pos + radius + 1, dtype=np.float32)
        ss = np.arange(size - radius, size + radius + 1, dtype=np.float32)
        idx = np.rint(ps[:, None, None] + np.arange(9)[None, None, :] * ss[None, :, None] / 8).astype(int)
        valid = (idx.min(axis=2) >= 1) & (idx.max(axis=2) < n - 1)
        e = (profile[np.clip(idx, 0, n - 1)] * self._WT).sum(axis=2)
        e[~valid] = -1
        i, j = np.unravel_index(int(np.argmax(e)), e.shape)
        return float(ps[i]), float(ss[j]), float(e[i, j])

    def refine(self, x, y, w, h):
        radius = int(np.clip(min(w, h) / 8 * 0.5, 4, 48))
        for _ in range(2):
            y0, y1 = int(np.clip(round(y), 0, self.H)), int(np.clip(round(y + h), 0, self.H))
            x0, x1 = int(np.clip(round(x), 0, self.W)), int(np.clip(round(x + w), 0, self.W))
            col = (self.cx[y1] - self.cx[y0]) / max(y1 - y0, 1)
            row = (self.cy[:, x1] - self.cy[:, x0]) / max(x1 - x0, 1)
            x, w, _ = self._axis(col, x, w, radius)
            y, h, _ = self._axis(row, y, h, radius)
            radius = 3
        return x, y, w, h


# --------------------------------------------------------------------------
# Candidate generation
# --------------------------------------------------------------------------
def _square_contours(gray: np.ndarray):
    """Return (big square rects, small square cell rects)."""
    H, W = gray.shape
    big, cells = [], []
    for lo, hi in ((20, 60), (50, 150)):
        edges = cv2.Canny(gray, lo, hi)
        edges = cv2.dilate(edges, np.ones((3, 3), np.uint8))
        contours, _ = cv2.findContours(edges, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
        for cnt in contours:
            x, y, w, h = cv2.boundingRect(cnt)
            if w < 10 or h < 10 or cv2.contourArea(cnt) < 0.75 * w * h:
                continue
            ar = w / h
            if 0.8 < ar < 1.25:
                if w >= MIN_BOARD_SIDE:
                    big.append((x, y, w, h))
                    if ar > 1.06:      # slightly too wide: board + something beside it
                        big += [(x, y, h, h), (x + w - h, y, h, h)]
                    elif ar < 0.94:
                        big += [(x, y, w, w), (x, y + h - w, w, w)]
                if w <= min(H, W) / 6:
                    cells.append((x, y, w, h))
            elif 1.25 <= ar < 2.0 and h >= MIN_BOARD_SIDE:
                # board merged with a neighbouring panel: try a square at each end
                big += [(x, y, h, h), (x + w - h, y, h, h)]
            elif 0.5 < ar <= 0.8 and w >= MIN_BOARD_SIDE:
                big += [(x, y, w, w), (x, y + h - w, w, w)]
    return big, cells


def _lattice_candidates(cells):
    """Infer full-board rectangles from a cluster of same-sized cells."""
    if len(cells) < 6:
        return []
    arr = np.array(cells, np.float32)
    sizes = (arr[:, 2] + arr[:, 3]) / 2
    counts = [(np.abs(sizes - s) < 0.12 * s).sum() for s in sizes]
    k = int(np.argmax(counts))
    if counts[k] < 6:
        return []
    sel = arr[np.abs(sizes - sizes[k]) < 0.12 * sizes[k]]
    s = float(np.median((sel[:, 2] + sel[:, 3]) / 2)) + 2   # +2: dilation shrank holes
    cx = sel[:, 0] + sel[:, 2] / 2
    cy = sel[:, 1] + sel[:, 3] / 2
    # keep only cells that sit on one common lattice (other UI squares won't align)
    dx = cx[None, :] - cx[:, None]
    dy = cy[None, :] - cy[:, None]
    on_grid = ((np.abs(dx / s - np.round(dx / s)) < 0.15) & (np.abs(dy / s - np.round(dy / s)) < 0.15)
               & (np.abs(dx) < 7.5 * s) & (np.abs(dy) < 7.5 * s))
    anchor = int(np.argmax(on_grid.sum(axis=1)))
    keep = on_grid[anchor]
    ix = np.rint((cx[keep] - cx[anchor]) / s).astype(int)
    iy = np.rint((cy[keep] - cy[anchor]) / s).astype(int)
    if len(ix) < 6:
        return []
    # slide an 8x8 window over the lattice and keep the windows holding the most cells
    wins = []
    lo_x, hi_x = sorted((ix.min(), ix.max() - 7))
    lo_y, hi_y = sorted((iy.min(), iy.max() - 7))
    for ox in range(lo_x, hi_x + 1):
        for oy in range(lo_y, hi_y + 1):
            n = int(((ix >= ox) & (ix < ox + 8) & (iy >= oy) & (iy < oy + 8)).sum())
            wins.append((n, ox, oy))
    if not wins:
        return []
    best_n = max(w[0] for w in wins)
    x_a, y_a = cx[anchor] - s / 2, cy[anchor] - s / 2
    return [(x_a + ox * s, y_a + oy * s, 8 * s, 8 * s) for n, ox, oy in wins if n >= best_n - 2]


def _dedupe(rects, tol=4):
    seen, out = set(), []
    for r in rects:
        key = tuple(int(round(v / tol)) for v in r)
        if key not in seen:
            seen.add(key)
            out.append(r)
    return out


# --------------------------------------------------------------------------
# Public API
# --------------------------------------------------------------------------
def detect_board(img_bgr: np.ndarray) -> Board | None:
    """Detect the most likely chess board in a BGR image. Returns None if none found."""
    H, W = img_bgr.shape[:2]
    f = min(1.0, WORK_MAX_DIM / max(H, W))
    small = cv2.resize(img_bgr, (int(W * f), int(H * f)), interpolation=cv2.INTER_AREA) if f < 1 else img_bgr
    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
    sh, sw = gray.shape

    big, cells = _square_contours(gray)
    cands = big + _lattice_candidates(cells)
    if 0.85 < sw / sh < 1.18:
        cands.append((2, 2, sw - 4, sh - 4))
    cands = _dedupe(cands)
    # biggest candidates first, cap the count for speed
    cands.sort(key=lambda r: -r[2] * r[3])
    cands = cands[:120]

    energy = _GridEnergy(gray)
    results = []
    for (x, y, w, h) in cands:
        rx, ry, rw, rh = energy.refine(x, y, w, h)
        if not 0.88 < rw / rh < 1.12:
            continue
        sc, light, dark = checker_score(small, rx, ry, rw, rh)
        if sc >= ACCEPT_SCORE:
            results.append((sc, rw * rh, (rx, ry, rw, rh), light, dark))
    if not results:
        return None

    # best score; on a near tie prefer the larger one
    top = max(r[0] for r in results)
    close = [r for r in results if r[0] >= top - 0.03]
    sc, _, (rx, ry, rw, rh), light, dark = max(close, key=lambda r: r[1])
    return Board(int(round(rx / f)), int(round(ry / f)), int(round(rw / f)), int(round(rh / f)),
                 sc, light, dark)


def verify_board(img_bgr: np.ndarray, board: Board) -> bool:
    """Cheap check that a previously detected board is still at the same spot."""
    sc, _, _ = checker_score(img_bgr, *board.rect)
    return sc >= ACCEPT_SCORE * 0.9


def refine_locked_board(img_bgr: np.ndarray, board: Board) -> Board | None:
    """Refine a locked rectangle locally, returning None when it moved materially."""
    H, W = img_bgr.shape[:2]
    scale = min(1.0, WORK_MAX_DIM / max(H, W))
    small = (cv2.resize(img_bgr, (int(W * scale), int(H * scale)),
                        interpolation=cv2.INTER_AREA) if scale < 1 else img_bgr)
    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
    energy = _GridEnergy(gray)
    x, y, w, h = (v * scale for v in board.rect)
    rx, ry, rw, rh = energy.refine(x, y, w, h)
    rect = tuple(int(round(v / scale)) for v in (rx, ry, rw, rh))
    tolerance = max(1.0, board.w / 8 * 0.02)
    if max(abs(a - b) for a, b in zip(board.rect, rect)) > tolerance:
        return None
    score, light, dark = checker_score(img_bgr, *rect)
    if score < ACCEPT_SCORE * 0.9:
        return None
    return Board(*rect, score, light, dark)


def rectify_board_photo(img_bgr: np.ndarray, corners, size: int = 1024) -> np.ndarray:
    """Perspective-correct a photo using four user-selected board corners."""
    height, width = img_bgr.shape[:2]
    points = np.asarray(corners, dtype=np.float32)
    if points.shape != (4, 2) or not np.isfinite(points).all():
        raise ValueError("Select exactly four board corners.")
    if ((points[:, 0] < 0).any() or (points[:, 0] >= width).any()
            or (points[:, 1] < 0).any() or (points[:, 1] >= height).any()):
        raise ValueError("Board corners must be inside the photo.")
    contour = np.round(points).astype(np.int32).reshape(-1, 1, 2)
    if not cv2.isContourConvex(contour) or cv2.contourArea(contour) < 4000:
        raise ValueError("The four board corners must enclose a clear board area.")
    if not 256 <= size <= 2048:
        raise ValueError("Rectified board size must be between 256 and 2048 pixels.")
    destination = np.asarray(
        [[0, 0], [size - 1, 0], [size - 1, size - 1], [0, size - 1]],
        dtype=np.float32,
    )
    transform = cv2.getPerspectiveTransform(points, destination)
    return cv2.warpPerspective(
        img_bgr, transform, (size, size), flags=cv2.INTER_CUBIC,
        borderMode=cv2.BORDER_REPLICATE,
    )
