"""Reproducible naive baseline: blob detector with shape heuristics.

Stands in for sloppy automation (over/under-sized boxes, mislabels) so the
scorecard has an honest reference point. It never reads ground truth.

Usage:
    python -m sentinel.eval.baseline_naive
"""

from __future__ import annotations

import json
from pathlib import Path

import cv2
import numpy as np

from sentinel.eval.build_golden import OUT_DIR
from sentinel.synth.generator import generate_scene


def _heuristic_label(w: int, h: int) -> str:
    ratio = w / max(1, h)
    if ratio < 0.6:
        return "person"
    if ratio < 2.0:
        return "aircraft"
    if ratio < 5.0:
        return "vehicle_wheeled"
    return "vessel"


def detect(image: np.ndarray, scenario: str) -> list[dict]:
    if image.dtype == np.uint16:
        gray = cv2.convertScaleAbs(image, alpha=255.0 / max(1, int(image.max())))
        mask = (gray > 200).astype(np.uint8) * 255
    else:
        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
        mask = (gray < 60).astype(np.uint8) * 255
    kernel = np.ones((3, 3), np.uint8)
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel)
    n, _, stats, _ = cv2.connectedComponentsWithStats(mask)
    out = []
    for i in range(1, n):
        x, y, w, h, area = stats[i]
        if area < 20 or w < 4 or h < 4:
            continue
        # Sloppy baseline: pad the box generously, as native automation often does.
        pad = 3
        out.append(
            {
                "label": _heuristic_label(w, h),
                "bbox": [int(x - pad), int(y - pad), int(x + w + pad), int(y + h + pad)],
                "track_id": None,
            }
        )
    return out


def main() -> None:
    gt = json.loads((OUT_DIR / "gt.json").read_text())
    frames = []
    for gf in gt["frames"]:
        scene = generate_scene(gf["scenario"], gf["seed"], length=gf["frame_idx"] + 1)[gf["frame_idx"]]
        frames.append({"frame_id": gf["frame_id"], "scenario": gf["scenario"], "objects": detect(scene.image, gf["scenario"])})
    pred = {"schema_version": "pred.v1", "run": "baseline_naive", "runtime_sec_per_frame": None, "frames": frames}
    path = OUT_DIR / "baseline.json"
    path.write_text(json.dumps(pred, indent=1), encoding="utf-8")
    print(f"wrote {path} ({len(frames)} frames)")


if __name__ == "__main__":
    main()