"""Run the Phase 1 pipeline over the golden set and emit a prediction file.

Usage:
    python -m sentinel.eval.run_phase1 [--scenario clear_eo]

Frames are regenerated from the golden manifest (seed + frame_idx), so the
runner needs no stored images. Ground truth is used ONLY to pick the frame,
never to shape predictions.
"""

from __future__ import annotations

import argparse
import json
import time

from sentinel.core.schemas import CvatTarget, TaskSpec
from sentinel.eval.build_golden import OUT_DIR
from sentinel.synth.generator import generate_scene
from sentinel.vision.pipeline import run_frames


def spec_for(scenario: str) -> TaskSpec:
    return TaskSpec(
        cvat=CvatTarget(edition="community", server_url="http://127.0.0.1:8080", project_id=1, task_id=1),
        scenario=scenario,
        mode="SUPERVISED",
        target_labels=["person", "vehicle_wheeled", "aircraft", "vessel"],
    )


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--scenario", default=None)
    ap.add_argument("--out", default=str(OUT_DIR / "phase1.json"))
    args = ap.parse_args()

    gt = json.loads((OUT_DIR / "gt.json").read_text())
    by_video: dict[str, list[dict]] = {}
    for gf in gt["frames"]:
        if args.scenario and gf["scenario"] != args.scenario:
            continue
        by_video.setdefault(gf["video_id"], []).append(gf)

    out_frames = []
    timings = []
    for video_id, gfs in by_video.items():
        gfs.sort(key=lambda g: g["frame_idx"])
        scenario = gfs[0]["scenario"]
        seed = gfs[0]["seed"]
        last = gfs[-1]["frame_idx"]
        images = [f.image for f in generate_scene(scenario, seed, length=last + 1)]
        frames = [images[g["frame_idx"]] for g in gfs]
        t0 = time.perf_counter()
        proposals, _ = run_frames(frames, spec_for(scenario))
        timings.append((time.perf_counter() - t0) / max(1, len(frames)))
        by_frame: dict[int, list] = {}
        for p in proposals:
            by_frame.setdefault(p.frame_idx, []).append(p)
        for local, g in enumerate(gfs):
            out_frames.append(
                {
                    "frame_id": g["frame_id"],
                    "scenario": scenario,
                    "objects": [
                        {"label": p.label, "bbox": list(p.bbox_xyxy), "track_id": p.track_id}
                        for p in by_frame.get(local, [])
                    ],
                }
            )

    pred = {
        "schema_version": "pred.v1",
        "run": "phase1",
        "runtime_sec_per_frame": round(sum(timings) / max(1, len(timings)), 4),
        "frames": out_frames,
    }
    with open(args.out, "w", encoding="utf-8") as handle:
        json.dump(pred, handle, indent=1)
    print(f"wrote {args.out} ({len(out_frames)} frames, {pred['runtime_sec_per_frame']} s/frame)")


if __name__ == "__main__":
    main()