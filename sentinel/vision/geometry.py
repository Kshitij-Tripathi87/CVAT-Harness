"""Geometry validation and mask -> shape conversion.

All coordinates are integer pixels on the RAW frame, half-open boxes.
Every model output must pass through here before it can reach the ledger.
"""

from __future__ import annotations

import cv2
import numpy as np


def validate_box(box: tuple[int, int, int, int], width: int, height: int) -> None:
    if len(box) != 4 or any(type(v) is not int for v in box):
        raise ValueError("box must be four integers")
    x1, y1, x2, y2 = box
    if not (0 <= x1 < x2 <= width and 0 <= y1 < y2 <= height):
        raise ValueError(f"box {box} outside {width}x{height} or empty")


def validate_shape(shape_type: str, points, width: int, height: int) -> None:
    """Validate CVAT-style shapes before they are ever staged."""
    if shape_type == "rectangle":
        if len(points) != 4:
            raise ValueError("rectangle needs 4 numbers")
        validate_box(tuple(int(v) for v in points), width, height)
    elif shape_type == "polygon":
        if len(points) < 6 or len(points) % 2:
            raise ValueError("polygon needs >= 3 x/y pairs")
        xs, ys = points[0::2], points[1::2]
        if not all(0 <= x <= width for x in xs) or not all(0 <= y <= height for y in ys):
            raise ValueError("polygon outside frame")
        if len({(int(x), int(y)) for x, y in zip(xs, ys)}) < 3:
            raise ValueError("degenerate polygon")
    else:
        raise ValueError(f"unsupported shape type {shape_type!r}")


def mask_to_tight_bbox(mask: np.ndarray) -> tuple[int, int, int, int]:
    ys, xs = np.where(mask > 0)
    if xs.size == 0:
        raise ValueError("empty mask")
    return int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1


def mask_to_polygon(mask: np.ndarray, epsilon_ratio: float = 0.01) -> list[tuple[int, int]]:
    contours, _ = cv2.findContours((mask > 0).astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    if not contours:
        raise ValueError("empty mask")
    contour = max(contours, key=cv2.contourArea)
    eps = max(epsilon_ratio * cv2.arcLength(contour, True), 1.0)
    approx = cv2.approxPolyDP(contour, eps, True)
    if len(approx) < 3:
        raise ValueError("degenerate polygon")
    return [(int(p[0][0]), int(p[0][1])) for p in approx]


def solidity(mask: np.ndarray) -> float:
    contours, _ = cv2.findContours((mask > 0).astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    if not contours:
        return 0.0
    contour = max(contours, key=cv2.contourArea)
    area = float(cv2.contourArea(contour))
    hull = float(cv2.contourArea(cv2.convexHull(contour)))
    return area / hull if hull > 0 else 0.0


def mask_checks(
    mask: np.ndarray,
    frame_hw: tuple[int, int],
    min_area: int = 16,
    max_area_frac: float = 0.90,
    min_solidity: float = 0.5,
) -> list[str]:
    """Return human-readable reasons the mask is unacceptable (empty = ok)."""
    h, w = frame_hw
    reasons: list[str] = []
    if mask.shape != (h, w):
        return ["mask_shape_mismatch"]
    area = int(np.count_nonzero(mask))
    if area < min_area:
        reasons.append("mask_too_small")
    if area > max_area_frac * h * w:
        reasons.append("mask_too_large")
    if area and solidity(mask) < min_solidity:
        reasons.append("mask_implausibly_concave")
    return reasons