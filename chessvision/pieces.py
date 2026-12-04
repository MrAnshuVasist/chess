"""Per-square analysis: is there a piece, which color, which type.

Piece type is found by matching the piece silhouette against templates.
Templates come from `calibrate` (learned from your own site/theme, most
accurate) or the bundled generic set.
"""
from __future__ import annotations

import os
from dataclasses import dataclass

import cv2
import numpy as np

from .board_detector import Board

CELL = 64          # every square is resized to CELL x CELL
FEAT = 32          # silhouette feature size
PIECE_TYPES = "PNBRQK"
BACK_RANK = "RNBQKBNR"

HERE = os.path.dirname(os.path.abspath(__file__))
TEMPLATE_DIR = os.path.join(os.path.dirname(HERE), "templates")
# Learned/custom templates may live outside the code (e.g. a hosting disk): CHESSVISION_TEMPLATE_DIR.
USER_TEMPLATE_DIR = os.path.abspath(os.path.expanduser(
    os.environ.get("CHESSVISION_TEMPLATE_DIR") or TEMPLATE_DIR))
LEARNED_TEMPLATES = os.path.join(USER_TEMPLATE_DIR, "learned.npz")
CUSTOM_TEMPLATES = os.path.join(USER_TEMPLATE_DIR, "custom.npz")
GENERIC_TEMPLATES = os.path.join(TEMPLATE_DIR, "generic.npz")


@dataclass
class CellInfo:
    occupied: bool
    lum: float = 0.0              # median brightness of the piece
    sil: np.ndarray | None = None  # FEAT x FEAT float silhouette
    gray: np.ndarray | None = None  # FEAT x FEAT gray patch
    color: str | None = None      # 'w' / 'b'
    piece: str | None = None      # 'P','N',...
    conf: float = 0.0
    scores: dict | None = None    # best similarity per piece type (own color only)
    forced: bool = False


# --------------------------------------------------------------------------
# Cell extraction
# --------------------------------------------------------------------------
def extract_cells(img: np.ndarray, board: Board) -> np.ndarray:
    """Return array (8, 8, CELL, CELL, 3) of the board squares, row 0 = top."""
    x, y, w, h = board.rect
    crop = img[max(y, 0):y + h, max(x, 0):x + w]
    crop = cv2.resize(crop, (8 * CELL, 8 * CELL), interpolation=cv2.INTER_AREA)
    return crop.reshape(8, CELL, 8, CELL, 3).swapaxes(1, 2)


def analyze_cell(cell: np.ndarray) -> CellInfo:
    c = cell.astype(np.float32)
    ring = 4
    border = np.concatenate([c[:ring].reshape(-1, 3), c[-ring:].reshape(-1, 3),
                             c[:, :ring].reshape(-1, 3), c[:, -ring:].reshape(-1, 3)])
    bg = np.median(border, axis=0)                       # square color (handles highlights)
    dist = np.linalg.norm(c - bg, axis=2)

    m = int(CELL * 0.08)
    mask = np.zeros((CELL, CELL), np.uint8)
    mask[m:-m, m:-m] = (dist[m:-m, m:-m] > 40).astype(np.uint8)
    # join broken thin outlines (e.g. white piece on a light square) before filling
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))

    # fill the piece outline -> full silhouette (independent of square color)
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    contours = [k for k in contours if cv2.contourArea(k) > 12]
    if not contours:
        return CellInfo(False)
    sil = np.zeros_like(mask)
    cv2.drawContours(sil, contours, -1, 1, thickness=cv2.FILLED)
    sil = cv2.morphologyEx(sil, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))

    area = sil.sum() / (CELL * CELL)
    ys, xs = np.nonzero(sil)
    bh = (ys.max() - ys.min() + 1) / CELL
    # small blobs = move-hint dots, coordinate labels, noise
    if area < 0.07 or bh < 0.38:
        return CellInfo(False)

    gray = cv2.cvtColor(cell, cv2.COLOR_BGR2GRAY)
    # piece brightness = share of NON-dark pixels inside the (eroded) silhouette.
    # Black pieces are mostly dark; white pieces are dark only along the outline.
    core = cv2.erode(sil, np.ones((3, 3), np.uint8))
    if core.sum() < 30:
        core = sil
    lum = 255.0 * float((gray[core > 0] >= 110).mean())
    sil_f = cv2.resize(sil.astype(np.float32), (FEAT, FEAT), interpolation=cv2.INTER_AREA)
    g = cv2.resize(gray.astype(np.float32), (FEAT, FEAT), interpolation=cv2.INTER_AREA)
    return CellInfo(True, lum, sil_f, g)


