"""Exercise local queues and scoped outputs on the same host without external services."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict

import numpy as np
from PIL import Image
from io import BytesIO

from sentinel.runtime.contracts import ArtifactRef, StageJobRequest
from sentinel.runtime.local.worker_entrypoint import LocalWorkerSettings, build_local_worker


def test_four_local_workers_process_forty_scoped_review_jobs(tmp_path):
    workers = [build_local_worker(LocalWorkerSettings.from_env({
        "PVH_WORKER_ID": f"worker-{i}", "PVH_LOCAL_STATE_DIR": str(tmp_path),
    }))[0] for i in range(4)]
    db = workers[0].store
    store = workers[0].artifacts
    pixels = np.zeros((48, 64, 3), dtype=np.uint8)
    pixels[12:28, 20:36] = (180, 80, 20)
    png = BytesIO()
    Image.fromarray(pixels).save(png, "PNG")
    mask = (pixels[:, :, 0] > 0).astype("uint8").tobytes()
    jobs = []
    states = [("visible", "visible", ""), ("visible", "fully_occluded", "fully_occluded"),
              ("fully_occluded", "visible", "fresh_seed_required"), ("visible", "outside", "outside")]
    for i in range(40):
        scope = {"organization_id": "local", "project_id": "review", "run_id": f"session-{i}"}
        previous, current, reason = states[i % len(states)]
        payload = dict(previous_frame_idx=0, current_frame_idx=1,
                       previous_visibility=previous, current_visibility=current)
        if not reason:
            image = asdict(store.put(png.getvalue(), media_type="image/png", scope=scope))
            seed = asdict(store.put(mask, media_type="application/x-harness-mask-u8", scope=scope))
            payload.update(previous_frame_artifact=image, current_frame_artifact=image,
                           mask_artifact=seed)
        job = db.enqueue(StageJobRequest(**scope, idempotency_key=f"local-review-{i:03}",
                         stage="track.optical_flow", payload=payload,
                         required_capabilities=frozenset({"cpu", "vision.optical-flow"})))
        jobs.append((job, scope, reason))

    def drain(worker):
        while worker.run_once():
            pass

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(drain, workers))
    for job, scope, reason in jobs:
        snap = db.get(job)
        assert (snap.state, snap.attempt, snap.run_id) == ("succeeded", 1, scope["run_id"])
        result = snap.output
        assert result["review_required"] and not result["identity_verified"] and not result["exit_verified"]
        assert result["reason"] == reason and result["abstained"] == bool(reason)
        if reason:
            assert result["bbox_xyxy"] is None and result["mask_artifact"] is None
        else:
            assert result["bbox_xyxy"] == [20, 12, 36, 28]
            assert store.get(ArtifactRef(**result["mask_artifact"]), scope=scope) == mask


def test_review_overlay_rejects_geometry_during_hidden_interval():
    import pytest
    from eval.pandaset_review import render_frame

    image = np.zeros((1080, 1920, 3), dtype=np.uint8)
    row = {"frame": 8, "review_state": "Fully occluded", "visible_box_xyxy": [1, 1, 6, 6],
           "detail_crop_xyxy": [0, 0, 300, 150]}
    with pytest.raises(ValueError, match="geometry contradicts visibility"):
        render_frame(image, row)
