import os
import tempfile
from unittest.mock import patch

import chess
import chess.pgn

from chessvision.game_library import GameLibrary, analyze_game


PGN = """[Event "Club game"]
[Site "Local"]
[Date "2026.01.01"]
[White "White"]
[Black "Black"]
[Result "1-0"]

1. e4 e5 2. Nf3 Nc6 1-0
"""


class FakeScore:
    def __init__(self, value):
        self.value = value

    def white(self):
        return self

    def score(self, mate_score=None):
        return self.value


class FakeEngine:
    def __init__(self):
        self.position_count = 0

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def analyse(self, board, _limit):
        if board.ply() == 0:
            return {"score": FakeScore(100), "pv": [chess.Move.from_uci("e2e4")]}
        return {"score": FakeScore(-100), "pv": [next(iter(board.legal_moves))]}


def test_import_export_and_opening_stats_use_local_pgn_storage():
    with tempfile.TemporaryDirectory() as directory:
        library = GameLibrary(directory)
        game = library.import_pgn(PGN)

        assert game["white"] == "White"
        assert game["plies"] == 4
        assert library.list_games()[0]["id"] == game["id"]
        assert "1. e4 e5 2. Nf3 Nc6" in library.get_pgn(game["id"])
        assert library.opening_stats() == [{
            "line": "1.e4 e5 2.Nf3 Nc6",
            "games": 1,
            "white_wins": 1,
            "draws": 0,
            "black_wins": 0,
        }]


def test_import_rejects_bad_pgn_multiple_games_and_invalid_ids():
    with tempfile.TemporaryDirectory() as directory:
        library = GameLibrary(directory)
        for pgn in ("", "not a game", PGN + "\n" + PGN):
            try:
                library.import_pgn(pgn)
            except ValueError:
                pass
            else:
                raise AssertionError("Invalid PGN should be rejected.")
        try:
            library.get_game("../outside")
        except ValueError as error:
            assert "Invalid game ID" in str(error)
        else:
            raise AssertionError("Invalid IDs must not access files.")


def test_review_creates_a_puzzle_without_exposing_solution_in_puzzle_list():
    with tempfile.TemporaryDirectory() as directory:
        library = GameLibrary(directory)
        game = library.import_pgn(PGN.replace("1. e4", "1. d4"))
        with patch("chessvision.game_library.chess.engine.SimpleEngine.popen_uci",
                   return_value=FakeEngine()):
            review = analyze_game(game["id"], library.get_game(game["id"]), "/fake/stockfish")
        library.save_review(game["id"], review)

        assert library.list_games()[0]["reviewed"]
        puzzles = library.list_puzzles()
        assert puzzles and puzzles[0]["id"] == review["puzzles"][0]["id"]
        assert "best_san" not in puzzles[0]
        assert not library.check_puzzle(puzzles[0]["id"], "e2e3")["correct"]
        result = library.check_puzzle(puzzles[0]["id"], "e2e4")
        assert result["correct"] and result["solution"] == "e4"
        assert library.list_puzzles()[0]["solved"]
        annotated = library.get_pgn(game["id"], annotated=True)
        assert "Engine best: e4" in annotated
        assert "?" in annotated


def test_delete_removes_game_review_and_its_puzzle_progress():
    with tempfile.TemporaryDirectory() as directory:
        library = GameLibrary(directory)
        game = library.import_pgn(PGN)
        library.save_review(game["id"], {"moves": [], "puzzles": []})
        library.delete_game(game["id"])
        assert library.list_games() == []
        assert library.list_puzzles() == []
        assert not os.path.exists(os.path.join(directory, f"{game['id']}.review.json"))


def test_puzzle_accepts_san_answers():
    with tempfile.TemporaryDirectory() as directory:
        library = GameLibrary(directory)
        game = library.import_pgn(PGN.replace("1. e4", "1. d4"))
        with patch("chessvision.game_library.chess.engine.SimpleEngine.popen_uci",
                   return_value=FakeEngine()):
            review = analyze_game(game["id"], library.get_game(game["id"]), "/fake/stockfish")
        library.save_review(game["id"], review)
        puzzle_id = library.list_puzzles()[0]["id"]

        assert not library.check_puzzle(puzzle_id, "e3")["correct"]
        assert library.check_puzzle(puzzle_id, "Qxe9")["message"].startswith("That is not")
        assert library.check_puzzle(puzzle_id, "e4")["correct"]


def test_corrupt_files_do_not_break_listings():
    with tempfile.TemporaryDirectory() as directory:
        library = GameLibrary(directory)
        game = library.import_pgn(PGN)
        bad_id = "00000000-0000-4000-8000-000000000000"
        with open(os.path.join(directory, f"{bad_id}.pgn"), "w", encoding="utf-8") as f:
            f.write("not a pgn")
        with open(os.path.join(directory, f"{bad_id}.review.json"), "w", encoding="utf-8") as f:
            f.write("{broken")

        assert [g["id"] for g in library.list_games()] == [game["id"]]
        assert library.list_puzzles() == []
        stats = library.opening_stats()
        assert stats == [{"line": "1.e4 e5 2.Nf3 Nc6", "games": 1, "white_wins": 1,
                          "draws": 0, "black_wins": 0}]
