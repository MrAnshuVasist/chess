import cv2
import numpy as np
import pytest

from chessvision.board_detector import checker_score, rectify_board_photo


def test_rectifies_a_perspective_photo_to_a_square_board():
    board = np.zeros((256, 256, 3), dtype=np.uint8)
    for row in range(8):
        for col in range(8):
            color = (220, 220, 220) if (row + col) % 2 else (60, 90, 130)
            board[row * 32:(row + 1) * 32, col * 32:(col + 1) * 32] = color

    corners = np.asarray([[45, 28], [315, 60], [345, 325], [25, 300]], dtype=np.float32)
    transform = cv2.getPerspectiveTransform(
        np.asarray([[0, 0], [255, 0], [255, 255], [0, 255]], dtype=np.float32),
        corners,
    )
    photo = cv2.warpPerspective(board, transform, (380, 360))

    corrected = rectify_board_photo(photo, corners, size=256)
    score, _, _ = checker_score(corrected, 0, 0, 256, 256)
    assert corrected.shape == (256, 256, 3)
    assert score > 0.8


def test_rejects_bad_board_corners():
    image = np.zeros((400, 400, 3), dtype=np.uint8)
    crossed = [[30, 30], [350, 350], [30, 350], [350, 30]]
    with pytest.raises(ValueError, match="corners"):
        rectify_board_photo(image, crossed)
