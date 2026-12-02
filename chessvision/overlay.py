"""Transparent on-screen overlay (macOS): draws the detection directly on top of
the real chess board, plus an optional best-move arrow for the side you pick.

- Borderless, transparent, always-on-top, click-through window covering one screen.
- Excluded from screen capture, and the screen is captured *below* the overlay,
  so our own markings never confuse the detector.
- A small floating panel with buttons: Off | White | Black (suggestions are off by default).
- Requires: pip install pyobjc-framework-Quartz chess  and  brew install stockfish
"""
from __future__ import annotations

import math
import sys
import threading
import time
import traceback

import numpy as np

if sys.platform != "darwin":
    raise ImportError("The on-board overlay is only available on macOS.")

import objc
import Quartz
from AppKit import (NSApplication, NSApplicationActivationPolicyAccessory, NSBackingStoreBuffered,
                    NSBezierPath, NSButton, NSColor, NSCompositingOperationClear, NSFont,
                    NSFontAttributeName, NSForegroundColorAttributeName, NSLineCapStyleRound,
                    NSPanel, NSRectFillUsingOperation, NSScreen, NSSegmentedControl,
                    NSSegmentSwitchTrackingSelectOne, NSStatusWindowLevel,
                    NSStrokeColorAttributeName, NSStrokeWidthAttributeName, NSTextField, NSView,
                    NSWindow, NSWindowCollectionBehaviorCanJoinAllSpaces,
                    NSWindowCollectionBehaviorFullScreenAuxiliary,
                    NSWindowCollectionBehaviorStationary, NSWindowSharingNone,
                    NSWindowStyleMaskBorderless, NSWindowStyleMaskNonactivatingPanel,
                    NSWindowStyleMaskTitled, NSWindowStyleMaskUtilityWindow)
from Foundation import NSMakeRect, NSObject, NSString, NSTimer
from PyObjCTools import AppHelper

from .overlay_state import OverlayPosition, describe_invalid_position
from .pipeline import calibrate_starting_style
from .position import ascii_board, lichess_url, square_name, square_to_cell
from .tracker import START_PLACEMENT

SIDES = [None, "bottom", "w", "b"]  # panel segments: Off | Bottom | White | Black


