"""Non-destructive perception adapters.

The RAW frame is authoritative for geometry and CVAT commits. This module
only ever produces an enhanced COPY for inference, plus metadata describing
what was done, so the transform is auditable and invertible in review.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

import cv2
import numpy as np


@dataclass(frozen=True)
class PreprocessMeta:
    detected_scenario: str
    preprocess_used: str
    orig_hw: tuple[int, int]
    is_monochrome_or_ir: bool
    contrast_score: float
    glare_fraction: float
    blur_laplacian: float

    def as_dict(self) -> dict:
        return asdict(self)


def _to_uint8_thermal(frame: np.ndarray, low_pct: float = 1.0, high_pct: float = 99.0) -> np.ndarray:
    """Robust 16-bit/float normalization that avoids hot-pixel blowout."""
    arr = frame.astype(np.float32)
    lo, hi = np.percentile(arr, [low_pct, high_pct])
    if hi - lo < 1e-5:
        return np.zeros(arr.shape, dtype=np.uint8)
    return (np.clip((arr - lo) / (hi - lo), 0.0, 1.0) * 255.0).astype(np.uint8)


def _dark_channel_haze_score(bgr: np.ndarray, patch: int = 15) -> float:
    dark = np.min(bgr, axis=2)
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (patch, patch))
    eroded = cv2.erode(dark, kernel)
    return float(np.mean(eroded) / 255.0)


def route_and_preprocess(raw: np.ndarray, forced_scenario: str | None = None) -> tuple[np.ndarray, PreprocessMeta]:
    """Classify modality and return (enhanced BGR uint8 copy, metadata).

    ``raw`` is never modified. Callers keep it as the coordinate authority.
    """
    raw = np.asarray(raw)
    if raw.ndim not in (2, 3):
        raise ValueError("frame must be 2D grayscale or 3D BGR")
    h, w = raw.shape[:2]

    if raw.ndim == 2 or raw.dtype == np.uint16:
        gray_u8 = raw.copy() if raw.dtype == np.uint8 else _to_uint8_thermal(raw)
        if gray_u8.ndim == 3:
            gray_u8 = cv2.cvtColor(gray_u8, cv2.COLOR_BGR2GRAY)
        bgr = cv2.cvtColor(gray_u8, cv2.COLOR_GRAY2BGR)
        is_ir = True
    else:
        bgr = raw.copy()
        diff_rg = float(np.mean(np.abs(bgr[:, :, 2].astype(np.int16) - bgr[:, :, 1].astype(np.int16))))
        diff_rb = float(np.mean(np.abs(bgr[:, :, 2].astype(np.int16) - bgr[:, :, 0].astype(np.int16))))
        is_ir = diff_rg < 2.0 and diff_rb < 2.0

    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    contrast = float(np.std(gray) / 128.0)
    blur_var = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    glare_frac = float(np.mean((hsv[:, :, 2] > 235) & (hsv[:, :, 1] < 35)))
    haze = _dark_channel_haze_score(bgr)

    if forced_scenario:
        scenario = forced_scenario
    elif is_ir:
        scenario = "infrared_thermal"
    elif haze > 0.42 or contrast < 0.28:
        scenario = "foggy_degraded"
    elif glare_frac > 0.18:
        scenario = "seasonal_shift"
    else:
        scenario = "clear_eo"

    if scenario == "infrared_thermal":
        stretched = _to_uint8_thermal(gray, 1.0, 99.2)
        clahe = cv2.createCLAHE(clipLimit=2.2, tileGridSize=(8, 8))
        out = cv2.cvtColor(clahe.apply(stretched), cv2.COLOR_GRAY2BGR)
        used = "thermal_percentile_stretch"
    elif scenario == "foggy_degraded":
        lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB)
        l_ch, a_ch, b_ch = cv2.split(lab)
        clahe = cv2.createCLAHE(clipLimit=3.0, tileGridSize=(8, 8))
        l_enh = clahe.apply(l_ch)
        out = cv2.cvtColor(cv2.merge((l_enh, a_ch, b_ch)), cv2.COLOR_LAB2BGR)
        blur = cv2.GaussianBlur(out, (0, 0), 1.2)
        out = cv2.addWeighted(out, 1.25, blur, -0.25, 0)
        used = "clahe_dehaze"
    elif scenario == "seasonal_shift":
        lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB)
        l_ch, a_ch, b_ch = cv2.split(lab)
        l_gamma = np.clip(((l_ch.astype(np.float32) / 255.0) ** 1.15) * 255.0, 0, 255).astype(np.uint8)
        clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
        out = cv2.cvtColor(cv2.merge((clahe.apply(l_gamma), a_ch, b_ch)), cv2.COLOR_LAB2BGR)
        used = "adaptive_glare_clahe"
    else:
        out = bgr
        used = "identity"

    return out, PreprocessMeta(
        detected_scenario=scenario,
        preprocess_used=used,
        orig_hw=(h, w),
        is_monochrome_or_ir=is_ir,
        contrast_score=round(contrast, 4),
        glare_fraction=round(glare_frac, 4),
        blur_laplacian=round(blur_var, 2),
    )