def _split_colors(infos):
    """Assign 'w'/'b' to occupied cells by piece brightness."""
    occ = [i for i in infos if i.occupied]
    if not occ:
        return
    lums = np.array([i.lum for i in occ], np.float32)
    thr = 128.0
    if len(lums) >= 2 and lums.max() - lums.min() > 60:
        # 1D 2-means, kept inside a sane range
        lo, hi = float(lums.min()), float(lums.max())
        for _ in range(10):
            t = (lo + hi) / 2
            if (lums <= t).any():
                lo = float(lums[lums <= t].mean())
            if (lums > t).any():
                hi = float(lums[lums > t].mean())
        thr = float(np.clip((lo + hi) / 2, 90, 170))
    for i in occ:
        i.color = "w" if i.lum > thr else "b"


# --------------------------------------------------------------------------
# Templates
# --------------------------------------------------------------------------
class Templates:
    def __init__(self, data: dict[str, list[tuple[np.ndarray, np.ndarray]]], source: str):
        self.data = data          # key 'wP' -> list of (sil, gray)
        self.source = source
        self._stack = None        # lazily built (signature, keys, starts, matrices)

    def _stacked(self):
        """All samples stacked into arrays so one cell is scored against every template at once."""
        signature = tuple((key, len(items), id(items)) for key, items in self.data.items())
        if self._stack is not None and self._stack[0] == signature:
            return self._stack
        keys, starts, sils, grays = [], [], [], []
        for key, items in self.data.items():
            if not items:
                continue
            keys.append(key)
            starts.append(len(sils))
            for sil, gray in items:
                sils.append(np.asarray(sil, np.float32).ravel())
                grays.append(np.asarray(gray, np.float64).ravel())
        if sils:
            sil_arr = np.stack(sils)
            mask = (sil_arr > 0.5).astype(np.float64)
            mg = mask * np.stack(grays)
            stack = {"sil": sil_arr, "sil_sum": sil_arr.sum(axis=1, dtype=np.float64),
                     "mask": mask, "mg": mg, "mgg": mg * np.stack(grays)}
        else:
            stack = None
        self._stack = (signature, keys, np.asarray(starts, np.intp), stack)
        return self._stack

    @classmethod
    def load(cls, path: str | None = None) -> "Templates | None":
        paths = [path] if path else [GENERIC_TEMPLATES, CUSTOM_TEMPLATES, LEARNED_TEMPLATES]
        loaded: list[Templates] = []
        for p in paths:
            if p and os.path.exists(p):
                with np.load(p) as z:
                    grouped: dict = {}
                    for name in z.files:
                        key, idx, kind = name.split("__")
                        grouped.setdefault(key, {}).setdefault(int(idx), {})[kind] = z[name]
                loaded_data = {
                    key: [(values[i]["sil"], values[i]["gray"]) for i in sorted(values)]
                    for key, values in grouped.items()
                }
                loaded.append(cls(loaded_data, p))
        if not loaded:
            return None
        if path:
            source = path
        elif any(t.source == LEARNED_TEMPLATES for t in loaded):
            source = "learned"
        elif any(t.source == CUSTOM_TEMPLATES for t in loaded):
            source = "custom"
        else:
            source = "generic"
        return cls.merge(loaded, source)

    @classmethod
    def merge(cls, templates: list["Templates"], source: str) -> "Templates":
        data: dict[str, list[tuple[np.ndarray, np.ndarray]]] = {}
        for template in templates:
            for key, samples in template.data.items():
                target = data.setdefault(key, [])
                for sample in samples:
                    if not any(np.array_equal(sample[0], old[0])
                               and np.array_equal(sample[1], old[1]) for old in target):
                        target.append(sample)
        return cls(data, source)

    def save(self, path: str):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        arrays = {}
        for key, items in self.data.items():
            for i, (sil, gray) in enumerate(items):
                arrays[f"{key}__{i}__sil"] = sil
                arrays[f"{key}__{i}__gray"] = gray
        np.savez_compressed(path, **arrays)

    def scores(self, info: CellInfo) -> dict:
        """Best similarity for every piece type of the cell's color: {'P': 0.7, 'N': 0.5, ...}."""
        return {key[1]: score for key, score in self.score_all(info).items()
                if key[0] == info.color}

    def score_all(self, info: CellInfo) -> dict:
        """Score all templates once, avoiding duplicate work during color resolution."""
        _sig, keys, starts, stack = self._stacked()
        if not keys:
            return {}
        best = np.maximum.reduceat(_similarities(info, stack), starts)
        return {key: float(score) for key, score in zip(keys, best)}

    def resolve_color(self, info: CellInfo, all_scores: dict | None = None) -> str:
        """Correct brightness-based color when a strong template match disagrees."""
        if all_scores is None:
            all_scores = self.score_all(info)
        if not all_scores:
            return info.color
        best_key = max(all_scores, key=all_scores.get)
        if best_key[0] == info.color:
            return info.color
        current_best = max(
            (score for key, score in all_scores.items() if key[0] == info.color),
            default=-1.0,
        )
        if all_scores[best_key] >= 0.68 and all_scores[best_key] - current_best >= 0.08:
            return best_key[0]
        return info.color

    def classify(self, info: CellInfo) -> tuple[str, float]:
        sc = self.scores(info)
        if not sc:
            return "P", -1.0
        best = max(sc, key=sc.get)
        return best, sc[best]