# --------------------------------------------------------------------------
# Screen capture below our own window
# --------------------------------------------------------------------------
def _cgimage_to_bgr(cg) -> np.ndarray:
    w, h = Quartz.CGImageGetWidth(cg), Quartz.CGImageGetHeight(cg)
    bpr = Quartz.CGImageGetBytesPerRow(cg)
    data = Quartz.CGDataProviderCopyData(Quartz.CGImageGetDataProvider(cg))
    arr = np.frombuffer(data, np.uint8).reshape(h, bpr // 4, 4)[:, :w, :3]   # BGRA -> BGR
    return np.ascontiguousarray(arr)


class ScreenCaptureError(RuntimeError):
    pass


class BelowWindowCapture:
    """Capture one screen, skipping the overlay window (and everything above it)."""

    def __init__(self, screen_frame, primary_height: float, hires: bool):
        f = screen_frame
        # AppKit uses bottom-left origin, CoreGraphics uses top-left origin
        self.rect = Quartz.CGRectMake(f.origin.x, primary_height - (f.origin.y + f.size.height),
                                      f.size.width, f.size.height)
        self.opt = Quartz.kCGWindowImageBestResolution if hires else Quartz.kCGWindowImageNominalResolution
        self.window_number = 0
        self._mss = None

    def grab(self) -> np.ndarray:
        capture_error = None
        try:
            cg = Quartz.CGWindowListCreateImage(self.rect, Quartz.kCGWindowListOptionOnScreenBelowWindow,
                                                self.window_number, self.opt)
            if cg is not None:
                return _cgimage_to_bgr(cg)
        except Exception as e:
            capture_error = e
        # fallback: plain capture (our windows are marked as not capturable)
        try:
            import mss
            if self._mss is None:
                self._mss = mss.mss()
            r = self.rect
            shot = np.asarray(self._mss.grab({"left": int(r.origin.x), "top": int(r.origin.y),
                                              "width": int(r.size.width), "height": int(r.size.height)}))
            return np.ascontiguousarray(shot[:, :, :3])
        except Exception as e:
            coregraphics = str(capture_error) if capture_error else "returned no image"
            raise ScreenCaptureError(
                f"CoreGraphics {coregraphics}; mss fallback failed: {e}. "
                "Check Screen Recording permission."
            ) from e

    def close(self):
        if self._mss is not None:
            self._mss.close()


# --------------------------------------------------------------------------
# Drawing
# --------------------------------------------------------------------------
def _rgba(r, g, b, a=1.0):
    return NSColor.colorWithCalibratedRed_green_blue_alpha_(r, g, b, a)


class OverlayView(NSView):
    def initWithFrame_(self, frame):
        self = objc.super(OverlayView, self).initWithFrame_(frame)
        if self is None:
            return None
        self.scene = None          # dict prepared by the controller (in view points)
        self.show_names = True
        return self

    def isFlipped(self):
        return True                # top-left origin, same as images

    @objc.python_method
    def _text(self, s, x, y, size, color, bold=True, outline=True):
        font = NSFont.boldSystemFontOfSize_(size) if bold else NSFont.systemFontOfSize_(size)
        attrs = {NSFontAttributeName: font, NSForegroundColorAttributeName: color}
        if outline:
            # negative stroke width = fill + outline, readable on any square color
            attrs[NSStrokeColorAttributeName] = _rgba(0, 0, 0, 0.9)
            attrs[NSStrokeWidthAttributeName] = -3.0
        NSString.stringWithString_(s).drawAtPoint_withAttributes_((x, y), attrs)

    @objc.python_method
    def _arrow(self, x1, y1, x2, y2, width):
        dx, dy = x2 - x1, y2 - y1
        length = math.hypot(dx, dy)
        if length < 1:
            return
        ux, uy = dx / length, dy / length
        head = width * 2.2
        bx, by = x2 - ux * head, y2 - uy * head          # where the head starts
        _rgba(0.1, 0.85, 0.25, 0.8).set()
        shaft = NSBezierPath.bezierPath()
        shaft.moveToPoint_((x1, y1))
        shaft.lineToPoint_((bx, by))
        shaft.setLineWidth_(width)
        shaft.setLineCapStyle_(NSLineCapStyleRound)
        shaft.stroke()
        px, py = -uy, ux                                   # perpendicular
        tip = NSBezierPath.bezierPath()
        tip.moveToPoint_((x2, y2))
        tip.lineToPoint_((bx + px * head * 0.75, by + py * head * 0.75))
        tip.lineToPoint_((bx - px * head * 0.75, by - py * head * 0.75))
        tip.closePath()
        tip.fill()

    @objc.python_method
    def _eval_bar(self, x, y, w, h, white_share, white_bottom, text):
        _rgba(0.15, 0.15, 0.15, 0.9).set()
        NSBezierPath.fillRect_(NSMakeRect(x, y, w, h))
        wh = h * white_share
        _rgba(0.95, 0.95, 0.95, 0.95).set()
        if white_bottom:
            NSBezierPath.fillRect_(NSMakeRect(x, y + h - wh, w, wh))
        else:
            NSBezierPath.fillRect_(NSMakeRect(x, y, w, wh))
        self._text(text, x - 2, y + h / 2 - 8, 11, _rgba(1.0, 0.85, 0.0, 1.0))

    def drawRect_(self, rect):
        NSColor.clearColor().set()
        NSRectFillUsingOperation(rect, NSCompositingOperationClear)
        sc = self.scene
        if not sc:
            return
        bx, by, bw, bh = sc["board"]
        cw, ch = bw / 8, bh / 8

        # changed squares (last move) - filled yellow
        for (x, y, w, h) in sc["changed"]:
            _rgba(1.0, 0.85, 0.0, 0.28).set()
            NSBezierPath.fillRect_(NSMakeRect(x, y, w, h))
            _rgba(1.0, 0.75, 0.0, 0.95).set()
            p = NSBezierPath.bezierPathWithRect_(NSMakeRect(x + 1.5, y + 1.5, w - 3, h - 3))
            p.setLineWidth_(3.0)
            p.stroke()

        # grid
        _rgba(0.0, 0.8, 1.0, 0.55).set()
        grid = NSBezierPath.bezierPath()
        for i in range(1, 8):
            grid.moveToPoint_((bx + i * cw, by))
            grid.lineToPoint_((bx + i * cw, by + bh))
            grid.moveToPoint_((bx, by + i * ch))
            grid.lineToPoint_((bx + bw, by + i * ch))
        grid.setLineWidth_(1.0)
        grid.stroke()

        # board outline
        _rgba(0.1, 1.0, 0.2, 0.95).set()
        frame = NSBezierPath.bezierPathWithRect_(NSMakeRect(bx, by, bw, bh))
        frame.setLineWidth_(3.0)
        frame.stroke()

        # square names + piece letters
        name_size = max(8.0, min(13.0, cw * 0.16))
        piece_size = max(10.0, cw * 0.32)
        for (x, y, name, piece, is_white) in sc["cells"]:
            if self.show_names:
                self._text(name, x + 3, y + 2, name_size, _rgba(1.0, 0.3, 1.0, 1.0), bold=False, outline=False)
            if piece:
                col = _rgba(1.0, 1.0, 1.0, 1.0) if is_white else _rgba(0.2, 0.6, 1.0, 1.0)
                self._text(piece, x + cw - piece_size * 0.9, y + ch - piece_size * 1.3, piece_size, col)

        # engine: best-move arrow + eval bar
        if sc.get("arrow"):
            self._arrow(*sc["arrow"], width=max(4.0, cw * 0.16))
        if sc.get("evalbar"):
            self._eval_bar(*sc["evalbar"])

        # status label above the board (or inside the top edge if no room)
        label_y = by - 26 if by > 30 else by + 4
        self._text(sc["label"], bx, label_y, 14, _rgba(0.1, 1.0, 0.2, 1.0))


# --------------------------------------------------------------------------
# Controller
# --------------------------------------------------------------------------
class OverlayController(NSObject):
    @objc.python_method
    def setup(self, process_fn, templates, args):
        self.process_fn = process_fn
        self.templates = templates
        self.args = args
        self.board = None
        self.last_placement = None
        self.position = OverlayPosition()
        self.missing_since = None
        self.side = {"white": "w", "black": "b", "bottom": "bottom"}.get(args.side)
        self.engine = None
        self.engine_error = None
        self._engine_starting = False
        self.pending, self.pending_n = None, 0   # debounce: candidate position + frames seen
        self.status_text = ""
        self.panel = self.segment = self.status = None
        self._state_lock = threading.RLock()
        self._frame_processing = False
        self._frame_thread = None
        self._closing = False
        self._last_frame_error = None
        self._auto_calibrated = False
        self._auto_calibration_retry_at = 0.0
        self._learning = False
        self.last_img = None
        self.last_board = None
        self.fen_field = self.teach_button = None

        screens = NSScreen.screens()
        if not screens:
            raise RuntimeError("macOS did not report any available screens.")
        if not 1 <= args.monitor <= len(screens):
            raise ValueError(f"--monitor must be between 1 and {len(screens)}.")
        idx = args.monitor - 1
        frame = screens[idx].frame()
        self.frame = frame
        self.capture = BelowWindowCapture(frame, screens[0].frame().size.height, args.hires)

        # ---- transparent click-through overlay ----
        win = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            frame, NSWindowStyleMaskBorderless, NSBackingStoreBuffered, False)
        win.setOpaque_(False)
        win.setBackgroundColor_(NSColor.clearColor())
        win.setHasShadow_(False)
        win.setIgnoresMouseEvents_(True)            # click-through: you can still play
        win.setLevel_(NSStatusWindowLevel)          # above normal windows
        win.setSharingType_(NSWindowSharingNone)    # never appear in screenshots
        win.setCollectionBehavior_(NSWindowCollectionBehaviorCanJoinAllSpaces
                                   | NSWindowCollectionBehaviorStationary
                                   | NSWindowCollectionBehaviorFullScreenAuxiliary)
        view = OverlayView.alloc().initWithFrame_(NSMakeRect(0, 0, frame.size.width, frame.size.height))
        view.show_names = not args.no_names
        win.setContentView_(view)
        win.setFrame_display_(frame, True)
        win.orderFrontRegardless()
        self.window, self.view = win, view
        self.capture.window_number = win.windowNumber()

        if getattr(args, "panel", False):          # the control panel is optional (no extra window)
            self._build_panel(frame)
        if self.side:
            self._start_engine()

        NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
            args.interval, self, "tick:", None, True)
        return self

    @objc.python_method
    def close(self):
        with self._state_lock:
            self._closing = True
            engine = self.engine
            self.engine = None
            frame_thread = self._frame_thread
        if frame_thread and frame_thread is not threading.current_thread():
            frame_thread.join(timeout=1.0)
        if engine:
            engine.close()
        if not frame_thread or not frame_thread.is_alive():
            self.capture.close()

    # ---------------- suggestion panel (Off | White | Black) ----------------
    @objc.python_method
    def _build_panel(self, frame):
        pw, ph = 390, 124
        px = frame.origin.x + max(10, frame.size.width - pw - 20)
        py = frame.origin.y + frame.size.height - ph - 60
        style = NSWindowStyleMaskTitled | NSWindowStyleMaskUtilityWindow | NSWindowStyleMaskNonactivatingPanel
        panel = NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
            NSMakeRect(px, py, pw, ph), style, NSBackingStoreBuffered, False)
        panel.setTitle_("Move suggestions")
        panel.setLevel_(NSStatusWindowLevel + 1)
        panel.setFloatingPanel_(True)
        panel.setHidesOnDeactivate_(False)          # stay visible while the browser is active
        panel.setBecomesKeyOnlyIfNeeded_(True)
        panel.setSharingType_(NSWindowSharingNone)
        panel.setCollectionBehavior_(NSWindowCollectionBehaviorCanJoinAllSpaces
                                     | NSWindowCollectionBehaviorFullScreenAuxiliary)

        seg = NSSegmentedControl.segmentedControlWithLabels_trackingMode_target_action_(
            ["Off", "Bottom", "White", "Black"], NSSegmentSwitchTrackingSelectOne, self, "sideChanged:")
        seg.setFrame_(NSMakeRect(10, 90, pw - 20, 26))
        seg.setSelectedSegment_(SIDES.index(self.side))
        status = NSTextField.labelWithString_("Suggestions off")
        status.setFrame_(NSMakeRect(12, 62, pw - 24, 18))
        status.setFont_(NSFont.systemFontOfSize_(12))

        fen_field = NSTextField.alloc().initWithFrame_(NSMakeRect(10, 16, pw - 92, 28))
        fen_field.setPlaceholderString_("FEN for the visible position")
        teach_button = NSButton.alloc().initWithFrame_(NSMakeRect(pw - 74, 16, 64, 28))
        teach_button.setTitle_("Teach")
        teach_button.setTarget_(self)
        teach_button.setAction_("teachFen:")
        panel.contentView().addSubview_(seg)
        panel.contentView().addSubview_(status)
        panel.contentView().addSubview_(fen_field)
        panel.contentView().addSubview_(teach_button)
        panel.orderFrontRegardless()
        self.panel, self.segment, self.status = panel, seg, status
        self.fen_field, self.teach_button = fen_field, teach_button

    def sideChanged_(self, sender):
        self.side = SIDES[int(sender.selectedSegment())]
        if self.side:
            name = {"bottom": "the side at the bottom", "w": "White", "b": "Black"}[self.side]
            print("Suggestions for", name,
                  "- use only for analysis, puzzles or bots (not rated games vs people).")
            self._start_engine()
        else:
            print("Suggestions off")
        self._set_status("Suggestions off" if not self.side else "Thinking...")

    def teachFen_(self, _sender):
        fen = self.fen_field.stringValue().strip() if self.fen_field is not None else ""
        if not fen:
            self._set_status("Enter the FEN for the visible position.")
            return
        if self.last_img is None or self.last_board is None:
            self._set_status("Waiting for a detected board before teaching.")
            return
        if self._learning:
            self._set_status("Already learning this position...")
            return
        self._learning = True
        self.teach_button.setEnabled_(False)
        self._set_status("Learning piece style from the visible position...")
        threading.Thread(
            target=self._learn_fen_worker,
            args=(self.last_img.copy(), self.last_board, fen, self.templates.data),
            daemon=True,
        ).start()

    @objc.python_method
    def _learn_fen_worker(self, img, board, fen, existing):
        trained = error = None
        added = 0
        try:
            from .pieces import LEARNED_TEMPLATES, Templates, learn_from_fen

            data, _white_bottom, added = learn_from_fen(img, board, fen, existing)
            if added == 0:
                raise ValueError("No pieces were learned; check the FEN and visible position.")
            Templates(data, LEARNED_TEMPLATES).save(LEARNED_TEMPLATES)
            trained = Templates.load()
        except Exception as e:
            error = e
            if not isinstance(e, ValueError):
                traceback.print_exc()
        try:
            AppHelper.callAfter(self._learning_complete, trained, added, error)
        except Exception:
            traceback.print_exc()

    @objc.python_method
    def _learning_complete(self, trained, added, error):
        self._learning = False
        if self.teach_button is not None:
            self.teach_button.setEnabled_(True)
        if error is not None:
            self._set_status(f"Learning failed: {error}")
            return
        self.templates = trained
        self.position.reset()
        self.last_placement = None
        self.pending, self.pending_n = None, 0
        if self.fen_field is not None:
            self.fen_field.setStringValue_("")
        self._set_status(f"Learned {added} visible pieces; saved for future runs.")

    @objc.python_method
    def _set_status(self, text):
        if text != self.status_text:
            self.status_text = text
            if self.side:
                print("Suggestion status:", text)      # visible even without the panel
        if self.status is not None:
            self.status.setStringValue_(text)

    @objc.python_method
    def _start_engine(self):
        """Launch Stockfish in a background thread (never blocks the UI); retried on every switch."""
        with self._state_lock:
            if self.engine or self._engine_starting or self._closing:
                return
            self.engine_error = None
            self._engine_starting = True
        threading.Thread(target=self._engine_worker, daemon=True).start()

    @objc.python_method
    def _engine_worker(self):
        try:
            try:
                from .engine import EngineAnalyzer, find_stockfish
            except ImportError:
                self.engine_error = "python-chess missing: pip install chess"
                return
            path = find_stockfish(self.args.stockfish)
            if not path:
                self.engine_error = "Stockfish not found: brew install stockfish"
                return
            try:
                engine = EngineAnalyzer(path, self.args.think, self.args.threads)
            except Exception as e:
                self.engine_error = f"Engine failed: {e}"
            else:
                with self._state_lock:
                    if self._closing:
                        engine.close()
                    else:
                        self.engine = engine
                AppHelper.callAfter(self._engine_ready)
        finally:
            with self._state_lock:
                self._engine_starting = False
            if self.engine_error:
                print(self.engine_error)

    @objc.python_method
    def _engine_ready(self):
        if not self._closing and self.side:
            self._set_status("Engine ready. Thinking...")

    # ---------------- main loop ----------------
    def tick_(self, _timer):
        try:
            self._tick()
        except Exception:
            traceback.print_exc()

    @objc.python_method
    def _tick(self):
        with self._state_lock:
            if self._closing or self._frame_processing:
                return
            self._frame_processing = True
            board = self.board
            self._frame_thread = threading.Thread(
                target=self._process_frame, args=(board,), daemon=True)
            thread = self._frame_thread
        try:
            thread.start()
        except Exception:
            with self._state_lock:
                self._frame_processing = False
            raise

    @objc.python_method
    def _process_frame(self, board):
        img = res = error = None
        try:
            img = self.capture.grab()
            res = self.process_fn(img, self.templates, self.args.orientation, board)
            if (res is not None and not self._auto_calibrated
                    and time.monotonic() >= self._auto_calibration_retry_at
                    and res["fen"].split()[0] != START_PLACEMENT):
                try:
                    learned = calibrate_starting_style(img, res, self.templates)
                except ValueError as calibration_error:
                    self._auto_calibration_retry_at = time.monotonic() + 5.0
                    print("Starting-position calibration failed:", calibration_error)
                else:
                    if learned is not None:
                        self.templates = learned
                        self._auto_calibrated = True
                        res = self.process_fn(
                            img, self.templates, self.args.orientation, res["board"])
                        print("Learned piece style from the starting position.")
        except Exception as e:
            error = e
        try:
            AppHelper.callAfter(self._frame_ready, img, res, error)
        except Exception:
            with self._state_lock:
                self._frame_processing = False
            traceback.print_exc()

    @objc.python_method
    def _frame_ready(self, img, res, error):
        with self._state_lock:
            self._frame_processing = False
            if self._closing:
                return
        if error is not None:
            self._frame_error(error)
            return
        self._last_frame_error = None
        if not self.side:
            self._set_status("Suggestions off")
        self._handle_frame(img, res)

    @objc.python_method
    def _frame_error(self, error):
        message = str(error)
        if message != self._last_frame_error:
            print("Overlay frame failed:", message)
            if not isinstance(error, ScreenCaptureError):
                traceback.print_exception(type(error), error, error.__traceback__)
            self._last_frame_error = message
        self._set_status(f"Frame failed: {message}")
        if self.missing_since is None:
            self.missing_since = time.time()
        if time.time() - self.missing_since > 1.0:
            self._clear_scene_and_history()

    @objc.python_method
    def _handle_frame(self, img, res):
        if res is None:
            # keep the last drawing briefly so a single bad frame does not flicker
            with self._state_lock:
                self.board = None
            self.pending, self.pending_n = None, 0
            if self.missing_since is None:
                self.missing_since = time.time()
                print("No chess board on screen...")
                self._set_status("No chess board detected.")
            if time.time() - self.missing_since > 1.0:
                self._clear_scene_and_history()
            return
        self.missing_since = None
        with self._state_lock:
            self.board = res["board"]
        self.last_img = img.copy()
        self.last_board = res["board"]

        placement = res["fen"].split()[0]
        if placement != self.last_placement:
            # ignore transient frames (piece in the air, animation, misread): wait until stable
            if placement == self.pending:
                self.pending_n += 1
            else:
                self.pending, self.pending_n = placement, 1
            if self.pending_n < max(1, getattr(self.args, "stable", 2)):
                return
            self.pending, self.pending_n = None, 0
            self.position.update(res["map"], placement)
            self.last_placement = placement
            print()
            print(ascii_board(res["map"]))
            print("FEN:", res["fen"], "| to move:",
                  {"w": "White", "b": "Black"}.get(self.position.stm, "unknown"))
            print("Analyze:", lichess_url(res["fen"]))

        if placement == self.last_placement:
            self.pending, self.pending_n = None, 0
        self.view.scene = self._scene(img, res)
        self.view.setNeedsDisplay_(True)

    @objc.python_method
    def _clear_scene_and_history(self):
        if self.view.scene is not None:
            self.view.scene = None
            self.view.setNeedsDisplay_(True)
        with self._state_lock:
            self.board = None
        self.last_img = None
        self.last_board = None
        self.position.reset()
        self.last_placement = None
        self.pending, self.pending_n = None, 0

    @objc.python_method
    def _suggestion(self, res):
        """Engine result for the selected side, or None. Updates the panel status."""
        if not self.side:
            return None
        chosen = ("w" if res["white_bottom"] else "b") if self.side == "bottom" else self.side
        name = "White" if chosen == "w" else "Black"
        if self.position.stm is None or self.position.turn_assumed:
            self.position.assume_turn(chosen)
        history_note = " (castling rights assumed)" if self.position.castling_assumed else ""
        if self.position.turn_assumed:
            history_note += f" (assuming {name} to move)"
        if not self.position.history_known:
            history_note += " (history unknown; en passant unavailable)"
        if self.engine_error:
            self._set_status(f"{self.engine_error}{history_note}")
            return None
        if not self.engine:
            self._set_status(f"Starting engine...{history_note}")
            return None
        uncertain = []
        for r, row in enumerate(res["grid"]):
            for c, info in enumerate(row):
                if not info.occupied:
                    continue
                scores = sorted((info.scores or {}).values(), reverse=True)
                if (getattr(info, "forced", False) or not scores or len(scores) < 2
                        or scores[0] - scores[1] < 0.12):
                    uncertain.append(square_name(r, c, res["white_bottom"]))
        if self.position.stm is None:
            self._set_status("Turn unknown - waiting for the next move.")
            return None
        if self.position.stm != chosen:
            self._set_status(f"Waiting for {name}'s turn...")
            return None
        fen = self.position.fen(
            res["map"], chosen,
            assume_castling=not getattr(self.args, "no_assumed_castling", False))
        if getattr(self.args, "no_assumed_castling", False):
            history_note = history_note.replace(" (castling rights assumed)", "")
        import chess
        board = chess.Board(fen)
        if not board.is_valid():
            self._set_status(
                f"Illegal position for {name}: {describe_invalid_position(board)}{history_note}")
            return None
        self.engine.submit(fen)
        r = self.engine.get(fen)          # non-blocking: runs on the UI thread every frame
        if r is None:
            self._set_status(f"Thinking...{history_note}")
            return None
        if "error" in r:
            self._set_status(f"{name}: {r['error']}{history_note}")
            return None
        from .engine import eval_text
        warning = f"   Uncertain squares: {', '.join(uncertain)}." if uncertain else ""
        self._set_status(f"{name} best: {r['san']}   eval {eval_text(r)}{history_note}{warning}")
        return r

    @objc.python_method
    def _scene(self, img, res):
        """Convert image-pixel geometry into view points."""
        s = img.shape[1] / self.frame.size.width          # pixels per point (2.0 on Retina hires)
        b = res["board"]
        wb = res["white_bottom"]
        cells, changed = [], []
        for r in range(8):
            for c in range(8):
                x, y, w, h = b.cell_rect(r, c)
                name = square_name(r, c, wb)
                info = res["grid"][r][c]
                piece = None
                if info.occupied:
                    piece = info.piece if info.color == "w" else info.piece.lower()
                cells.append((x / s, y / s, name, piece, info.color == "w"))
                if name in self.position.changed and not self.args.no_moves:
                    changed.append((x / s, y / s, w / s, h / s))

        scene = {
            "board": (b.x / s, b.y / s, b.w / s, b.h / s),
            "cells": cells,
            "changed": changed,
            "label": f"{'White' if wb else 'Black'} at bottom",
        }

        sug = self._suggestion(res)
        if sug:
            from .engine import eval_text, white_share

            def center(sq):
                r, c = square_to_cell(sq, wb)
                x, y, w, h = b.cell_rect(r, c)
                return (x + w / 2) / s, (y + h / 2) / s

            (x1, y1), (x2, y2) = center(sug["from"]), center(sug["to"])
            scene["arrow"] = (x1, y1, x2, y2)
            bar_w = max(10.0, b.w / s * 0.035)
            bar_x = b.x / s - bar_w - 6
            if bar_x < 0:                                   # no room on the left
                bar_x = (b.x + b.w) / s + 6
            scene["evalbar"] = (bar_x, b.y / s, bar_w, b.h / s, white_share(sug), wb, eval_text(sug))
            scene["label"] += f"   best: {sug['san']} ({eval_text(sug)})"
        elif self.side and self.status_text:
            scene["label"] += f"   [{self.status_text}]"      # why there is no arrow
        return scene


def run(process_fn, templates, args):
    app = NSApplication.sharedApplication()
    app.setActivationPolicy_(NSApplicationActivationPolicyAccessory)   # no Dock icon
    controller = OverlayController.alloc().init().setup(process_fn, templates, args)
    print("Overlay running on screen", args.monitor, "- markings are drawn on the board itself.")
    if getattr(args, "panel", False):
        print("Use the panel to choose a side; enter the visible position's FEN and click Teach "
              "to learn a new piece style.")
    else:
        print("No control panel (add --panel to show it). Use --side bottom|white|black for suggestions.")
    print("Press Ctrl+C in this terminal to stop.")
    try:
        AppHelper.runEventLoop(installInterrupt=True)
    finally:
        controller.close()