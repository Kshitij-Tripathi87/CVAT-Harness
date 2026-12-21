"""One-command self check: probe hardware, run the pipeline, report honestly.

Usage:
    python -m sentinel [--frames N]
"""

from __future__ import annotations

import argparse
import time

from sentinel.core.device import probe_device
from sentinel.core.schemas import CvatTarget, TaskSpec
from sentinel.synth.generator import SCENARIO_IDS, generate_scene
from sentinel.vision.pipeline import run_frames


def main() -> None:
    ap = argparse.ArgumentParser(prog="sentinel")
    ap.add_argument("--frames", type=int, default=10, help="frames per scenario")
    args = ap.parse_args()

    device = probe_device()
    print(f"device: tier {device.tier} | {device.cpu_count} CPUs | {device.ram_gb} GB RAM | "
          f"CUDA={device.cuda} VRAM={device.vram_gb} GB | VLM runtime={device.vlm_runtime}")
    print(f"VLM recommended on this device: {device.vlm_recommended}")

    target = CvatTarget(edition="community", server_url="http://127.0.0.1:8080", project_id=1, task_id=1)
    for scenario in SCENARIO_IDS:
        frames = [f.image for f in generate_scene(scenario, 0, length=args.frames)]
        spec = TaskSpec(cvat=target, scenario=scenario, mode="SUPERVISED",
                        target_labels=["person", "vehicle_wheeled", "aircraft", "vessel"])
        start = time.perf_counter()
        proposals, _ = run_frames(frames, spec)
        elapsed = time.perf_counter() - start
        bands: dict[str, int] = {}
        for p in proposals:
            bands[p.route] = bands.get(p.route, 0) + 1
        print(f"{scenario:18s} {len(frames)} frames  {elapsed / len(frames) * 1000:7.1f} ms/frame  "
              f"{len(proposals):3d} proposals (staged for review, nothing written)  {bands}")
    print("nothing was written to CVAT: every proposal requires explicit commit approval")


if __name__ == "__main__":
    main()