def _similarity(info: CellInfo, sil: np.ndarray, gray: np.ndarray) -> float:
    a, b = info.sil, sil
    iou = float(np.minimum(a, b).sum() / max(np.maximum(a, b).sum(), 1e-6))
    # inner detail: correlate gray values inside both silhouettes
    m = (a > 0.5) & (b > 0.5)
    ncc = 0.0
    if m.sum() > 20:
        x, y = info.gray[m], gray[m]
        x, y = x - x.mean(), y - y.mean()
        den = np.sqrt((x * x).sum() * (y * y).sum())
        ncc = float((x * y).sum() / den) if den > 1e-6 else 0.0
    return 0.75 * iou + 0.25 * max(ncc, 0.0)


def _similarities(info: CellInfo, stack: dict) -> np.ndarray:
    """Vectorized `_similarity` of one cell against every stacked template -> (N,) scores.

    The masked correlation is expanded into sums (n, Sx, Sy, Sxx, Syy, Sxy) that are plain
    matrix-vector products, so no (N, FEAT, FEAT) temporaries are needed besides the IoU.
    """
    a = info.sil.astype(np.float32, copy=False).ravel()
    inter = np.minimum(stack["sil"], a).sum(axis=1, dtype=np.float64)
    union = np.maximum(stack["sil_sum"] + float(a.sum(dtype=np.float64)) - inter, 1e-6)
    iou = inter / union

    inside = (a > 0.5).astype(np.float64)
    x = info.gray.astype(np.float64).ravel() * inside
    mask, mg = stack["mask"], stack["mg"]
    n = mask @ inside
    sx, sxx = mask @ x, mask @ (x * x)
    sy, syy, sxy = mg @ inside, stack["mgg"] @ inside, mg @ x
    safe = np.maximum(n, 1.0)
    num = sxy - sx * sy / safe
    var = np.maximum(sxx - sx * sx / safe, 0.0) * np.maximum(syy - sy * sy / safe, 0.0)
    den = np.sqrt(var)
    ncc = np.where((n > 20) & (den > 1e-6), num / np.maximum(den, 1e-12), 0.0)
    return 0.75 * iou + 0.25 * np.maximum(ncc, 0.0)


