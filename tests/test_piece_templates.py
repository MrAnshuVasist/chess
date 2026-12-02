"""Template merging and cross-color matching tests."""
import os
import sys
import tempfile
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np

from chessvision.engine import find_stockfish
from chessvision import pieces
from chessvision.pieces import CellInfo, Templates, white_at_bottom
from chessvision.repair import repair


def test_explicit_stockfish_path_must_be_an_executable_file():
    with tempfile.TemporaryDirectory() as folder:
        directory = os.path.join(folder, "stockfish")
        os.mkdir(directory)
        text_file = os.path.join(folder, "not-executable")
        with open(text_file, "w", encoding="utf-8") as f:
            f.write("not an engine")
        os.chmod(text_file, 0o644)

        assert find_stockfish(directory) is None
        assert find_stockfish(text_file) is None


def test_strong_template_match_corrects_color():
    sil = np.zeros((32, 32), np.float32)
    sil[4:28, 12:20] = 1
    gray = np.zeros((32, 32), np.float32)
    gray[4:28, 12:20] = np.arange(24, dtype=np.float32)[:, None]
    other_sil = np.zeros_like(sil)
    other_sil[9:23, 8:24] = 1
    info = CellInfo(True, sil=sil, gray=gray, color="w")
    templates = Templates({"bK": [(sil, gray)], "wK": [(other_sil, gray)]}, "test")

    assert templates.resolve_color(info) == "b"


def test_equal_cross_color_scores_keep_brightness_color():
    sil = np.ones((32, 32), np.float32)
    gray = np.zeros((32, 32), np.float32)
    info = CellInfo(True, sil=sil, gray=gray, color="w")
    templates = Templates({"bP": [(sil, gray)], "wP": [(sil, gray)]}, "test")

    assert templates.resolve_color(info) == "w"


def test_default_load_merges_and_deduplicates_template_files():
    with tempfile.TemporaryDirectory() as folder:
        generic = os.path.join(folder, "generic.npz")
        custom = os.path.join(folder, "custom.npz")
        learned = os.path.join(folder, "learned.npz")
        sil = np.zeros((32, 32), np.float32)
        gray = np.zeros((32, 32), np.float32)
        other_sil = np.ones((32, 32), np.float32)
        arrays = {"bP__0__sil": sil, "bP__0__gray": gray}
        np.savez_compressed(generic, **arrays)
        np.savez_compressed(custom, **arrays)
        np.savez_compressed(
            learned,
            bP__0__sil=other_sil,
            bP__0__gray=gray,
        )
        with patch.multiple(
            pieces,
            GENERIC_TEMPLATES=generic,
            CUSTOM_TEMPLATES=custom,
            LEARNED_TEMPLATES=learned,
        ):
            templates = Templates.load()

    assert templates is not None
    assert templates.source == "learned"
    assert len(templates.data["bP"]) == 2


def test_forced_missing_king_is_marked_uncertain():
    grid = [[CellInfo(False) for _ in range(8)] for _ in range(8)]
    grid[6][4] = CellInfo(True, color="w", piece="Q", conf=0.9,
                          scores={"K": 0.4, "Q": 0.9})

    assert repair(grid) == 1
    assert grid[6][4].piece == "K"
    assert grid[6][4].forced
    assert grid[6][4].conf < 0


def test_orientation_uses_pawn_direction_and_king_cues():
    grid = [[CellInfo(False) for _ in range(8)] for _ in range(8)]
    placements = (
        (7, 0, "w", "K"), (6, 0, "w", "P"),
        (0, 0, "w", "N"), (0, 1, "w", "B"), (0, 2, "w", "Q"),
        (0, 7, "b", "K"), (1, 7, "b", "P"),
        (6, 7, "b", "N"), (7, 7, "b", "R"),
    )
    for row, col, color, piece in placements:
        grid[row][col] = CellInfo(True, color=color, piece=piece)

    assert white_at_bottom(grid)


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)


def test_vectorized_scores_match_scalar_similarity():
    rng = np.random.default_rng(7)

    def sample():
        sil = (rng.random((pieces.FEAT, pieces.FEAT)) > 0.4).astype(np.float32)
        return sil, (rng.random((pieces.FEAT, pieces.FEAT)) * 255).astype(np.float32)

    data = {key: [sample() for _ in range(n)] for key, n in (("wP", 3), ("bN", 1), ("wK", 5))}
    templates = Templates(data, "test")
    for _ in range(5):
        sil, gray = sample()
        info = CellInfo(True, 200.0, sil, gray, color="w")
        expected = {key: max(pieces._similarity(info, s, g) for s, g in items)
                    for key, items in data.items()}
        got = templates.score_all(info)
        assert got.keys() == expected.keys()
        assert all(abs(got[k] - expected[k]) < 1e-5 for k in expected)
        assert templates.scores(info).keys() == {"P", "K"}
