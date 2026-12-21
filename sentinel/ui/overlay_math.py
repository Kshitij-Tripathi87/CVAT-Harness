"""Coordinate math for the overlay, independent of any GUI toolkit.

CVAT renders frames scaled and panned inside the browser. The overlay must
map raw-frame pixels to screen pixels with the same matrix, exactly, or the
drawn boxes lie. This module is the single source of that transform, so it
is testable without opening a window.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class CanvasTransform:
    """Frame-space (raw px) -> screen-space (device px)."""

    zoom: float
    pan_x: float
    pan_y: float
    frame_hw: tuple[int, int]

    def __post_init__(self):
        if self.zoom <= 0:
            raise ValueError("zoom must be positive")
        h, w = self.frame_hw
        if h <= 0 or w <= 0:
            raise ValueError("frame dimensions must be positive")

    def to_screen(self, x: float, y: float) -> tuple[float, float]:
        h, w = self.frame_hw
        if not (0 <= x <= w and 0 <= y <= h):
            raise ValueError(f"point ({x}, {y}) outside {w}x{h} frame")
        return x * self.zoom + self.pan_x, y * self.zoom + self.pan_y

    def box_to_screen(self, box: tuple[int, int, int, int]) -> tuple[float, float, float, float]:
        x1, y1 = self.to_screen(box[0], box[1])
        x2, y2 = self.to_screen(box[2], box[3])
        return x1, y1, x2, y2

    def invert(self, sx: float, sy: float) -> tuple[float, float]:
        return (sx - self.pan_x) / self.zoom, (sy - self.pan_y) / self.zoom


def roundtrip_error(t: CanvasTransform, points: list[tuple[int, int]]) -> float:
    """Max error after screen -> frame -> screen, in device pixels."""
    worst = 0.0
    for x, y in points:
        sx, sy = t.to_screen(x, y)
        fx, fy = t.invert(sx, sy)
        worst = max(worst, abs(fx - x) * t.zoom, abs(fy - y) * t.zoom)
    return worst