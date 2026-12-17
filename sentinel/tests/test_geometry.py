import numpy as np
import pytest

from sentinel.vision.geometry import (
    mask_checks,
    mask_to_polygon,
    mask_to_tight_bbox,
    solidity,
    validate_box,
    validate_shape,
)


def test_box_bounds():
    validate_box((0, 0, 10, 10), 10, 10)
    for bad in [(0, 0, 11, 10), (-1, 0, 5, 5), (5, 5, 5, 9), (9, 0, 5, 5), (0, 0, 10, 10.0)]:
        with pytest.raises(ValueError):
            validate_box(bad, 10, 10)


def test_rectangle_and_polygon_shapes():
    validate_shape("rectangle", [0, 0, 5, 5], 10, 10)
    validate_shape("polygon", [0, 0, 5, 0, 5, 5, 0, 5], 10, 10)
    with pytest.raises(ValueError):
        validate_shape("polygon", [0, 0, 5, 0], 10, 10)
    with pytest.raises(ValueError):
        validate_shape("ellipse", [0, 0, 5, 5], 10, 10)


def test_tight_bbox_and_polygon():
    m = np.zeros((20, 20), np.uint8)
    m[5:9, 4:12] = 255
    assert mask_to_tight_bbox(m) == (4, 5, 12, 9)
    poly = mask_to_polygon(m)
    assert len(poly) >= 3


def test_empty_mask_rejected():
    with pytest.raises(ValueError):
        mask_to_tight_bbox(np.zeros((8, 8), np.uint8))
    with pytest.raises(ValueError):
        mask_to_polygon(np.zeros((8, 8), np.uint8))


def test_mask_checks_reasons():
    hw = (20, 20)
    assert mask_checks(np.ones((20, 20), np.uint8) * 255, hw) == ["mask_too_large"]
    tiny = np.zeros((20, 20), np.uint8)
    tiny[0, 0] = 1
    assert "mask_too_small" in mask_checks(tiny, hw)
    assert mask_checks(np.zeros((10, 10), np.uint8), hw) == ["mask_shape_mismatch"]


def test_solidity():
    disc = np.zeros((41, 41), np.uint8)
    cv = __import__("cv2")
    cv.circle(disc, (20, 20), 15, 255, -1)
    assert solidity(disc) > 0.95