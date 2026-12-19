from __future__ import annotations

from hashlib import sha256
import os
from pathlib import Path
import uuid

import pytest

from sentinel.runtime.contracts import IdempotencyConflict, LeaseLost, StageJobRequest
from sentinel.runtime.aws.postgres_stage_store import PostgresStageStore
from sentinel.runtime.aws.sqs_outbox import SqsOutboxDispatcher


@pytest.fixture()
def pg_store():
    try:
        import psycopg
    except ImportError:
        pytest.skip("psycopg is not installed")
    dsn = os.environ.get("CVAT_HARNESS_TEST_POSTGRES_DSN")
    if not dsn:
        pytest.skip("CVAT_HARNESS_TEST_POSTGRES_DSN is not configured")
    schema = Path(__file__).parents[1] / "sentinel" / "runtime" / "aws" / "schema.sql"
    with psycopg.connect(dsn) as connection:
        for statement in schema.read_text(encoding="utf-8").split(";"):
            if statement.strip():
                connection.execute(statement)
        connection.execute(
            "TRUNCATE harness_stage_events,harness_outbox,harness_stage_jobs RESTART IDENTITY CASCADE"
        )
    def factory():
        return psycopg.connect(dsn)
    return PostgresStageStore(factory), factory


def request(key: str, *, attempts: int = 3, stage: str = "decode") -> StageJobRequest:
    return StageJobRequest(
        idempotency_key=key,
        organization_id="org-test",
        project_id="project-test",
        run_id="run-test",
        stage=stage,
        payload={"frame_start": 0, "frame_end": 12},
        required_capabilities=frozenset({"cpu"}),
        max_attempts=attempts,
    )


def test_postgres_stage_claim_fencing_idempotency_and_completion(pg_store):
    store, _ = pg_store
    key = "postgres-stage-" + uuid.uuid4().hex
    job_id = store.enqueue(request(key), now=100)
    assert store.enqueue(request(key), now=100) == job_id

    with pytest.raises(IdempotencyConflict):
        store.enqueue(
            StageJobRequest(
                idempotency_key=key,
                organization_id="org-test",
                project_id="project-test",
                run_id="run-test",
                stage="decode",
                payload={"frame_start": 0, "frame_end": 99},
                required_capabilities=frozenset({"cpu"}),
            ),
            now=100,
        )

    first = store.claim("worker-a", frozenset({"cpu"}), lease_seconds=5, now=100)
    assert first is not None
    assert first.fencing_token == 1
    assert store.claim("worker-b", frozenset({"cpu"}), lease_seconds=5, now=104) is None

    second = store.claim("worker-b", frozenset({"cpu"}), lease_seconds=5, now=106)
    assert second is not None and second.fencing_token == 2
    output = {"artifact": "s3://bucket/mask"}
    digest = sha256(b'{"artifact":"s3://bucket/mask"}').hexdigest()
    with pytest.raises(LeaseLost):
        store.complete(first, output, digest, now=106)
    store.complete(second, output, digest, now=106)

    snapshot = store.get(job_id)
    assert snapshot.state == "succeeded"
    assert snapshot.output == output
    assert snapshot.output_sha256 == digest


def test_postgres_retry_backoff_and_terminal_attempt_budget(pg_store):
    store, _ = pg_store
    job_id = store.enqueue(request("postgres-retry-" + uuid.uuid4().hex, attempts=2), now=100)
    first = store.claim("worker", frozenset({"cpu"}), lease_seconds=10, now=100)
    assert first is not None
    store.retry(first, "TRANSIENT", "temporary provider issue", available_at=110, now=101)
    assert store.claim("worker", frozenset({"cpu"}), lease_seconds=10, now=109) is None

    second = store.claim("worker", frozenset({"cpu"}), lease_seconds=10, now=110)
    assert second is not None and second.attempt == 2
    store.retry(second, "TRANSIENT", "still unavailable", available_at=120, now=111)
    assert store.get(job_id).state == "failed"


class FakeSQS:
    def __init__(self):
        self.messages = []

    def send_message(self, **kwargs):
        self.messages.append(kwargs)
        return {"MessageId": "sqs-message-1"}


def test_postgres_outbox_publishes_only_committed_wakeup_messages(pg_store):
    store, factory = pg_store
    key = "postgres-outbox-" + uuid.uuid4().hex
    job_id = store.enqueue(request(key), now=100)
    sqs = FakeSQS()
    dispatcher = SqsOutboxDispatcher(
        factory,
        sqs,
        {"cpu": "https://sqs.test.local/cpu"},
    )

    report = dispatcher.publish_batch(now=100)
    assert report.published == 1
    assert sqs.messages[0]["QueueUrl"] == "https://sqs.test.local/cpu"
    assert job_id in sqs.messages[0]["MessageBody"]

    with factory() as connection:
        row = connection.execute(
            "SELECT published_at FROM harness_outbox WHERE job_id=%s",
            (job_id,),
        ).fetchone()
    assert row is not None and row[0] == 100
