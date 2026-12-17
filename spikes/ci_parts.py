"""Train and verify on a new synthetic reference task on an ephemeral CI runner."""

import os
import json
from pathlib import Path
import secrets

from cvat_sdk import make_client, models
from PIL import Image

from eval.parts import read, score
from gateway.train_parts import train
from harness.cvat_read import Target
from harness.geometry import encode
from harness.sample import LABELS, scene
from spikes.learned_sample import HOST, infer
from spikes.review_parts import exercise
from spikes.restore_parts import check


def main():
    if os.environ.get("GITHUB_ACTIONS") != "true":
        raise ValueError("reserved for disposable CI stacks")
    root = Path("runs/learned-ci")
    root.mkdir(parents=True, exist_ok=False)
    fit = train(root / "weights")
    with make_client(
        HOST,
        credentials=(os.environ["CVAT_TEST_USER"], os.environ["CVAT_TEST_PASSWORD"]),
    ) as client:
        if str(client.get_server_version()) != "2.42.0":
            raise ValueError("unexpected server")
        project = client.projects.create(
            spec=dict(
                name="ci-parts-" + secrets.token_hex(6),
                labels=[dict(name=n) for n in LABELS],
            )
        )
        ids = {x.name: x.id for x in project.get_labels()}
        files = []
        shapes = []
        for i in range(300):
            rgb, truth = scene(i)
            path = root / f"{i:06d}.png"
            Image.fromarray(rgb).save(path)
            files.append(str(path))
            for label, mask in truth.items():
                if mask.any():
                    shapes.append(
                        models.LabeledShapeRequest(
                            frame=i,
                            label_id=ids[label],
                            type="mask",
                            points=encode(mask),
                            source="auto",
                        )
                    )
        task = client.tasks.create_from_data(
            spec=models.TaskWriteRequest(
                name="Synthetic reference", project_id=project.id
            ),
            resources=files,
            data_params=dict(image_quality=100, sorting_method="lexicographical"),
            status_check_period=1,
        )
        if task.project_id != project.id or task.size != 300:
            raise ValueError("wrong reference scope")
        task.api.partial_update_annotations(
            action="create",
            id=task.id,
            patched_labeled_data_request=models.PatchedLabeledDataRequest(
                shapes=shapes
            ),
        )
        target = Target(project_id=project.id, task_id=task.id)
        # This checkpoint belongs to this test invocation and is never promoted.
        infer(
            client,
            target,
            root / "result",
            root / "weights/parts.safetensors",
            fit["sha256"],
        )
        metrics = score(*read(root / "result"))
        print(json.dumps(metrics), flush=True)
        if (
            metrics["reference_masks"] != 565
            or metrics["boxes"]["0.75"]["tp"] < 560
            or metrics["mean_mask_iou"] < 0.995
            or metrics["proxy_idf1"] != 1
        ):
            raise ValueError("CI model regression")
        exercise(client, root / "result", root / "verification")
        check(client, root / "result", root / "verification")


if __name__ == "__main__":
    main()
