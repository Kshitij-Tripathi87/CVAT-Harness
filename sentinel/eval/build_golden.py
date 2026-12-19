"""Materialize the 4-scenario golden set as JSON (no images committed).

Images are regenerated deterministically from (scenario, seed, frame_idx),
so the ground truth file stays small and reproducible. Frames are grouped
into scenes and split by scene id, never by frame.

Usage:
    python -m sentinel.eval.build_golden
"""

from __future__ import annotations

import json
from pathlib import Path

from sentinel.eval.manifest import build_manifest
from sentinel.synth.generator import generate_scene

OUT_DIR = Path(__file__).resolve().parent / "golden"
SEEDS_PER_SCENARIO = 4
CLIP_LENGTH = 16


def build(scenario: str) -> list[dict]:
    frames = []
    for seed in range(SEEDS_PER_SCENARIO):
        for f in generate_scene(scenario, seed, length=CLIP_LENGTH):
            frames.append(
                {
                    "frame_id": f"{f.scene_id}-f{f.frame_idx:03d}",
                    "scenario": f.scenario,
                    "video_id": f.scene_id,
                    "frame_idx": f.frame_idx,
                    "seed": seed,
                    "objects": [
                        {"label": o.label, "bbox": list(o.bbox), "track_id": f"{f.scene_id}-o{o.label}-{i}"}
                        for i, o in enumerate(f.objects)
                    ],
                    "distractor_zones": [list(z) for z in f.distractor_zones],
                }
            )
    return frames


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    all_frames = []
    for scenario in ("clear_eo", "foggy_degraded", "infrared_thermal", "seasonal_shift"):
        all_frames.extend(build(scenario))
    scenes = sorted({f["video_id"] for f in all_frames})
    manifest = build_manifest(scenes)
    manifest.save(OUT_DIR / "split.json")
    gt = {"schema_version": "golden.v1", "split_digest": manifest.digest(), "frames": all_frames}
    (OUT_DIR / "gt.json").write_text(json.dumps(gt, indent=1), encoding="utf-8")
    counts = {}
    for f in all_frames:
        counts[f["scenario"]] = counts.get(f["scenario"], 0) + 1
    print(f"golden frames: {len(all_frames)} {counts}")
    print(f"scenes: {len(scenes)} split {manifest.splits}")
    print(f"split digest: {manifest.digest()}")


if __name__ == "__main__":
    main()