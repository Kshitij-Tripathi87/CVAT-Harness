"""Verify synthetic model backups on two new, standalone CVAT tasks."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path

from cvat_sdk import make_client

from eval.parts import read
from harness.contracts import digest
from spikes.review_parts import HOST, SAMPLE, proposals, save, verify


def check(client, directory, output):
    manifest, frames, _ = read(directory)
    summary = json.loads((output / "summary.json").read_text())
    if (
        str(client.get_server_version()) != "2.42.0"
        or digest([f["sha256"] for f in frames]) != SAMPLE
        or summary["predictions_sha256"] != manifest["predictions_sha256"]
    ):
        raise ValueError("unexpected input")
    for receipt in summary["receipts"]:
        kind = receipt["kind"]
        if kind not in ("shapes", "tracks"):
            raise ValueError("unknown result type")
        folder = output / kind
        backup = folder / "task-backup.zip"
        if sha256(backup.read_bytes()).hexdigest() != receipt["backup_sha256"]:
            raise ValueError("backup changed")
        if (folder / "restoring.json").exists():
            raise ValueError("restore already attempted")
        save(folder, "restoring", receipt)
        task = client.tasks.create_from_backup(backup, status_check_period=1)
        print(kind, task.id, task.get_jobs()[0].id, flush=True)
        if task.id == receipt["task"] or task.size != len(frames):
            raise ValueError("unexpected restored task")
        mapping = {label.name: label.id for label in task.get_labels()}
        wanted = proposals(frames, mapping)[kind]
        actual = task.get_annotations().to_dict()
        save(folder, "restored-readback", actual)
        ids = verify(actual, kind, wanted)
        for row in frames:
            with task.get_frame(row["frame"], quality="original") as f:
                if sha256(f.read()).hexdigest() != row["sha256"]:
                    raise ValueError("frame changed")
        result = dict(
            task=task.id,
            job=task.get_jobs()[0].id,
            geometry_matches=len(ids),
            identical_frames=len(frames),
            kind=kind,
        )
        save(folder, "restored", result)
        print(result, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--restore-new-tasks", action="store_true", required=True)
    args = parser.parse_args()
    with make_client(
        HOST, credentials=(os.environ["CVAT_USER"], os.environ["CVAT_PASSWORD"])
    ) as client:
        check(client, args.directory, args.output)
