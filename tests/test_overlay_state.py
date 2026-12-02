"""Legal move-history tests for the on-screen overlay."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import chess

from chessvision.overlay_state import OverlayPosition, _board_map
from chessvision.position import to_fen
from chessvision.tracker import START_PLACEMENT, Tracker


def observe(position, board):
    placement = board.board_fen()
    position.update(_board_map(board), placement)


def test_tracks_turn_castling_and_en_passant():
    position = OverlayPosition()
    board = chess.Board()
    position.update(_board_map(board), START_PLACEMENT)

    for move in ("e2e4", "e7e5", "g1f3", "b8c6", "f1c4", "g8f6"):
        board.push_uci(move)
        observe(position, board)
    assert position.history_known
    assert position.stm == "w"
    assert position.fen(_board_map(board), "w").split()[2] == "KQkq"

    board.push_uci("e1g1")
    observe(position, board)
    assert position.fen(_board_map(board), "b").split()[2] == "kq"
    assert position.stm == "b"


def test_tracks_en_passant_right_from_observed_history():
    position = OverlayPosition()
    board = chess.Board()
    position.update(_board_map(board), START_PLACEMENT)
    for move in ("e2e4", "a7a6", "e4e5", "d7d5"):
        board.push_uci(move)
        observe(position, board)

    assert position.fen(_board_map(board), "w").split()[3] == "d6"


def test_unknown_or_skipped_history_disables_special_rights():
    position = OverlayPosition()
    board = chess.Board()
    board.push_uci("e2e4")
    board.push_uci("e7e5")
    board_map = _board_map(board)

    position.update(board_map, board.board_fen())
    assert not position.history_known
    assert position.stm is None
    assert position.fen(board_map, "w").split()[2:4] == ["KQkq", "-"]
    assert position.fen(board_map, "w", assume_castling=False).split()[2:4] == ["-", "-"]

    position = OverlayPosition()
    start = chess.Board()
    position.update(_board_map(start), START_PLACEMENT)
    start.push_uci("e2e4")
    start.push_uci("e7e5")
    observe(position, start)
    assert not position.history_known
    assert position.stm is None
    assert position.fen(_board_map(start), "w").split()[2:4] == ["KQkq", "-"]

    position = OverlayPosition()
    initial = chess.Board()
    initial_map = _board_map(initial)
    position.update(initial_map, START_PLACEMENT)
    misread = initial_map.copy()
    misread["e2"] = "Q"
    position.update(misread, to_fen(misread).split()[0])
    assert not position.history_known
    assert position.stm is None


def test_single_still_image_can_bypass_video_debounce():
    tracker = Tracker(stable=2)
    previous = {"e1": "K", "e8": "k"}
    placement = to_fen(previous).split()[0]

    assert tracker.update(previous, placement, stable=1)
    assert tracker.map == previous


def test_midgame_join_recovers_turn_after_one_unique_legal_move():
    game = chess.Board()
    for move in ("e2e4", "e7e5", "g1f3", "b8c6"):
        game.push_uci(move)

    position = OverlayPosition()
    position.update(_board_map(game), game.board_fen())
    assert position.stm is None

    game.push_uci("f1b5")
    position.update(_board_map(game), game.board_fen())
    assert position.history_known
    assert position.stm == "b"

    game.push_uci("a7a6")
    position.update(_board_map(game), game.board_fen())
    assert position.stm == "w"


def test_repeated_moves_keep_track_across_many_half_moves():
    game = chess.Board()
    position = OverlayPosition()
    position.update(_board_map(game), START_PLACEMENT)

    moves = (
        "e2e4", "e7e5", "g1f3", "b8c6", "f1c4", "g8f6",
        "e1g1", "f8c5", "d2d3", "d7d6",
    )
    for index, uci in enumerate(moves):
        game.push_uci(uci)
        assert position.update(_board_map(game), game.board_fen())
        assert position.history_known
        assert position.stm == ("b" if index % 2 == 0 else "w")


def test_assumed_turn_tracks_selected_side_then_observed_moves():
    game = chess.Board()
    for move in ("e2e4", "e7e5", "g1f3"):
        game.push_uci(move)

    position = OverlayPosition()
    current = _board_map(game)
    position.update(current, game.board_fen())
    assert position.assume_turn("b")
    assert position.stm == "b"
    assert position.turn_assumed
    assert not position.history_known
    assert position.fen(current, "b").split()[1] == "b"
    assert position.fen(current, "b").split()[3] == "-"

    assert position.assume_turn("w")
    assert position.stm == "w"
    assert position.turn_assumed

    game.push_uci("a7a6")
    position.update(_board_map(game), game.board_fen())
    assert position.history_known
    assert position.stm == "w"
    assert not position.turn_assumed


def test_assumed_turn_resumes_tracking_when_selected_side_moves():
    game = chess.Board()
    for move in ("e2e4", "e7e5", "g1f3"):
        game.push_uci(move)

    position = OverlayPosition()
    position.update(_board_map(game), game.board_fen())
    assert position.assume_turn("b")

    game.push_uci("a7a6")
    position.update(_board_map(game), game.board_fen())
    assert position.history_known
    assert position.stm == "w"
    assert not position.turn_assumed


def test_unknown_history_assumes_home_square_castling_and_can_disable_it():
    game = chess.Board()
    game.push_uci("e2e4")
    current = _board_map(game)
    position = OverlayPosition()
    position.update(current, game.board_fen())

    assert position.fen(current, "w").split()[2] == "KQkq"
    assert position.fen(current, "w", assume_castling=False).split()[2] == "-"


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
