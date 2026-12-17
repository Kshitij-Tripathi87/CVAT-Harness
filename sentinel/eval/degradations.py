"""Deterministic severity 1-4 degradation ladder for resilience curves."""

from __future__ import annotations

import cv2
import numpy as np

SEVERITY = {1: 0.25, 2: 0.5, 3: 0.75, 4: 1.0}


def fog(img: np.ndarray, severity: int) -> np.ndarray:
    k = SEVERITY[severity]
    return cv2.addWeighted(img, 1 - 0.6 * k, np.full_like(img, 220), 0.6 * k, 0)


def motion_blur(img: np.ndarray, severity: int) -> np.ndarray:
    size = 3 + 2 * severity
    kernel = np.zeros((size, size), np.float32)
    kernel[size // 2, :] = 1.0 / size
    return cv2.filter2D(img, -1, kernel)


def sensor_noise(img: np.ndarray, severity: int, seed: int = 0) -> np.ndarray:
    rng = np.random.default_rng(seed + severity)
    noise = rng.normal(0, 6 * severity, img.shape)
    return np.clip(img.astype(np.float32) + noise, 0, 255).astype(np.uint8)


def jpeg(img: np.ndarray, severity: int) -> np.ndarray:
    quality = max(10, 90 - 20 * severity)
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, quality])
    return cv2.imdecode(buf, cv2.IMREAD_COLOR) if ok else img


def contrast_collapse(img: np.ndarray, severity: int) -> np.ndarray:
    k = SEVERITY[severity]
    return np.clip((img.astype(np.float32) - 128) * (1 - 0.7 * k) + 128, 0, 255).astype(np.uint8)


LADDER = (fog, motion_blur, sensor_noise, jpeg, contrast_collapse)


def apply_ladder(img: np.ndarray, severity: int) -> np.ndarray:
    out = img
    for fn in LADDER:
        out = fn(out, severity)
    return out