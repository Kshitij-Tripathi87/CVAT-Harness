from __future__ import annotations

from io import BytesIO
from hashlib import sha256

import pytest

from sentinel.runtime.aws.s3_artifacts import S3ArtifactStore
from sentinel.runtime.aws.sqs_outbox import SqsOutboxDispatcher


class FakeS3:
    def __init__(self):
        self.objects = {}
        self.put_calls = []

    def put_object(self, **kwargs):
        self.put_calls.append(kwargs)
        self.objects[(kwargs["Bucket"], kwargs["Key"])] = {
            "Body": kwargs["Body"],
            "ContentType": kwargs["ContentType"],
            "Metadata": kwargs["Metadata"],
            "ServerSideEncryption": kwargs["ServerSideEncryption"],
            "SSEKMSKeyId": kwargs["SSEKMSKeyId"],
            "ContentLength": len(kwargs["Body"]),
        }

    def get_object(self, *, Bucket, Key):
        item = self.objects[(Bucket, Key)]
        return {
            **{key: item[key] for key in ("ContentType", "Metadata", "ServerSideEncryption", "SSEKMSKeyId", "ContentLength")},
            "Body": BytesIO(item["Body"]),
        }


def test_s3_artifact_store_uses_kms_content_hash_and_tenant_scope():
    s3 = FakeS3()
    store = S3ArtifactStore(
        "cvat-harness-artifacts-prod",
        kms_key_id="alias/cvat-harness-artifacts",
        s3_client=s3,
    )
    scope = {"organization_id": "org-1", "project_id": "project-1", "run_id": "run-42"}
    payload = b"encoded-rle-mask"
    ref = store.put(payload, media_type="application/octet-stream", scope=scope)

    assert ref.sha256 == sha256(payload).hexdigest()
    assert "/org-1/project-1/run-42/" in ref.uri
    assert s3.put_calls[0]["ServerSideEncryption"] == "aws:kms"
    assert s3.put_calls[0]["SSEKMSKeyId"] == "alias/cvat-harness-artifacts"
    assert store.get(ref, scope=scope) == payload

    other = {**scope, "project_id": "another-project"}
    with pytest.raises(PermissionError, match="outside"):
        store.get(ref, scope=other)
    with pytest.raises(PermissionError, match="require"):
        store.get(ref)


class FakeCursor:
    def __init__(self, rows):
        self.rows = rows
        self.updates = []

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def execute(self, query, params):
        if "SELECT outbox_id" in query:
            self.selected = self.rows
        else:
            self.updates.append((query, params))
        return self

    def fetchall(self):
        return self.selected


class FakeConnection:
    def __init__(self, cursor):
        self._cursor = cursor

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def cursor(self):
        return self._cursor


class FakeSQS:
    def __init__(self, *, fail=False):
        self.fail = fail
        self.messages = []

    def send_message(self, **kwargs):
        if self.fail:
            raise TimeoutError("temporary")
        self.messages.append(kwargs)
        return {"MessageId": "message-1"}


def test_sqs_outbox_publishes_wakeup_and_marks_outbox_row():
    cursor = FakeCursor([
        ("outbox-1", "job-1", "gpu", {"job_id": "job-1", "stage": "sam.segment"}, 0)
    ])
    connection = FakeConnection(cursor)
    sqs = FakeSQS()
    dispatcher = SqsOutboxDispatcher(
        lambda: connection,
        sqs,
        {"cpu": "https://sqs.local/cpu", "gpu": "https://sqs.local/gpu"},
    )

    report = dispatcher.publish_batch(now=100)
    assert report.published == 1
    assert report.deferred == 0
    assert len(sqs.messages) == 1
    assert sqs.messages[0]["QueueUrl"] == "https://sqs.local/gpu"
    assert cursor.updates[0][1] == (100, "outbox-1")


def test_sqs_outbox_defers_provider_error_with_backoff():
    cursor = FakeCursor([
        ("outbox-2", "job-2", "cpu", {"job_id": "job-2"}, 1)
    ])
    sqs = FakeSQS(fail=True)
    dispatcher = SqsOutboxDispatcher(
        lambda: FakeConnection(cursor),
        sqs,
        {"cpu": "https://sqs.local/cpu"},
        base_backoff_seconds=5,
        max_backoff_seconds=20,
    )

    report = dispatcher.publish_batch(now=200)
    assert report.published == 0
    assert report.deferred == 1
    sql, params = cursor.updates[0]
    assert "available_at=%s" in sql
    assert params[0] == 210
    assert params[1] == "TimeoutError"


