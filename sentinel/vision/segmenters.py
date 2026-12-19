"""Prompted segmentation with neighbor-negative points.

The interface matches what a real SAM 2 checkpoint exposes later. Until
weights are installed, ``VirtualSam`` is a deterministic stand-in whose
prompting behavior (box + negatives) is what the pipeline and tests exercise.
"""

from __future__ import annotations

import numpy as np


class VirtualSam:
    """Refines a prompt box to the foreground inside it, minus negative points."""

    def __init__(self, foreground: np.ndarray):
        if foreground.ndim != 2 or foreground.dtype != np.uint8:
            raise ValueError("foreground must be 2D uint8")
        self.fg = (foreground > 0).astype(np.uint8)

    def predict(
        self,
        box: tuple[int, int, int, int],
        positive_points: list[tuple[int, int]] | None = None,
        negative_points: list[tuple[int, int]] | None = None,
    ) -> np.ndarray:
        x1, y1, x2, y2 = box
        h, w = self.fg.shape
        x1, y1, x2, y2 = max(0, x1), max(0, y1), min(w, x2), min(h, y2)
        if x2 <= x1 or y2 <= y1:
            raise ValueError("empty prompt box")
        mask = np.zeros_like(self.fg)
        mask[y1:y2, x1:x2] = self.fg[y1:y2, x1:x2]
        for x, y in positive_points or []:
            if 0 <= x < w and 0 <= y < h:
                ys, ye, xs, xe = max(0, y - 1), y + 2, max(0, x - 1), x + 2
                mask[ys:ye, xs:xe] |= self.fg[ys:ye, xs:xe]
        for x, y in negative_points or []:
            r = 2
            mask[max(0, y - r) : y + r + 1, max(0, x - r) : x + r + 1] = 0
        return mask * 255

    @staticmethod
    def neighbor_negatives(
        box: tuple[int, int, int, int], frame_hw: tuple[int, int], margin: int = 3
    ) -> list[tuple[int, int]]:
        """Points just outside each corner: they suppress adjacent objects."""
        h, w = frame_hw
        x1, y1, x2, y2 = box
        pts = [(x1 - margin, y1 - margin), (x2 + margin, y1 - margin),
               (x1 - margin, y2 + margin), (x2 + margin, y2 + margin)]
        return [(min(max(x, 0), w - 1), min(max(y, 0), h - 1)) for x, y in pts]

    @staticmethod
    def iou(pred: np.ndarray, target: np.ndarray) -> float:
        p, t = pred > 0, target > 0
        union = np.logical_or(p, t).sum()
        return float(np.logical_and(p, t).sum() / union) if union else 0.0