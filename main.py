"""Chess board detector - command line entry point.

Usage:
  python main.py                       # local web app at http://localhost:8000 (default)
  python main.py overlay               # macOS: draw markings directly on the board
  python main.py live                  # watch the screen, print FEN on every change
  python main.py image shot.png        # analyze a screenshot file
  python main.py calibrate             # learn your site's piece set (start position on screen)
  python main.py monitors              # list monitors
"""
from __future__ import annotations

import argparse
import os
import sys
import time

import cv2

from chessvision import (Templates, ascii_board, calibrate, detect_board, lichess_url,
                         square_name)
from chessvision.pieces import CUSTOM_TEMPLATES
from chessvision.pipeline import process


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------
def annotate(img, res):
    """Draw detected board, grid, square names and recognized pieces."""
    out = img.copy()
    b = res["board"]
    thick = max(2, b.w // 300)
    cv2.rectangle(out, (b.x, b.y), (b.x + b.w, b.y + b.h), (0, 255, 0), thick + 1)
    for i in range(1, 8):
        xi = int(b.x + i * b.w / 8)
        yi = int(b.y + i * b.h / 8)
        cv2.line(out, (xi, b.y), (xi, b.y + b.h), (0, 200, 255), 1)
        cv2.line(out, (b.x, yi), (b.x + b.w, yi), (0, 200, 255), 1)
    fs = max(0.35, b.w / 8 / 160)
    for r in range(8):
        for c in range(8):
            x, y, w, h = b.cell_rect(r, c)
            name = square_name(r, c, res["white_bottom"])
            cv2.putText(out, name, (x + 3, y + int(14 * fs / 0.4)), cv2.FONT_HERSHEY_SIMPLEX,
                        fs, (255, 0, 255), 1, cv2.LINE_AA)
            info = res["grid"][r][c]
            if info.occupied:
                sym = info.piece if info.color == "w" else info.piece.lower()
                col = (0, 0, 255) if info.color == "w" else (255, 128, 0)
                cv2.putText(out, sym, (x + w // 2 - int(12 * fs / 0.4), y + h - 6),
                            cv2.FONT_HERSHEY_SIMPLEX, fs * 2.2, col, 2, cv2.LINE_AA)
    return out


def print_result(res, templates):
    b = res["board"]
    print(f"\nBoard at x={b.x} y={b.y} size={b.w}x{b.h}  (confidence {b.score:.2f})")
    print(f"Light squares BGR={b.light}  dark squares BGR={b.dark}")
    print(f"Orientation: {'white' if res['white_bottom'] else 'black'} at bottom")
    print(f"Templates: {os.path.basename(templates.source) if templates else 'none'}")
    print(ascii_board(res["map"]))
    print("FEN:", res["fen"])
    print("Analyze:", lichess_url(res["fen"]))


def parse_region(s):
    if not s:
        return None
    parts = [int(v) for v in s.split(",")]
    if len(parts) != 4:
        raise SystemExit("--region must be x,y,w,h")
    return tuple(parts)


# --------------------------------------------------------------------------
# Commands
# --------------------------------------------------------------------------
def cmd_image(args):
    img = cv2.imread(args.path)
    if img is None:
        raise SystemExit(f"Cannot read image: {args.path}")
    templates = Templates.load(args.templates)
    t = time.time()
    res = process(img, templates, args.orientation)
    if res is None:
        print("No chess board found.")
        return 1
    print_result(res, templates)
    print(f"Time: {(time.time() - t) * 1000:.0f} ms")
    out = args.out or os.path.splitext(args.path)[0] + "_detected.png"
    cv2.imwrite(out, annotate(img, res))
    print("Annotated image:", out)
    return 0


def cmd_calibrate(args):
    if args.image:
        img = cv2.imread(args.image)
        if img is None:
            raise SystemExit(f"Cannot read image: {args.image}")
    else:
        from chessvision.capture import Screen
        print("Put a board in the STARTING position on screen. Capturing in", end="", flush=True)
        for i in range(args.delay, 0, -1):
            print(f" {i}", end="", flush=True)
            time.sleep(1)
        print()
        img = Screen(args.monitor, parse_region(args.region)).grab()
    board = detect_board(img)
    if board is None:
        print("No chess board found.")
        return 1
    try:
        templates, wb = calibrate(img, board)
    except ValueError as e:
        print("Calibration failed:", e)
        return 1
    out = args.out or CUSTOM_TEMPLATES
    templates.save(out)
    print(f"Calibrated ({'white' if wb else 'black'} at bottom). Templates saved to {out}")
    return 0


def cmd_live(args):
    from chessvision.capture import Screen
    screen = Screen(args.monitor, parse_region(args.region))
    templates = Templates.load(args.templates)
    print("Watching the screen. Press q in the preview window (or Ctrl+C) to stop.")
    if not args.no_window:
        print("Keys: q = quit, r = re-detect board, c = calibrate (start position on screen)")
    board, last_fen, last_seen = None, None, True
    win = "Chess board detector"
    try:
        while True:
            t = time.time()
            img = screen.grab()
            res = process(img, templates, args.orientation, board)
            if res is None:
                board = None
                if last_seen:
                    print("No chess board on screen...")
                last_seen = False
                view = img
            else:
                last_seen = True
                board = res["board"]
                if res["fen"] != last_fen:
                    last_fen = res["fen"]
                    print_result(res, templates)
                view = annotate(img, res)
            if not args.no_window:
                # show only the board area so the preview is not detected as a 2nd board
                if res is not None:
                    b = res["board"]
                    pad = b.w // 10
                    view = view[max(b.y - pad, 0):b.y + b.h + pad, max(b.x - pad, 0):b.x + b.w + pad]
                scale = args.preview / max(view.shape[:2])
                view = cv2.resize(view, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
                cv2.imshow(win, view)
                key = cv2.waitKey(1) & 0xFF
                if key == ord("q"):
                    break
                if key == ord("r"):
                    board, last_fen = None, None
                if key == ord("c") and res is not None:
                    try:
                        tpl, _ = calibrate(img, res["board"])
                        tpl.save(CUSTOM_TEMPLATES)
                        templates, last_fen = Templates.load(CUSTOM_TEMPLATES), None
                        print("Calibrated and saved", CUSTOM_TEMPLATES)
                    except ValueError as e:
                        print("Calibration failed:", e)
            time.sleep(max(0.0, args.interval - (time.time() - t)))
    except KeyboardInterrupt:
        pass
    finally:
        cv2.destroyAllWindows()
    return 0


def cmd_overlay(args):
    try:
        from chessvision import overlay
    except ImportError as e:
        print("Overlay not available:", e)
        print("On macOS run: pip install pyobjc-framework-Quartz   (or use: python main.py live)")
        return 1
    overlay.run(process, Templates.load(args.templates), args)
    return 0


def cmd_web(args):
    from chessvision.webapp import run
    return run(args)


def cmd_monitors(_args):
    from chessvision.capture import list_monitors
    for i, m in enumerate(list_monitors(), start=1):
        print(f"{i}: {m['width']}x{m['height']} at ({m['left']},{m['top']})")
    return 0


COMMANDS = {"web", "live", "overlay", "image", "calibrate", "monitors"}


def main(argv=None):
    p = argparse.ArgumentParser(description="Detect a chess board on screen and read the position.")
    sub = p.add_subparsers(dest="cmd")

    def common(sp):
        sp.add_argument("--orientation", choices=["auto", "white", "black"], default="auto",
                        help="which side is at the bottom (default: auto)")
        sp.add_argument("--templates", help="path to a templates .npz file")

    wp = sub.add_parser("web", help="web app: localhost by default; use --host 0.0.0.0 for Wi-Fi access")
    wp.add_argument("--host", default="127.0.0.1",
                    help="bind address (default: 127.0.0.1; use 0.0.0.0 for LAN access)")
    wp.add_argument("--port", type=int, default=8000)
    wp.add_argument("--no-browser", action="store_true", help="do not open the browser automatically")
    wp.add_argument("--allowed-host", action="append", metavar="NAME",
                    help="public host name when served behind a hosting proxy (repeatable; "
                         "also CHESSVISION_ALLOWED_HOSTS=a.com,b.com)")
    wp.add_argument("--stockfish", help="path to the stockfish binary (auto-detected)")
    wp.add_argument("--think", type=float, default=0.4, help="engine thinking time per move, seconds")
    wp.add_argument("--threads", type=int, default=2, help="engine CPU threads")
    wp.add_argument("--stable", type=int, default=2, help="frames a new position must stay unchanged")
    wp.set_defaults(func=cmd_web)

    lv = sub.add_parser("live", help="watch the screen")
    common(lv)
    lv.add_argument("--monitor", type=int, default=1)
    lv.add_argument("--region", help="only watch part of the screen: x,y,w,h")
    lv.add_argument("--interval", type=float, default=0.5, help="seconds between captures")
    lv.add_argument("--preview", type=int, default=520, help="preview window size in px")
    lv.add_argument("--no-window", action="store_true", help="terminal output only")
    lv.set_defaults(func=cmd_live)

    ov = sub.add_parser("overlay", help="macOS: draw markings directly on the on-screen board")
    common(ov)
    ov.add_argument("--monitor", type=int, default=1, help="screen number (1 = main screen)")
    ov.add_argument("--interval", type=float, default=0.4, help="seconds between captures")
    ov.add_argument("--hires", action="store_true", help="capture at full Retina resolution (slower)")
    ov.add_argument("--no-names", action="store_true", help="hide square names (a1..h8)")
    ov.add_argument("--no-moves", action="store_true", help="do not highlight the last move")
    ov.add_argument("--side", choices=["off", "bottom", "white", "black"], default="off",
                    help="start with move suggestions for the bottom side or either color (default: off)")
    ov.add_argument("--panel", action="store_true",
                    help="show the small Off/White/Black control panel (hidden by default)")
    ov.add_argument("--stable", type=int, default=2,
                    help="frames a new position must stay unchanged before it is accepted (default 2)")
    ov.add_argument("--no-assumed-castling", action="store_true",
                    help="do not infer castling rights from kings and rooks on home squares")
    ov.add_argument("--stockfish", help="path to the stockfish binary (auto-detected)")
    ov.add_argument("--think", type=float, default=0.4, help="engine thinking time per move, seconds")
    ov.add_argument("--threads", type=int, default=2, help="engine CPU threads")
    ov.set_defaults(func=cmd_overlay)

    im = sub.add_parser("image", help="analyze an image file")
    common(im)
    im.add_argument("path")
    im.add_argument("--out", help="where to save the annotated image")
    im.set_defaults(func=cmd_image)

    ca = sub.add_parser("calibrate", help="learn piece templates from the starting position")
    ca.add_argument("--image", help="use an image file instead of the screen")
    ca.add_argument("--monitor", type=int, default=1)
    ca.add_argument("--region", help="x,y,w,h")
    ca.add_argument("--delay", type=int, default=3, help="countdown seconds before capture")
    ca.add_argument("--out", help="where to save templates")
    ca.set_defaults(func=cmd_calibrate)

    mo = sub.add_parser("monitors", help="list monitors")
    mo.set_defaults(func=cmd_monitors)

    argv = list(sys.argv[1:] if argv is None else argv)
    # no subcommand given (e.g. `python main.py --interval 0.2`) -> use the platform default
    if not argv or (argv[0] not in COMMANDS and argv[0] not in ("-h", "--help")):
        argv = ["web"] + argv
    args = p.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
