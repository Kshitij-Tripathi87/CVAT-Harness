import pytest

from sentinel.ui.overlay_math import CanvasTransform, roundtrip_error

FRAME = (240, 320)
BOX = (10, 20, 100, 160)


@pytest.mark.parametrize("zoom", [1.0, 2.5, 4.0])
@pytest.mark.parametrize("pan", [(0.0, 0.0), (-37.5, 12.25), (123.0, -45.0)])
def test_box_maps_linearly_and_roundtrips(zoom, pan):
    t = CanvasTransform(zoom, pan[0], pan[1], FRAME)
    x1, y1, x2, y2 = t.box_to_screen(BOX)
    assert x2 - x1 == pytest.approx((BOX[2] - BOX[0]) * zoom)
    assert y2 - y1 == pytest.approx((BOX[3] - BOX[1]) * zoom)
    err = roundtrip_error(t, [(BOX[0], BOX[1]), (BOX[2], BOX[3])])
    assert err < 1e-9


def test_points_outside_frame_rejected():
    t = CanvasTransform(1.0, 0, 0, FRAME)
    with pytest.raises(ValueError):
        t.to_screen(321, 10)
    with pytest.raises(ValueError):
        t.to_screen(10, -1)


def test_invalid_transform_rejected():
    with pytest.raises(ValueError):
        CanvasTransform(0, 0, 0, FRAME)
    with pytest.raises(ValueError):
        CanvasTransform(1, 0, 0, (0, 10))