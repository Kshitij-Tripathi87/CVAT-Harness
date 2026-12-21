"""CPU dense optical-flow mask propagation between adjacent frames.

This is a short-range pixel tracker. It does not assign durable object identity:
the Harness track ledger does that after matching the propagated mask to fresh
detections/SAM outputs. Low forward/backward consistency produces an abstention.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Literal

import cv2
import numpy as np


Visibility = Literal["unreviewed", "visible", "partially_occluded", "fully_occluded", "outside", "uncertain"]


def visibility_hold(previous: Visibility, current: Visibility) -> str:
    """A recorded visibility break suppresses pixel propagation, including re-entry."""
    valid = ("unreviewed", "visible", "partially_occluded", "fully_occluded", "outside", "uncertain")
    if previous not in valid or current not in valid:
        raise ValueError("invalid frame visibility")
    if current in ("fully_occluded", "outside", "uncertain"):
        return current
    if previous in ("fully_occluded", "outside", "uncertain"):
        return "fresh_seed_required"
    return ""


@dataclass(frozen=True)
class FlowMaskResult:
    mask: np.ndarray
    bbox_xyxy: tuple[int, int, int, int] | None
    confidence: float
    forward_backward_error: float
    abstained: bool
    reason: str


def _gray(rgb: np.ndarray) -> np.ndarray:
    if (
        not isinstance(rgb, np.ndarray)
        or rgb.dtype != np.uint8
        or rgb.ndim != 3
        or rgb.shape[2] != 3
    ):
        raise ValueError("optical flow frames must be H x W x 3 RGB uint8")
    return cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)


def _bbox(mask: np.ndarray) -> tuple[int, int, int, int] | None:
    ys, xs = np.where(mask)
    if not len(xs):
        return None
    return int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1


def propagate_mask(
    previous_rgb: np.ndarray,
    current_rgb: np.ndarray,
    previous_mask: np.ndarray,
    *,
    min_confidence: float = 0.55,
    max_fb_error: float = 2.5,
    min_pixels: int = 8,
) -> FlowMaskResult:
    if not 0.0 <= min_confidence <= 1.0 or max_fb_error <= 0 or min_pixels < 1:
        raise ValueError("invalid optical-flow acceptance thresholds")
    prev = _gray(previous_rgb)
    curr = _gray(current_rgb)
    if prev.shape != curr.shape:
        raise ValueError("optical flow frames must have identical dimensions")
    if prev.shape[0] * prev.shape[1] > 40_000_000:
        raise ValueError("optical flow frame exceeds the 40 MP CPU pixel budget")
    mask = np.asarray(previous_mask, dtype=bool)
    if mask.shape != prev.shape or not mask.any():
        raise ValueError("previous mask must be non-empty and match the source frame")

    params = dict(
        pyr_scale=0.5,
        levels=3,
        winsize=21,
        iterations=3,
        poly_n=5,
        poly_sigma=1.2,
        flags=0,
    )
    forward = cv2.calcOpticalFlowFarneback(prev, curr, None, **params)
    backward = cv2.calcOpticalFlowFarneback(curr, prev, None, **params)
    h, w = prev.shape
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    target_x = xx + forward[..., 0]
    target_y = yy + forward[..., 1]
    sampled_backward_x = cv2.remap(
        backward[..., 0], target_x, target_y, cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_CONSTANT, borderValue=0,
    )
    sampled_backward_y = cv2.remap(
        backward[..., 1], target_x, target_y, cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_CONSTANT, borderValue=0,
    )
    consistency = np.sqrt(
        (forward[..., 0] + sampled_backward_x) ** 2
        + (forward[..., 1] + sampled_backward_y) ** 2
    )
    source_errors = consistency[mask]
    fb_error = float(np.median(source_errors)) if source_errors.size else math.inf
    confidence = float(math.exp(-fb_error / max_fb_error)) if math.isfinite(fb_error) else 0.0

    # Remap the previous mask onto current-frame coordinates using the
    # backward field (current -> previous), which is the inverse sampling map.
    current_to_previous_x = xx + backward[..., 0]
    current_to_previous_y = yy + backward[..., 1]
    warped = cv2.remap(
        mask.astype(np.uint8),
        current_to_previous_x,
        current_to_previous_y,
        interpolation=cv2.INTER_NEAREST,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=0,
    ) > 0
    warped = cv2.morphologyEx(
        warped.astype(np.uint8),
        cv2.MORPH_CLOSE,
        np.ones((3, 3), dtype=np.uint8),
    ) > 0
    pixels = int(warped.sum())

    reason = ""
    abstained = False
    if pixels < min_pixels:
        abstained, reason = True, "propagated_mask_too_small"
    elif fb_error > max_fb_error:
        abstained, reason = True, "forward_backward_inconsistent"
    elif confidence < min_confidence:
        abstained, reason = True, "low_flow_confidence"

    if abstained:
        return FlowMaskResult(
            mask=np.zeros_like(mask),
            bbox_xyxy=None,
            confidence=confidence,
            forward_backward_error=fb_error,
            abstained=True,
            reason=reason,
        )
    return FlowMaskResult(
        mask=warped,
        bbox_xyxy=_bbox(warped),
        confidence=confidence,
        forward_backward_error=fb_error,
        abstained=False,
        reason="",
    )