def test_sqs_worker_dispatches_the_exact_job_and_checks_authoritative_identity(tmp_path):
    from sentinel.runtime.aws.sqs_worker import SqsStageConsumer
    from sentinel.runtime.contracts import StageJobRequest, WorkerProfile
    from sentinel.runtime.local.sqlite_stage_store import SQLiteStageStore
    from sentinel.runtime.worker import StageWorker

    class Queue:
        def __init__(self):
            self.deleted = []
            self.visibility = []
        def delete_message(self, **kwargs):
            self.deleted.append(kwargs)
        def change_message_visibility(self, **kwargs):
            self.visibility.append(kwargs)

    store = SQLiteStageStore(tmp_path / "sqs-consumer.db")
    first_id = store.enqueue(StageJobRequest(
        idempotency_key="sqs-first-job-0001",
        organization_id="org-a",
        project_id="project-a",
        run_id="run-a",
        stage="decode",
        payload={"target": "first"},
    ))
    second_id = store.enqueue(StageJobRequest(
        idempotency_key="sqs-second-job-0002",
        organization_id="org-a",
        project_id="project-a",
        run_id="run-b",
        stage="decode",
        payload={"target": "second"},
    ))
    seen = []
    worker = StageWorker(
        store,
        WorkerProfile(worker_id="cpu-worker", capabilities=frozenset({"cpu"}),
                      lease_seconds=10),
    )
    worker.register("decode", lambda ctx: (seen.append(ctx.lease.payload["target"]) or {"ok": True}))
    sqs = Queue()
    consumer = SqsStageConsumer(
        worker,
        sqs,
        "https://sqs.local/cpu",
        visibility_timeout=30,
        wait_time_seconds=0,
    )

    body = {
        "job_id": second_id,
        "organization_id": "org-a",
        "project_id": "project-a",
        "run_id": "run-b",
        "stage": "decode",
        "queue_name": "cpu",
    }
    result = consumer.handle_message({
        "ReceiptHandle": "receipt-1",
        "Body": __import__("json").dumps(body),
    })
    assert result == "completed_or_failed"
    assert seen == ["second"]
    assert store.get(second_id).state == "succeeded"
    assert store.get(first_id).state == "queued"
    assert len(sqs.deleted) == 1


def test_sqs_worker_discards_identity_mismatch_without_running_job(tmp_path):
    import json
    from sentinel.runtime.aws.sqs_worker import SqsStageConsumer
    from sentinel.runtime.contracts import StageJobRequest, WorkerProfile
    from sentinel.runtime.local.sqlite_stage_store import SQLiteStageStore
    from sentinel.runtime.worker import StageWorker

    class Queue:
        def __init__(self):
            self.deleted = []
        def delete_message(self, **kwargs):
            self.deleted.append(kwargs)
        def change_message_visibility(self, **kwargs):
            raise AssertionError("mismatched message should not be deferred")

    store = SQLiteStageStore(tmp_path / "sqs-mismatch.db")
    job_id = store.enqueue(StageJobRequest(
        idempotency_key="sqs-mismatch-job-0001",
        organization_id="org-a",
        project_id="project-a",
        run_id="run-a",
        stage="decode",
        payload={},
    ))
    worker = StageWorker(
        store,
        WorkerProfile(worker_id="cpu-worker", capabilities=frozenset({"cpu"}),
                      lease_seconds=10),
    )
    called = []
    worker.register("decode", lambda _ctx: (called.append(True) or {"ok": True}))
    sqs = Queue()
    consumer = SqsStageConsumer(worker, sqs, "https://sqs.local/cpu", visibility_timeout=30)

    body = {
        "job_id": job_id,
        "organization_id": "org-b",
        "project_id": "project-a",
        "run_id": "run-a",
        "stage": "decode",
        "queue_name": "cpu",
    }
    result = consumer.handle_message({"ReceiptHandle": "receipt-2", "Body": json.dumps(body)})
    assert result == "discarded_identity_mismatch"
    assert called == []
    assert store.get(job_id).state == "queued"
    assert len(sqs.deleted) == 1
