from __future__ import annotations

import numpy as np
import pytest

from sentinel.vision import optical_flow


def frames():
    previous = np.zeros((32, 40, 3), dtype=np.uint8)
    current = np.zeros_like(previous)
    return previous, current


def flow_field(height, width, dx, dy=0.0):
    field = np.zeros((height, width, 2), dtype=np.float32)
    field[..., 0] = dx
    field[..., 1] = dy
    return field


def test_optical_flow_propagates_mask_in_current_frame_coordinates(monkeypatch):
    previous, current = frames()
    mask = np.zeros(previous.shape[:2], dtype=bool)
    mask[10:20, 6:14] = True
    fields = [
        flow_field(32, 40, 2.0),   # previous -> current
        flow_field(32, 40, -2.0),  # current -> previous
    ]
    monkeypatch.setattr(
        optical_flow.cv2,
        "calcOpticalFlowFarneback",
        lambda *_args, **_kwargs: fields.pop(0),
    )

    result = optical_flow.propagate_mask(previous, current, mask)
    assert result.abstained is False
    assert result.bbox_xyxy == (8, 10, 16, 20)
    assert result.confidence == pytest.approx(1.0)
    assert result.forward_backward_error == pytest.approx(0.0)
    assert int(result.mask.sum()) >= 70


def test_optical_flow_abstains_on_forward_backward_inconsistency(monkeypatch):
    previous, current = frames()
    mask = np.zeros(previous.shape[:2], dtype=bool)
    mask[10:20, 6:14] = True
    fields = [
        flow_field(32, 40, 3.0),
        flow_field(32, 40, 0.0),
    ]
    monkeypatch.setattr(
        optical_flow.cv2,
        "calcOpticalFlowFarneback",
        lambda *_args, **_kwargs: fields.pop(0),
    )

    result = optical_flow.propagate_mask(
        previous,
        current,
        mask,
        max_fb_error=1.0,
        min_confidence=0.5,
    )
    assert result.abstained is True
    assert result.reason in ("forward_backward_inconsistent", "low_flow_confidence")
    assert result.bbox_xyxy is None
    assert not result.mask.any()


def test_optical_flow_rejects_non_adjacent_or_invalid_frames():
    previous, current = frames()
    mask = np.zeros(previous.shape[:2], dtype=bool)
    mask[10:20, 6:14] = True

    with pytest.raises(ValueError, match="identical dimensions"):
        optical_flow.propagate_mask(previous, current[:20], mask)
    with pytest.raises(ValueError, match="match the source frame"):
        optical_flow.propagate_mask(previous, current, np.ones((2, 2), dtype=bool))
