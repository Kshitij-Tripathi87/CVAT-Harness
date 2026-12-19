from __future__ import annotations

from hashlib import sha256

import pytest

from sentinel.runtime.contracts import (
    IdempotencyConflict,
    LeaseLost,
    RetryableStageError,
    StageJobRequest,
    WorkerProfile,
)
from sentinel.runtime.local.artifacts import LocalArtifactStore
from sentinel.runtime.local.sqlite_stage_store import SQLiteStageStore
from sentinel.runtime.worker import StageWorker


def request(*, key="run1-decode-000", stage="decode", capabilities=frozenset({"cpu"}), attempts=3):
    return StageJobRequest(
        idempotency_key=key,
        organization_id="org-1",
        project_id="project-1",
        run_id="run-1",
        stage=stage,
        payload={"frame_start": 0, "frame_end": 32},
        required_capabilities=capabilities,
        max_attempts=attempts,
    )


def test_enqueue_is_idempotent_but_rejects_changed_stage_input(tmp_path):
    store = SQLiteStageStore(tmp_path / "stages.db")
    job_id = store.enqueue(request())
    assert store.enqueue(request()) == job_id

    changed = StageJobRequest(
        idempotency_key="run1-decode-000",
        organization_id="org-1",
        project_id="project-1",
        run_id="run-1",
        stage="decode",
        payload={"frame_start": 0, "frame_end": 64},
        required_capabilities=frozenset({"cpu"}),
    )
    with pytest.raises(IdempotencyConflict):
        store.enqueue(changed)


def test_expired_lease_is_taken_over_and_old_fencing_token_cannot_publish(tmp_path):
    store = SQLiteStageStore(tmp_path / "stages.db")
    job_id = store.enqueue(request(), now=100)

    first = store.claim("worker-a", frozenset({"cpu"}), lease_seconds=5, now=100)
    assert first is not None
    assert first.fencing_token == 1
    assert first.attempt == 1

    assert store.claim("worker-b", frozenset({"cpu"}), lease_seconds=5, now=104) is None
    second = store.claim("worker-b", frozenset({"cpu"}), lease_seconds=5, now=106)
    assert second is not None
    assert second.fencing_token == 2
    assert second.attempt == 2

    output = {"artifact": "sha256:abc"}
    digest = sha256(b'{"artifact":"sha256:abc"}').hexdigest()
    with pytest.raises(LeaseLost):
        store.complete(first, output, digest, now=106)
    store.complete(second, output, digest, now=106)
    assert store.get(job_id).state == "succeeded"
    assert store.get(job_id).output == output


def test_worker_capability_admission_and_retry_schedule(tmp_path):
    store = SQLiteStageStore(tmp_path / "stages.db")
    gpu_job = store.enqueue(request(key="gpu-stage-001", stage="sam.segment", capabilities=frozenset({"gpu", "sam3"})), now=10)
    cpu_job = store.enqueue(request(key="cpu-stage-001", stage="geometry.convert"), now=10)

    assert store.claim("cpu-1", frozenset({"cpu"}), lease_seconds=10, now=10).job_id == cpu_job
    assert store.claim("cpu-2", frozenset({"cpu"}), lease_seconds=10, now=10) is None
    gpu_lease = store.claim("gpu-1", frozenset({"gpu", "sam3"}), lease_seconds=10, now=10)
    assert gpu_lease is not None and gpu_lease.job_id == gpu_job


def test_retry_is_delayed_and_exhaustion_becomes_terminal(tmp_path):
    store = SQLiteStageStore(tmp_path / "stages.db")
    job_id = store.enqueue(request(key="retry-job-0001", attempts=2), now=100)
    first = store.claim("worker", frozenset({"cpu"}), lease_seconds=10, now=100)
    assert first is not None
    store.retry(first, "TRANSIENT", "temporary provider unavailable", available_at=110, now=101)
    assert store.claim("worker", frozenset({"cpu"}), lease_seconds=10, now=109) is None

    second = store.claim("worker", frozenset({"cpu"}), lease_seconds=10, now=110)
    assert second is not None and second.attempt == 2
    store.retry(second, "TRANSIENT", "still unavailable", available_at=120, now=111)
    snapshot = store.get(job_id)
    assert snapshot.state == "failed"
    assert snapshot.attempt == 2


