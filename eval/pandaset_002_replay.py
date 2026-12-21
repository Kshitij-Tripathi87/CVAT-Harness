"""Replay the CPU baseline on the 80 left-camera JPEGs of licensed PandaSet 002."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

import cv2
import numpy as np

from sentinel.core.schemas import CvatTarget, TaskSpec
from sentinel.vision.pipeline import run_frames


def replay(camera: Path, output: Path, revision: str) -> None:
    frames, hashes = [], []
    for index in range(80):
        path = camera / f"{index:02d}.jpg"
        source = path.read_bytes()
        image = cv2.imdecode(np.frombuffer(source, dtype=np.uint8), cv2.IMREAD_COLOR)
        if image is None or image.shape != (1080, 1920, 3):
            raise ValueError(f"invalid camera image at frame {index}")
        frames.append(cv2.resize(image, (960, 540), interpolation=cv2.INTER_AREA))
        hashes.append(sha256(source).hexdigest())

    spec = TaskSpec(
        cvat=CvatTarget(edition="community", server_url="http://127.0.0.1:8080",
                        project_id=1, task_id=1),
        mode="SUPERVISED", scenario="clear_eo", target_labels=["car"], frame_end=80,
    )
    cv2.setNumThreads(2)
    proposals, _ = run_frames(frames, spec)
    predictions = [[] for _ in frames]
    for proposal in proposals:
        predictions[proposal.frame_idx].append({
            "id": proposal.track_id, "bbox": list(proposal.bbox_xyxy), "label": proposal.label,
        })
    payload = {
        "scene": "002", "camera": "left_camera", "commit": revision,
        "backend": "sentinel.vision.pipeline.run_frames", "input_size": [960, 540],
        "source_jpeg_sha256": hashes, "predictions": predictions,
    }
    raw = json.dumps(payload, separators=(",", ":"), allow_nan=False).encode("utf-8")
    with output.open("xb") as stream:
        stream.write(raw)
    print(sha256(raw).hexdigest(), output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("camera", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--revision", required=True, help="Git revision of the tested inference code")
    args = parser.parse_args()
    replay(args.camera, args.output, args.revision)
