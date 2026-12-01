"""Accuracy check on synthetic endgames. Run: python -m pytest tests/test_synthetic.py."""
import os
import random
import sys

import cv2
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))

from chessvision import analyze_board, calibrate, detect_board, to_board_map  # noqa: E402
from chessvision.pipeline import process  # noqa: E402
from make_test_board import FONT, THEMES, render  # noqa: E402

def run(n=15, seed=1):
    if FONT is None:
        print("SKIP: No font with chess symbols is installed")
        return True
    import chess

    rnd = random.Random(seed)
    ok_boards = good = total = 0
    per_theme = max(1, n // len(THEMES))
    for theme in THEMES:
        start_img = cv2.cvtColor(np.asarray(render(
            chess.STARTING_FEN, theme, cell=64, seed=seed)[0]), cv2.COLOR_RGB2BGR)
        start_board = detect_board(start_img)
        if start_board is None:
            continue
        tpl, _ = calibrate(start_img, start_board)
        for i in range(per_theme):
            game = chess.Board()
            for _ in range(rnd.randint(12, 50)):
                if game.is_game_over():
                    break
                game.push(rnd.choice(list(game.legal_moves)))
            target = rnd.randint(3, 14)
            removable = [sq for sq, piece in game.piece_map().items()
                         if piece.piece_type != chess.KING]
            rnd.shuffle(removable)
            while len(game.piece_map()) > target and removable:
                game.remove_piece_at(removable.pop())
            assert 3 <= len(game.piece_map()) <= 14
            fen, flip = game.board_fen(), rnd.random() < 0.5
            pil, _ = render(fen, theme, flip, cell=rnd.choice([48, 64, 80]), seed=i)
            img = cv2.cvtColor(np.asarray(pil), cv2.COLOR_RGB2BGR)
            detected = detect_board(img)
            if detected is None:
                continue
            ok_boards += 1
            grid = analyze_board(img, detected, tpl)
            got = to_board_map(grid, not flip)
            want = {chess.square_name(sq): piece.symbol()
                    for sq, piece in game.piece_map().items()}
            total += 64
            good += sum(got.get(chess.square_name(sq)) == want.get(chess.square_name(sq))
                        for sq in chess.SQUARES)
    acc = good / max(total, 1)
    expected = per_theme * len(THEMES)
    print(f"boards found {ok_boards}/{expected}, square accuracy {acc:.1%}")
    return ok_boards == expected and acc >= 0.97


def test_synthetic():
    assert run()


def test_locked_board_relocates_after_eight_pixel_shift():
    if FONT is None:
        return
    import chess

    image = cv2.cvtColor(np.asarray(render(
        chess.STARTING_FEN, "brown", cell=64, seed=5)[0]), cv2.COLOR_RGB2BGR)
    previous = detect_board(image)
    shift = np.float32([[1, 0, 8], [0, 1, 0]])
    moved = cv2.warpAffine(image, shift, (image.shape[1], image.shape[0]),
                           borderValue=(40, 42, 46))
    result = process(moved, None, "white", previous)

    assert result is not None
    assert result["board"].x >= previous.x + 6


if __name__ == "__main__":
    sys.exit(0 if run() else 1)
