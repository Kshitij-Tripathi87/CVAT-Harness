"""Dual-view crop builder for VLM review of ambiguous proposals."""

from __future__ import annotations

import cv2
import numpy as np


def dual_view_crop(
    raw: np.ndarray, enhanced: np.ndarray, mask: np.ndarray, bbox: tuple[int, int, int, int], pad: int = 8
) -> np.ndarray:
    """Left pane: raw pixels. Right pane: enhanced + cyan mask contour.

    Raw stays authoritative for geometry; the enhanced pane only helps the
    model see. Both panes share the exact same crop and scale.
    """
    h, w = raw.shape[:2]
    x1, y1, x2, y2 = bbox
    x1, y1 = max(0, x1 - pad), max(0, y1 - pad)
    x2, y2 = min(w, x2 + pad), min(h, y2 + pad)
    if x2 <= x1 or y2 <= y1:
        raise ValueError("empty crop")
    raw_c = raw[y1:y2, x1:x2].copy()
    enh_c = enhanced[y1:y2, x1:x2].copy()
    mask_c = mask[y1:y2, x1:x2]
    if raw_c.dtype == np.uint16:
        raw_c = cv2.normalize(raw_c, None, 0, 255, cv2.NORM_MINMAX).astype(np.uint8)
    if raw_c.ndim == 2:
        raw_c = cv2.cvtColor(raw_c, cv2.COLOR_GRAY2BGR)
    if enh_c.ndim == 2:
        enh_c = cv2.cvtColor(enh_c, cv2.COLOR_GRAY2BGR)
    contours, _ = cv2.findContours((mask_c > 0).astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    cv2.drawContours(enh_c, contours, -1, (255, 255, 0), 1)
    separator = np.zeros((raw_c.shape[0], 3, 3), np.uint8)
    return np.hstack([raw_c, separator, enh_c])