def test_worker_runs_handler_writes_canonical_output_and_records_event(tmp_path):
    store = SQLiteStageStore(tmp_path / "stages.db")
    job_id = store.enqueue(request())
    worker = StageWorker(
        store,
        WorkerProfile(worker_id="cpu-worker-1", capabilities=frozenset({"cpu"})),
    )
    worker.register("decode", lambda ctx: {"decoded_frames": 32, "run_id": ctx.lease.run_id})

    assert worker.run_once() is True
    assert worker.run_once() is False
    snapshot = store.get(job_id)
    assert snapshot.state == "succeeded"
    assert snapshot.output == {"decoded_frames": 32, "run_id": "run-1"}
    assert len(snapshot.output_sha256) == 64
    assert [event["event_type"] for event in store.events(job_id)] == [
        "stage.queued", "stage.claimed", "stage.succeeded"
    ]


def test_worker_retries_only_explicit_retryable_errors(tmp_path):
    store = SQLiteStageStore(tmp_path / "stages.db")
    clock = {"now": 100.0}
    job_id = store.enqueue(request(key="worker-retry-001", attempts=2), now=clock["now"])
    calls = {"count": 0}

    def handler(_ctx):
        calls["count"] += 1
        if calls["count"] == 1:
            raise RetryableStageError("GPU_BUSY", "GPU capacity temporarily unavailable")
        return {"ok": True}

    worker = StageWorker(
        store,
        WorkerProfile(worker_id="gpu-worker", capabilities=frozenset({"cpu", "gpu"})),
        retry_delay_seconds=2,
        clock=lambda: clock["now"],
    )
    worker.register("decode", handler)
    assert worker.run_once()
    assert store.get(job_id).state == "retry_wait"
    clock["now"] = 101.0
    assert not worker.run_once()
    clock["now"] = 102.0
    assert worker.run_once()
    assert store.get(job_id).state == "succeeded"
    assert calls["count"] == 2


def test_worker_does_not_register_cvat_mutation_stages(tmp_path):
    store = SQLiteStageStore(tmp_path / "stages.db")
    worker = StageWorker(
        store,
        WorkerProfile(worker_id="inference", capabilities=frozenset({"cpu"})),
    )
    with pytest.raises(ValueError, match="isolated"):
        worker.register("cvat.commit", lambda _ctx: {"written": True})


def test_local_artifact_store_is_content_addressed_and_namespace_scoped(tmp_path):
    store = LocalArtifactStore(tmp_path / "artifacts", namespace="tenant-a")
    ref = store.put(b"mask-bytes", media_type="application/octet-stream")
    assert ref.sha256 == sha256(b"mask-bytes").hexdigest()
    assert store.put(b"mask-bytes", media_type="application/octet-stream").uri == ref.uri
    assert store.get(ref) == b"mask-bytes"

    other = LocalArtifactStore(tmp_path / "artifacts", namespace="tenant-b")
    with pytest.raises(PermissionError):
        other.get(ref)


def test_local_artifact_store_enforces_organization_project_run_scope(tmp_path):
    store = LocalArtifactStore(tmp_path / "scoped-artifacts", namespace="harness")
    scope = {"organization_id": "org-a", "project_id": "project-1", "run_id": "run-1"}
    ref = store.put(b"private-mask", media_type="application/octet-stream", scope=scope)

    assert "/org-a/project-1/run-1/" in ref.uri
    assert store.get(ref, scope=scope) == b"private-mask"

    other_project = {**scope, "project_id": "project-2"}
    with pytest.raises(PermissionError, match="outside"):
        store.get(ref, scope=other_project)
    with pytest.raises(PermissionError, match="outside"):
        store.get(ref)


def test_stage_context_uses_lease_identity_for_artifact_scope(tmp_path):
    store = SQLiteStageStore(tmp_path / "context.db")
    worker = StageWorker(
        store,
        WorkerProfile(worker_id="cpu-worker", capabilities=frozenset({"cpu"})),
        artifacts=LocalArtifactStore(tmp_path / "ctx-artifacts", namespace="harness"),
    )
    job_id = worker.enqueue(request(key="context-artifact-001"))
    captured = {}

    def handler(ctx):
        ref = ctx.put_artifact(b"frame-preview", media_type="image/png")
        captured["uri"] = ref.uri
        captured["bytes"] = ctx.get_artifact(ref)
        captured["scope"] = ctx.artifact_scope
        return {"artifact_uri": ref.uri, "sha256": ref.sha256}

    worker.register("decode", handler)
    assert worker.run_once()
    snapshot = store.get(job_id)
    assert snapshot.state == "succeeded"
    assert captured["bytes"] == b"frame-preview"
    assert captured["scope"] == {
        "organization_id": "org-1",
        "project_id": "project-1",
        "run_id": "run-1",
    }
    assert "/org-1/project-1/run-1/" in captured["uri"]
