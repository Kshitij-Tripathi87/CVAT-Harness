"""Phase 1 deterministic pipeline: raw frame -> validated proposals.

Contract: the raw frame is read once and is the only coordinate authority.
Enhancement happens on a copy. Every proposal carries the raw frame digest,
the model digests and a review band. Nothing here writes to CVAT.
"""

from __future__ import annotations

from hashlib import sha256

import cv2
import numpy as np

from sentinel.configs import load
from sentinel.core.schemas import Proposal, TaskSpec
from sentinel.core.triage import score_and_route, should_trip_delta_breaker
from sentinel.vision.geometry import (
    mask_checks,
    mask_to_polygon,
    mask_to_tight_bbox,
    validate_box,
)
from sentinel.vision.preprocess import route_and_preprocess
from sentinel.vision.segmenters import VirtualSam
from sentinel.vision.tracker import Tracker


class BlobDetector:
    """Deterministic baseline detector over the enhanced copy.

    A real YOLO/RT-DETR provider implements the same ``detect`` contract.
    """

    def __init__(self, min_area: int = 24, max_area: int = 1100, color_distance: float = 25.0):
        self.min_area = min_area
        self.max_area = max_area
        self.color_distance = color_distance
        self.digest = sha256(b"blob-detector-v1").hexdigest()

    def detect(self, enhanced: np.ndarray, labels: list[str]) -> list[dict]:
        mask = foreground_mask(enhanced, self.color_distance)
        kernel = np.ones((3, 3), np.uint8)
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel)
        n, _, stats, _ = cv2.connectedComponentsWithStats(mask)
        out = []
        for i in range(1, n):
            x, y, w, h, area = stats[i]
            if area < self.min_area or area > self.max_area or w < 4 or h < 4:
                continue
            out.append({"label": _classify_placeholder(w, h, labels),
                        "xyxy": (int(x), int(y), int(x + w), int(y + h)),
                        "score": min(1.0, area / 500.0), "component": i})
        return out


def _classify_placeholder(w: int, h: int, labels: list[str]) -> str:
    """Aspect-ratio label guess matched to the class size profiles.

    Uncalibrated stand-in for a learned classifier; thresholds live here
    until a calibrated classifier replaces it on the cal split.
    """
    if len(labels) == 1:
        return labels[0]
    ratio = w / max(1, h)
    guess = (
        "person" if ratio < 0.8
        else "vehicle_wheeled" if ratio < 2.4
        else "aircraft" if ratio < 4.2
        else "vessel"
    )
    return guess if guess in labels else labels[0]


def foreground_mask(frame: np.ndarray, color_distance: float = 25.0) -> np.ndarray:
    """Polarity-free foreground: distance from the per-channel background median.

    Robust to a bright snow field, a dark vehicle or a hot thermal target:
    anything that differs from the dominant background is a candidate.
    """
    arr = frame.astype(np.float32)
    if arr.ndim == 2:
        arr = arr[:, :, None]
    flat = arr.reshape(-1, arr.shape[2])
    bg = np.median(flat, axis=0)  # per-channel median, insensitive to object area
    dist = np.linalg.norm(arr - bg, axis=2)
    return ((dist > color_distance) * 255).astype(np.uint8)


def run_frames(frames: list[np.ndarray], spec: TaskSpec) -> tuple[list[Proposal], list[str]]:
    """Process an ordered frame list. Returns (proposals, event log)."""
    scenarios = load("scenarios")
    cfg = scenarios["scenarios"][spec.scenario]
    defaults = scenarios["defaults"]
    tracker = Tracker(max_gap=min(2, cfg["max_occlusion_hold_frames"]))
    detector = BlobDetector(
        min_area=defaults["min_object_area"],
        max_area=defaults["max_object_area"],
        color_distance=defaults["blob_color_distance"],
    )
    events: list[str] = []
    proposals: list[Proposal] = []
    prev_count = 0

    for idx, raw in enumerate(frames):
        raw_digest = sha256(np.ascontiguousarray(raw).tobytes()).hexdigest()
        enhanced, meta = route_and_preprocess(raw, forced_scenario=spec.scenario)
        events.append(f"frame {idx}: {meta.detected_scenario}/{meta.preprocess_used}")
        h, w = raw.shape[:2]
        fg = foreground_mask(raw, defaults["blob_color_distance"])
        sam = VirtualSam(fg)
        detections = detector.detect(enhanced, spec.target_labels)
        tracked = tracker.step(idx, detections)
        tripped, why = should_trip_delta_breaker(prev_count, len(tracked), False, defaults["delta_breaker_pct"])
        if tripped:
            events.append(f"frame {idx}: delta breaker tripped ({why})")
        prev_count = len(tracked)

        for det in tracked:
            box = det["xyxy"]
            validate_box(box, w, h)
            neg = sam.neighbor_negatives(box, (h, w))
            mask = sam.predict(box, negative_points=neg)
            reasons = mask_checks(mask, (h, w))
            if reasons:
                events.append(f"frame {idx}: object {det['track_id']} dropped {reasons}")
                continue
            tight = mask_to_tight_bbox(mask)
            validate_box(tight, w, h)
            try:
                polygon = mask_to_polygon(mask)
            except ValueError:
                polygon = None
            sam_iou = VirtualSam.iou(mask, fg)
            p = Proposal(
                object_id=f"f{idx}-{det['track_id']}",
                frame_idx=idx,
                label=det["label"],
                bbox_xyxy=tight,
                polygon=polygon,
                det_conf=round(float(det["score"]), 4),
                sam_iou=round(sam_iou, 4),
                temporal_iou=1.0,
                geom_score=1.0 if polygon else 0.6,
                occlusion_prob=0.0,
                track_id=det["track_id"],
                frame_digest=raw_digest,
                model_digests={"detector": detector.digest},
            )
            proposals.append(score_and_route(p, cfg, defaults))
    return proposals, events