# --------------------------------------------------------------------------
# High level
# --------------------------------------------------------------------------
def analyze_board(img: np.ndarray, board: Board, templates: Templates | None):
    """Return 8x8 list of CellInfo (screen orientation, row 0 = top)."""
    cells = extract_cells(img, board)
    grid = [[analyze_cell(cells[r, c]) for c in range(8)] for r in range(8)]
    flat = [i for row in grid for i in row]
    _split_colors(flat)
    for i in flat:
        if i.occupied:
            if templates:
                all_scores = templates.score_all(i)
                i.color = templates.resolve_color(i, all_scores)
                i.scores = {key[1]: score for key, score in all_scores.items()
                            if key[0] == i.color}
                i.piece = max(i.scores, key=i.scores.get) if i.scores else "P"
                i.conf = i.scores[i.piece] if i.scores else -1.0
            else:
                i.piece, i.conf = "P", 0.0
    return grid


def white_at_bottom(grid) -> bool:
    w = [r for r in range(8) for c in range(8) if grid[r][c].occupied and grid[r][c].color == "w"]
    b = [r for r in range(8) for c in range(8) if grid[r][c].occupied and grid[r][c].color == "b"]
    if not w or not b:
        return True
    score = float(np.mean(w) - np.mean(b))
    white_pawns = [r for r in range(8) for c in range(8)
                   if grid[r][c].occupied and grid[r][c].color == "w"
                   and grid[r][c].piece == "P"]
    black_pawns = [r for r in range(8) for c in range(8)
                   if grid[r][c].occupied and grid[r][c].color == "b"
                   and grid[r][c].piece == "P"]
    if white_pawns and black_pawns:
        score += 1.5 if np.mean(white_pawns) > np.mean(black_pawns) else -1.5
    for color, sign in (("w", 1), ("b", -1)):
        kings = [r for r in range(8) for c in range(8)
                 if grid[r][c].occupied and grid[r][c].color == color
                 and grid[r][c].piece == "K"]
        if kings:
            row = float(np.mean(kings))
            score += sign * (0.25 if row > 3.5 else -0.25)
    home_score = 0
    for row in range(8):
        for c in range(8):
            info = grid[row][c]
            if not info.occupied or info.piece is None or info.piece not in "RNBQ":
                continue
            if row >= 6:
                home_score += 1 if info.color == "w" else -1
            elif row <= 1:
                home_score += 1 if info.color == "b" else -1
    if home_score:
        score += 0.25 if home_score > 0 else -0.25
    return score >= 0


def calibrate(img: np.ndarray, board: Board) -> tuple[Templates, bool]:
    """Learn templates from a board showing the standard starting position.

    Returns (templates, white_at_bottom). Raises ValueError if the position
    on screen is not the starting position.
    """
    cells = extract_cells(img, board)
    grid = [[analyze_cell(cells[r, c]) for c in range(8)] for r in range(8)]
    _split_colors([i for row in grid for i in row])
    occ = np.array([[grid[r][c].occupied for c in range(8)] for r in range(8)])
    expected = np.zeros((8, 8), bool)
    expected[[0, 1, 6, 7]] = True
    if (occ != expected).any():
        bad = int((occ != expected).sum())
        raise ValueError(f"Board is not in the starting position ({bad} squares differ). "
                         "Set up a new game / starting position and try again.")
    wb = white_at_bottom(grid)
    data: dict = {}
    for r in (0, 1, 6, 7):
        for c in range(8):
            info = grid[r][c]
            file_idx = c if wb else 7 - c
            ptype = "P" if r in (1, 6) else BACK_RANK[file_idx]
            key = info.color + ptype
            data.setdefault(key, []).append((info.sil, info.gray))
    missing = [c + p for c in "wb" for p in PIECE_TYPES if c + p not in data]
    if missing:
        raise ValueError(f"Could not separate piece colors cleanly (missing {missing}).")
    return Templates(data, CUSTOM_TEMPLATES), wb


