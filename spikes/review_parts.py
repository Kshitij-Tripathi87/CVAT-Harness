"""Loopback-only synthetic integration. Create two fresh tasks, back up and roll back."""

import argparse
import json
import os
from hashlib import sha256
from pathlib import Path
import secrets
from zipfile import ZipFile

from cvat_sdk import make_client, models

from eval.parts import read
from harness.contracts import digest
from spikes.learned_sample import HOST
from spikes.roundtrip import require_empty

SAMPLE = "c298067b8d1c88fc55d9bbb2f19f1bb1f53ba1ccd68427fd8799f09def514f0a"


def proposals(predictions, mapping):
    masks = []
    tracks = {}
    for item in predictions:
        f = item["frame"]
        for obj in item["detections"]:
            label = mapping[obj["label"]]
            if obj["points"] is not None:
                masks.append(
                    dict(
                        frame=f,
                        source="auto",
                        label_id=label,
                        type="mask",
                        points=obj["points"],
                    )
                )
            track = tracks.setdefault(
                obj["track"], dict(frame=f, source="auto", label_id=label, shapes=[])
            )
            shapes = track["shapes"]
            if track["label_id"] != label or (shapes and shapes[-1]["frame"] >= f):
                raise ValueError("inconsistent track")
            if shapes and shapes[-1]["frame"] + 1 < f:
                shapes.append(
                    dict(shapes[-1], frame=shapes[-1]["frame"] + 1, outside=True)
                )
            shapes.append(
                dict(type="rectangle", frame=f, points=obj["xyxy"], outside=False)
            )
    for track in tracks.values():
        last = track["shapes"][-1]
        if last["frame"] + 1 < len(predictions):
            track["shapes"].append(dict(last, frame=last["frame"] + 1, outside=True))
    return {"shapes": masks, "tracks": list(tracks.values())}


def geometry(obj):
    if any(
        obj.get(k)
        for k in ("group", "rotation", "attributes", "elements", "occluded", "z_order")
    ):
        raise ValueError("unexpected annotation properties")
    if "shapes" in obj:
        return (
            obj["frame"],
            obj["label_id"],
            obj["source"],
            tuple(sorted(map(geometry, obj["shapes"]))),
        )
    return (
        obj["frame"],
        obj.get("label_id"),
        obj.get("source"),
        obj["type"],
        tuple(obj["points"]),
        obj.get("outside", False),
    )


def verify(data, kind, wanted):
    if any(data[k] for k in ("tags", "shapes", "tracks") if k != kind):
        raise ValueError("unexpected additional annotations")
    by_id = {obj["id"]: geometry(obj) for obj in data[kind]}
    if (
        len(by_id) != len(data[kind])
        or any(i <= 0 for i in by_id)
        or sorted(by_id.values()) != sorted(map(geometry, wanted))
    ):
        raise ValueError("geometry or identity mismatch")
    return by_id


def save(folder, name, obj):
    with (folder / (name + ".json")).open("x") as f:
        json.dump(obj, f, sort_keys=True)


def stage(task, kind, wanted, folder):
    folder.mkdir()
    if not wanted:
        raise ValueError("no proposals")

    def get():
        return task.get_annotations().to_dict()

    def patch(action, items):
        factory = (
            models.LabeledTrackRequest
            if kind == "tracks"
            else models.LabeledShapeRequest
        )
        body = models.PatchedLabeledDataRequest(**{kind: [factory(**o) for o in items]})
        data, response = task.api.partial_update_annotations(
            action=action, id=task.id, patched_labeled_data_request=body
        )
        save(folder, action, dict(status=response.status, data=data.to_dict()))
        return data.to_dict()

    before = get()
    require_empty(before)
    save(
        folder,
        "intent",
        dict(
            task=task.id,
            project=task.project_id,
            job=task.get_jobs()[0].id,
            before=before,
            requested=digest(wanted),
        ),
    )
    if get() != before:
        raise ValueError("preflight conflict")
    ids = verify(patch("create", wanted), kind, wanted)
    after = get()
    save(folder, "readback", after)
    if verify(after, kind, wanted) != ids:
        raise ValueError("server ID mismatch")
    backup = folder / "task-backup.zip"
    task.download_backup(backup, status_check_period=1)
    with ZipFile(backup) as z:
        if z.testzip() is not None:
            raise ValueError("invalid backup")
    save(folder, "rollback-intent", dict(ids=sorted(ids), after=digest(after)))
    if get() != after:
        raise ValueError("intervening edit, leaving task in place")
    patch("delete", after[kind])
    final = get()
    save(folder, "rollback", final)
    require_empty(final)
    receipt = dict(
        task=task.id,
        kind=kind,
        verified=len(ids),
        rollback_verified=True,
        backup_sha256=sha256(backup.read_bytes()).hexdigest(),
    )
    print(receipt, flush=True)
    return receipt


def exercise(client, directory, output):
    manifest, predictions, _ = read(directory)
    archive = directory / "images.zip"
    if (
        str(client.get_server_version()) != "2.42.0"
        or digest([f["sha256"] for f in predictions]) != SAMPLE
    ):
        raise ValueError("requires the original synthetic sample")
    output.mkdir(parents=True, exist_ok=False)
    # Rebuild the upload from checked members. Never pass arbitrary archive entries to CVAT.
    upload = output / "images.zip"
    with ZipFile(archive) as src, ZipFile(upload, "x") as dest:
        for f in predictions:
            name = f"{f['frame']:06d}.png"
            if src.getinfo(name).file_size > 100000:
                raise ValueError("unexpected size")
            raw = src.read(name)
            if sha256(raw).hexdigest() != f["sha256"]:
                raise ValueError("unexpected image")
            dest.writestr(name, raw)
    source = client.tasks.retrieve(manifest["scope"]["task_id"])

    def check_source():
        if digest(source.get_annotations().to_dict()) != manifest["annotations_sha256"]:
            raise ValueError("reference changed")

    check_source()
    project = client.projects.create(
        spec=dict(
            name="parts-shadow-" + secrets.token_hex(6),
            labels=[{"name": "washer"}, {"name": "insert"}],
        )
    )
    mapping = {label.name: label.id for label in project.get_labels()}
    receipts = []
    for kind, wanted in proposals(predictions, mapping).items():
        task = client.tasks.create_from_data(
            spec=models.TaskWriteRequest(name="Parts " + kind, project_id=project.id),
            resources=[str(upload)],
            data_params=dict(image_quality=100, sorting_method="lexicographical"),
            status_check_period=1,
        )
        if task.project_id != project.id or task.id == source.id or task.size != 300:
            raise ValueError("unexpected disposable task")
        print(kind, project.id, task.id, flush=True)
        receipts.append(stage(task, kind, wanted, output / kind))
    check_source()
    save(
        output,
        "summary",
        dict(
            project=project.id,
            source_unchanged=True,
            receipts=receipts,
            predictions_sha256=manifest["predictions_sha256"],
        ),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--new-disposable-project", action="store_true", required=True)
    args = parser.parse_args()
    with make_client(
        HOST, credentials=(os.environ["CVAT_USER"], os.environ["CVAT_PASSWORD"])
    ) as client:
        exercise(client, args.directory, args.output)
