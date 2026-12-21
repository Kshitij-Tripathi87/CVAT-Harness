"""Opt-in loopback integration. Never accepts a pre-existing target ID."""

import argparse
import json
import os
import secrets
import time
from pathlib import Path

import numpy as np

from gateway.stages import ChromaSegmenter
from harness.cvat_read import ImageTask, Target
from harness.geometry import encode
from harness.sample import LABELS, run, scene
from spikes.roundtrip import roundtrip


def exercise(client, directory, count, *, dual_review=False, desktop=False):
    from cvat_sdk import models

    if str(client.get_server_version()) != "2.42.0":
        raise ValueError("unexpected server")
    started = time.monotonic()
    sample = run(directory, count)
    marker = "harness-synthetic-" + secrets.token_hex(8)
    project = client.projects.create(
        spec={"name": marker, "labels": [{"name": n} for n in LABELS]}
    )
    task = client.tasks.create_from_data(
        spec=models.TaskWriteRequest(name=marker, project_id=project.id),
        resources=[str(directory / "images" / f"{i:06d}.png") for i in range(count)],
        data_params={"image_quality": 100, "sorting_method": "lexicographical"},
    )
    target = Target(project_id=project.id, task_id=task.id)
    print(f"New synthetic project {project.id}, task {task.id}", flush=True)
    reader = ImageTask(client, target)
    mapping = {name: key for key, name in reader.labels.items()}
    if sorted(mapping) != sorted(LABELS) or len(reader.frames) != count:
        raise ValueError("unexpected sandbox project")
    uploaded = time.monotonic()
    candidates = []
    provider = ChromaSegmenter()
    for i in range(count):
        image, _ = reader.frame(i)
        rgb = np.asarray(image)
        original, expected = scene(i)
        if not np.array_equal(original, rgb):
            raise ValueError("server frame differs from original")
        for label, mask in provider.segment(rgb).items():
            if not np.array_equal(mask, expected[label]):
                raise ValueError("synthetic mask mismatch")
            if mask.any():
                candidates.append(
                    dict(
                        type="mask",
                        frame=i,
                        label_id=mapping[label],
                        points=encode(mask),
                        source="auto",
                        attributes=[],
                    )
                )

    frames_checked = time.monotonic()
    if not candidates or len(candidates) != sample["review"]:
        raise ValueError("candidate count differs from source")
    snapshots = []
    requests = []

    def read():
        result = reader.annotations()
        name = f"read-{len(snapshots):02d}.json"
        with (directory / name).open("x") as stream:
            json.dump(result, stream, sort_keys=True)
        snapshots.append(
            {
                "file": name,
                "shapes": len(result["shapes"]),
                "tracks": len(result["tracks"]),
                "tags": len(result["tags"]),
            }
        )
        return result

    def patch(action, shapes):
        begin = time.monotonic()
        body = models.PatchedLabeledDataRequest(
            shapes=[models.LabeledShapeRequest(**s) for s in shapes]
        )
        data, response = task.api.partial_update_annotations(
            action=action, id=task.id, patched_labeled_data_request=body
        )
        requests.append(
            {
                "action": action,
                "status": response.status,
                "count": len(shapes),
                "seconds": round(time.monotonic() - begin, 3),
            }
        )
        if action == "create":
            return data.to_dict()["shapes"]

    result = roundtrip(
        directory / "journal.sqlite3",
        target,
        candidates,
        read,
        lambda shapes: patch("create", shapes),
        lambda shapes: patch("delete", shapes),
    )

    if dual_review or desktop:
        from spikes.live_review import exercise_review
        result["dual_review"] = exercise_review(client, task, project, marker, directory, desktop=desktop)

    result.update(
        scope=target.model_dump(),
        frames_verified=count,
        server=str(client.get_server_version()),
        requests=requests,
        snapshots=snapshots,
        source_sha256=sample["source_plan"]["inputs"]["request"]["source_sha256"],
        setup_seconds=round(uploaded - started, 3),
        frame_check_seconds=round(frames_checked - uploaded, 3),
        total_seconds=round(time.monotonic() - started, 3),
    )
    with (directory / "live-receipt.json").open("x") as stream:
        json.dump(result, stream, indent=2)
    return result


if __name__ == "__main__":
    from cvat_sdk import make_client

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--new-disposable-project", action="store_true", required=True)
    parser.add_argument(
        "--frames", type=int, default=12, choices=range(1, 301), metavar="1..300"
    )
    parser.add_argument("--dual-review-ci", action="store_true", help="scripted inputs in isolated CI sandbox")
    parser.add_argument("--desktop-review", action="store_true", help="invoke the installed Windows review dialog")
    args = parser.parse_args()
    directory = Path("runs") / ("live-" + secrets.token_hex(8))
    credentials = (os.environ["CVAT_TEST_USER"], os.environ["CVAT_TEST_PASSWORD"])
    with make_client("http://127.0.0.1:8080", credentials=credentials) as client:
        print(json.dumps(exercise(client, directory, args.frames, dual_review=args.dual_review_ci, desktop=args.desktop_review)))
