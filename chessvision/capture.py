"""Screen capture (macOS / Windows / Linux) via mss."""
from __future__ import annotations

import numpy as np
import mss


class Screen:
    def __init__(self, monitor: int = 1, region: tuple[int, int, int, int] | None = None):
        self.sct = mss.mss()
        mons = self.sct.monitors
        if monitor >= len(mons):
            raise SystemExit(f"Monitor {monitor} not found. Available: 1..{len(mons) - 1}")
        m = mons[monitor]
        if region:
            x, y, w, h = region
            self.area = {"left": m["left"] + x, "top": m["top"] + y, "width": w, "height": h}
        else:
            self.area = m

    def grab(self) -> np.ndarray:
        """Return the screen as a BGR numpy image (physical pixels on Retina)."""
        shot = np.asarray(self.sct.grab(self.area))
        return np.ascontiguousarray(shot[:, :, :3])


def list_monitors():
    with mss.mss() as sct:
        return sct.monitors[1:]
