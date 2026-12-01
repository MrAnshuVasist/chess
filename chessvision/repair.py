"""Sanity repair of a misread board: a real position has exactly one king per side
and no pawns on the first/last rank. Uses the per-type match scores of every cell."""
from __future__ import annotations


def _relabel(info, exclude):
    cand = {k: v for k, v in (info.scores or {}).items() if k not in exclude}
    if cand:
        info.piece = max(cand, key=cand.get)
        info.conf = cand[info.piece]


def repair(grid) -> int:
    """Fix impossible readings in place. Returns the number of squares changed."""
    changed = 0
    cells = [(r, c, grid[r][c]) for r in range(8) for c in range(8)
             if grid[r][c].occupied and grid[r][c].scores]
    for color in "wb":
        mine = [x for x in cells if x[2].color == color]
        kings = [x for x in mine if x[2].piece == "K"]
        if len(kings) > 1:
            keep = max(kings, key=lambda x: x[2].scores.get("K", -1))
            for x in kings:
                if x is not keep:
                    _relabel(x[2], {"K"})
                    changed += 1
        elif not kings and mine:
            x = max(mine, key=lambda x: x[2].scores.get("K", -1))
            x[2].piece = "K"
            x[2].conf = -1.0
            x[2].forced = True
            changed += 1
    for r, c, info in cells:
        if info.piece == "P" and r in (0, 7):
            _relabel(info, {"P", "K"})
            changed += 1
    return changed