# --------------------------------------------------------------------------
# Learning helpers (used by the web app)
# --------------------------------------------------------------------------
def looks_like_start(grid) -> bool:
    """True when the occupancy/colors are those of a starting position (any piece style)."""
    for r in range(8):
        for c in range(8):
            if grid[r][c].occupied != (r in (0, 1, 6, 7)):
                return False
    top = {grid[r][c].color for r in (0, 1) for c in range(8)}
    bot = {grid[r][c].color for r in (6, 7) for c in range(8)}
    return len(top) == 1 and len(bot) == 1 and top != bot


def learn_from_fen(img: np.ndarray, board: Board, fen: str, existing: dict | None = None,
                   max_per_key: int = 30):
    """Add template samples from a board whose position (FEN) is known.

    Works with any position (puzzle screenshots too) and both orientations.
    Returns (templates_data_dict, white_at_bottom, samples_added).
    Raises ValueError when the FEN does not match what is on screen.
    """
    rows = fen.split()[0].split("/")
    fg = []
    for row in rows:
        line: list = []
        for ch in row:
            if ch.isdigit():
                line += [None] * int(ch)
            elif ch in "PNBRQKpnbrqk":
                line.append(ch)
            else:
                raise ValueError(f"Bad character {ch!r} in FEN")
        fg.append(line)
    if len(fg) != 8 or any(len(line) != 8 for line in fg):
        raise ValueError("FEN must describe an 8x8 board")

    cells = extract_cells(img, board)
    grid = [[analyze_cell(cells[r, c]) for c in range(8)] for r in range(8)]
    _split_colors([i for row in grid for i in row])

    best = None
    for wb in (True, False):
        occupancy_errors = color_errors = 0
        for r in range(8):
            for c in range(8):
                want = fg[r][c] if wb else fg[7 - r][7 - c]
                info = grid[r][c]
                if (want is None) == info.occupied:
                    occupancy_errors += 1
                if (want is not None and info.occupied
                        and ("w" if want.isupper() else "b") != info.color):
                    color_errors += 1
        score = (occupancy_errors, color_errors)
        if best is None or score < best[0]:
            best = (score, wb)
    (occupancy_errors, color_errors), wb = best
    if occupancy_errors > 1:
        raise ValueError(f"The FEN does not match the board on screen ({occupancy_errors} squares differ). "
                         "Check the FEN (and that the whole board is visible).")
    if color_errors:
        raise ValueError(
            f"The detected piece colours disagree with the FEN on {color_errors} squares. "
            "Check the board orientation and piece colours before teaching."
        )

    data = {k: list(v) for k, v in (existing or {}).items()}
    added = 0
    for r in range(8):
        for c in range(8):
            want = fg[r][c] if wb else fg[7 - r][7 - c]
            info = grid[r][c]
            if want is None or not info.occupied:
                continue
            key = ("w" if want.isupper() else "b") + want.upper()
            samples = data.setdefault(key, [])
            if any(np.array_equal(info.sil, sil) and np.array_equal(info.gray, gray)
                   for sil, gray in samples):
                continue
            samples.append((info.sil, info.gray))
            data[key] = samples[-max_per_key:]
            added += 1
    return data, wb, added
