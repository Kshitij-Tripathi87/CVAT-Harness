from __future__ import annotations

from io import BytesIO
from hashlib import sha256

import numpy as np
from PIL import Image

from sentinel.runtime.contracts import StageJobRequest, WorkerProfile
from sentinel.runtime.local.artifacts import LocalArtifactStore
from sentinel.runtime.local.sqlite_stage_store import SQLiteStageStore
from sentinel.runtime.worker import StageWorker
from sentinel.runtime.vision_stages import register_cpu_vision_stages
from sentinel.vision.geometry_tools import decode_mask_rle


SCOPE = {"organization_id": "org-1", "project_id": "project-1", "run_id": "run-1"}


def artifact_payload(ref):
    return {
        "uri": ref.uri,
        "sha256": ref.sha256,
        "size_bytes": ref.size_bytes,
        "media_type": ref.media_type,
    }


def encode_rgb(array):
    buffer = BytesIO()
    Image.fromarray(array, mode="RGB").save(buffer, format="PNG")
    return buffer.getvalue()


def test_local_stage_worker_executes_canonical_mask_geometry(tmp_path):
    db = SQLiteStageStore(tmp_path / "vision-stages.db")
    artifacts = LocalArtifactStore(tmp_path / "vision-artifacts", namespace="worker")
    mask = np.zeros((16, 20), dtype=np.uint8)
    mask[2:6, 2:7] = 1
    mask[9:14, 13:18] = 1
    mask_ref = artifacts.put(mask.tobytes(), media_type="application/x-harness-mask-u8", scope=SCOPE)
    job_id = db.enqueue(StageJobRequest(
        idempotency_key="mask-geometry-stage-0001",
        organization_id="org-1",
        project_id="project-1",
        run_id="run-1",
        stage="geometry.prepare_mask",
        payload={
            "mask_artifact": artifact_payload(mask_ref),
            "width": 20,
            "height": 16,
            "frame_idx": 7,
            "epsilon_ratio": 0.0,
            "minimum_polygon_iou": 0.98,
        },
        required_capabilities=frozenset({"cpu", "geometry"}),
    ))
    worker = StageWorker(
        db,
        WorkerProfile(worker_id="cpu-vision-1", capabilities=frozenset({"cpu", "geometry"})),
        artifacts=artifacts,
    )
    register_cpu_vision_stages(worker)

    assert worker.run_once()
    snapshot = db.get(job_id)
    assert snapshot.state == "succeeded"
    output = snapshot.output
    assert output["frame_idx"] == 7
    assert output["bbox_xyxy"] == [2, 2, 18, 14]
    assert output["components_count"] == 2
    assert output["polygon_export_allowed"] is True
    rle_ref = __import__("sentinel.runtime.contracts", fromlist=["ArtifactRef"]).ArtifactRef(**output["rle_artifact"])
    rle_bytes = artifacts.get(rle_ref, scope=SCOPE)
    import json
    np.testing.assert_array_equal(decode_mask_rle(json.loads(rle_bytes)), mask > 0)


def test_local_stage_worker_executes_cpu_optical_flow_and_persists_mask(tmp_path, monkeypatch):
    import sentinel.vision.optical_flow as flow

    h, w = 32, 40
    previous_rgb = np.zeros((h, w, 3), dtype=np.uint8)
    current_rgb = np.zeros_like(previous_rgb)
    previous_mask = np.zeros((h, w), dtype=np.uint8)
    previous_mask[10:20, 6:14] = 1

    def field(dx):
        result = np.zeros((h, w, 2), dtype=np.float32)
        result[..., 0] = dx
        return result

    predicted = [field(2.0), field(-2.0)]
    monkeypatch.setattr(flow.cv2, "calcOpticalFlowFarneback", lambda *_a, **_k: predicted.pop(0))

    db = SQLiteStageStore(tmp_path / "flow-stages.db")
    artifacts = LocalArtifactStore(tmp_path / "flow-artifacts", namespace="worker")
    prev_ref = artifacts.put(encode_rgb(previous_rgb), media_type="image/png", scope=SCOPE)
    curr_ref = artifacts.put(encode_rgb(current_rgb), media_type="image/png", scope=SCOPE)
    mask_ref = artifacts.put(previous_mask.tobytes(), media_type="application/x-harness-mask-u8", scope=SCOPE)
    job_id = db.enqueue(StageJobRequest(
        idempotency_key="cpu-flow-stage-0001",
        organization_id="org-1",
        project_id="project-1",
        run_id="run-1",
        stage="track.optical_flow",
        payload={
            "previous_frame_idx": 0,
            "current_frame_idx": 1,
            "previous_frame_artifact": artifact_payload(prev_ref),
            "current_frame_artifact": artifact_payload(curr_ref),
            "mask_artifact": artifact_payload(mask_ref),
        },
        required_capabilities=frozenset({"cpu", "vision.optical-flow"}),
    ))
    worker = StageWorker(
        db,
        WorkerProfile(
            worker_id="cpu-flow-1",
            capabilities=frozenset({"cpu", "vision.optical-flow"}),
        ),
        artifacts=artifacts,
    )
    register_cpu_vision_stages(worker)

    assert worker.run_once()
    snapshot = db.get(job_id)
    assert snapshot.state == "succeeded"
    output = snapshot.output
    assert output["abstained"] is False
    assert output["bbox_xyxy"] == [8, 10, 16, 20]
    persisted = __import__("sentinel.runtime.contracts", fromlist=["ArtifactRef"]).ArtifactRef(
        **output["mask_artifact"]
    )
    propagated = artifacts.get(persisted, scope=SCOPE)
    decoded = np.frombuffer(propagated, dtype=np.uint8).reshape(h, w)
    assert decoded[10:20, 8:16].sum() >= 70
