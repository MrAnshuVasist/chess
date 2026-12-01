"""Debounce successive board maps; legal turn history lives in OverlayPosition."""
from __future__ import annotations

START_PLACEMENT = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR"


class Tracker:
    def __init__(self, stable: int = 2):
        self.stable = max(1, stable)
        self.reset()

    def reset(self):
        self.pending, self.pending_n = None, 0
        self.placement = None
        self.map = None

    def update(self, bmap: dict, placement: str, stable: int | None = None) -> bool:
        """Feed a frame; a still image can override the normal multi-frame debounce."""
        if placement == self.placement:
            self.pending, self.pending_n = None, 0
            return False
        if placement == self.pending:
            self.pending_n += 1
        else:
            self.pending, self.pending_n = placement, 1
        if self.pending_n < max(1, stable if stable is not None else self.stable):
            return False
        self.pending, self.pending_n = None, 0
        self.placement, self.map = placement, bmap
        return True
