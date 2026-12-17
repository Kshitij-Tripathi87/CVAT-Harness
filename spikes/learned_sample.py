"""Read-only live inference. Fetch reference annotations only after sealing predictions."""

import argparse
import json
import os
from pathlib import Path
from time import perf_counter
from zipfile import ZipFile

import numpy as np
import torch
from cvat_sdk import make_client

from gateway.parts import LABELS, restore
from gateway.temporal import Tracker
from harness.cvat_read import ImageTask, Target
from harness.contracts import digest
from harness.planning import code_version

HOST = "http://127.0.0.1:8080"


def infer(client, target, directory, weights, expected):
    torch.set_num_threads(2)
    model = restore(weights, expected)
    tracker = Tracker(model)
    source = ImageTask(client, target)
    if (
        set(source.labels.values()) != set(LABELS)
        or source.frames != [(192, 112)] * 300
        or str(client.get_server_version()) != "2.42.0"
    ):
        raise ValueError("expected the 300-frame parts sample on local CVAT 2.42.0")
    directory.mkdir(parents=True, exist_ok=False)
    started = perf_counter()
    predictions = []
    durations = []
    with ZipFile(directory / "images.zip", "x") as archive:
        for frame in range(len(source.frames)):
            image, checksum = source.frame(frame)
            if image.mode != "RGB":
                raise ValueError("expected RGB")
            pixels = np.asarray(image)
            t = perf_counter()
            objects = tracker.step(frame, model.predict(pixels))
            durations.append(perf_counter() - t)
            predictions.append(dict(frame=frame, sha256=checksum, detections=objects))
            with archive.open(f"{frame:06d}.png", "w") as f:
                image.save(f, format="PNG")
            if (frame + 1) % 50 == 0:
                print("Predicted", frame + 1, flush=True)
    (directory / "predictions.json").write_text(json.dumps(predictions))
    elapsed = perf_counter() - started
    annotation = source.annotations()
    (directory / "reference.json").write_text(json.dumps(annotation))
    manifest = dict(
        **code_version(),
        server=str(client.get_server_version()),
        scope=target.model_dump(),
        torch=torch.__version__,
        device="cpu",
        threads=2,
        checkpoint=expected,
        seconds_inference_tracking=sum(durations),
        seconds_with_io=elapsed,
        p95_ms=float(np.percentile(durations, 95) * 1000),
        predictions_sha256=digest(predictions),
        annotations_sha256=digest(annotation),
        labels=source.labels,
        frames=len(predictions),
        auto_accepted=0,
        source_writes=0,
    )
    (directory / "manifest.json").write_text(json.dumps(manifest, indent=2))
    print(manifest)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--project", type=int, required=True)
    parser.add_argument("--task", type=int, required=True)
    parser.add_argument("--weights", type=Path, required=True)
    parser.add_argument("--pin", type=Path, default=Path("deploy/parts.sha256"))
    args = parser.parse_args()
    with make_client(
        HOST, credentials=(os.environ["CVAT_USER"], os.environ["CVAT_PASSWORD"])
    ) as client:
        infer(
            client,
            Target(project_id=args.project, task_id=args.task),
            args.directory,
            args.weights,
            args.pin.read_text().strip(),
        )
