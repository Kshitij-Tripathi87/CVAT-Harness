"""PostgreSQL StageStore implementation for AWS and customer-operated PostgreSQL.

The database is authoritative. SQS is only a wake-up transport fed by the
transactional outbox. Workers claim rows using FOR UPDATE SKIP LOCKED and
publish only with the current lease owner + fencing token.
"""
from __future__ import annotations

from hashlib import sha256
import json
import time
from typing import Any, Callable
import uuid

from sentinel.runtime.contracts import (
    IdempotencyConflict,
    LeaseLost,
    StageJobRequest,
    StageLease,
    StageSnapshot,
)


ConnectionFactory = Callable[[], Any]


def _json(value: Any) -> str:
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )


def _input_digest(request: StageJobRequest) -> str:
    return sha256(
        _json(
            {
                "organization_id": request.organization_id,
                "project_id": request.project_id,
                "run_id": request.run_id,
                "stage": request.stage,
                "payload": dict(request.payload),
                "capabilities": sorted(request.required_capabilities),
            }
        ).encode("utf-8")
    ).hexdigest()


class PostgresStageStore:
    """Durable cloud store. connection_factory must return a psycopg connection.

    Connections must use transaction mode (autocommit=False). The store does
    not import or initialize AWS clients; it is also usable with customer Postgres.
    """

    def __init__(self, connection_factory: ConnectionFactory):
        self.connection_factory = connection_factory

    @staticmethod
    def _event(
        cursor: Any,
        job_id: str,
        event_type: str,
        fencing_token: int,
        worker_id: str | None,
        detail: dict[str, Any],
        now: float,
    ) -> None:
        cursor.execute(
            """
            INSERT INTO harness_stage_events(
                job_id,event_type,fencing_token,worker_id,detail_json,created_at
            ) VALUES (%s,%s,%s,%s,%s::jsonb,%s)
            """,
            (job_id, event_type, fencing_token, worker_id, _json(detail), now),
        )

    def enqueue(self, request: StageJobRequest, *, now: float | None = None) -> str:
        current = time.time() if now is None else float(now)
        job_id = uuid.uuid4().hex
        outbox_id = uuid.uuid4().hex
        digest = _input_digest(request)
        queue_name = "gpu" if "gpu" in request.required_capabilities else "cpu"
        payload = {
            "job_id": job_id,
            "organization_id": request.organization_id,
            "project_id": request.project_id,
            "run_id": request.run_id,
            "stage": request.stage,
            "queue_name": queue_name,
        }
        with self.connection_factory() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    INSERT INTO harness_stage_jobs(
                        job_id,idempotency_key,input_digest,organization_id,project_id,
                        run_id,stage,payload_json,required_capabilities,priority,max_attempts,
                        state,available_at,created_at,updated_at
                    ) VALUES (
                        %s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s::jsonb,%s,%s,
                        'queued',%s,%s,%s
                    )
                    ON CONFLICT (idempotency_key) DO NOTHING
                    RETURNING job_id
                    """,
                    (
                        job_id,
                        request.idempotency_key,
                        digest,
                        request.organization_id,
                        request.project_id,
                        request.run_id,
                        request.stage,
                        _json(dict(request.payload)),
                        _json(sorted(request.required_capabilities)),
                        request.priority,
                        request.max_attempts,
                        current,
                        current,
                        current,
                    ),
                )
                inserted = cursor.fetchone()
                if inserted is None:
                    cursor.execute(
                        "SELECT job_id,input_digest FROM harness_stage_jobs WHERE idempotency_key=%s",
                        (request.idempotency_key,),
                    )
                    existing = cursor.fetchone()
                    if existing is None:
                        raise RuntimeError("idempotency conflict row disappeared")
                    existing_job_id, existing_digest = existing
                    if str(existing_digest) != digest:
                        raise IdempotencyConflict(
                            "stage idempotency key was reused with different scope or input"
                        )
                    return str(existing_job_id)

                self._event(
                    cursor,
                    job_id,
                    "stage.queued",
                    0,
                    None,
                    {"stage": request.stage, "input_digest": digest},
                    current,
                )
                cursor.execute(
                    """
                    INSERT INTO harness_outbox(
                        outbox_id,job_id,queue_name,payload_json,created_at,available_at
                    ) VALUES (%s,%s,%s,%s::jsonb,%s,%s)
                    """,
                    (outbox_id, job_id, queue_name, _json(payload), current, current),
                )
        return job_id

    def claim(
        self,
        worker_id: str,
        capabilities: frozenset[str],
        *,
        lease_seconds: float,
        job_id: str | None = None,
        now: float | None = None,
    ) -> StageLease | None:
        if not worker_id or len(worker_id) > 128:
            raise ValueError("worker_id is required")
        if lease_seconds <= 0:
            raise ValueError("lease_seconds must be positive")
        current = time.time() if now is None else float(now)
        with self.connection_factory() as connection:
            with connection.cursor() as cursor:
                expired = cursor.execute(
                    """
                    UPDATE harness_stage_jobs
                    SET state='failed',lease_owner=NULL,lease_expires_at=NULL,
                        error_code='MAX_ATTEMPTS',
                        error_message='lease expired after the final attempt',updated_at=%s
                    WHERE state='running' AND lease_expires_at<=%s
                      AND attempts>=max_attempts
                    RETURNING job_id,fencing_token
                    """,
                    (current, current),
                ).fetchall()
                for expired_job_id, token in expired:
                    self._event(
                        cursor,
                        str(expired_job_id),
                        "stage.failed",
                        int(token),
                        None,
                        {"error_code": "MAX_ATTEMPTS", "message": "lease expired after the final attempt"},
                        current,
                    )

                cursor.execute(
                    """
                    SELECT job_id,idempotency_key,organization_id,project_id,run_id,stage,
                           payload_json,required_capabilities,attempts,max_attempts,
                           fencing_token,state
                    FROM harness_stage_jobs
                    WHERE (
                        (state IN ('queued','retry_wait') AND available_at<=%s)
                        OR (state='running' AND lease_expires_at<=%s)
                    )
                    AND attempts<max_attempts
                    AND (%s::text IS NULL OR job_id=%s)
                    AND required_capabilities <@ %s::jsonb
                    ORDER BY priority DESC,created_at ASC
                    LIMIT 1
                    FOR UPDATE SKIP LOCKED
                    """,
                    (current, current, job_id, job_id, _json(sorted(capabilities))),
                )
                row = cursor.fetchone()
                if row is None:
                    return None
                (
                    job_id,idempotency_key,organization_id,project_id,run_id,stage,
                    payload,required,attempts,max_attempts,old_token,previous_state,
                ) = row
                token = int(old_token) + 1
                attempt = int(attempts) + 1
                expires = current + lease_seconds
                cursor.execute(
                    """
                    UPDATE harness_stage_jobs
                    SET state='running',attempts=%s,lease_owner=%s,lease_expires_at=%s,
                        fencing_token=%s,error_code=NULL,error_message=NULL,updated_at=%s
                    WHERE job_id=%s
                    """,
                    (attempt,worker_id,expires,token,current,job_id),
                )
                self._event(
                    cursor,
                    str(job_id),
                    "stage.lease_recovered" if previous_state == "running" else "stage.claimed",
                    token,
                    worker_id,
                    {"attempt": attempt, "previous_state": previous_state, "lease_expires_at": expires},
                    current,
                )
                return StageLease(
                    job_id=str(job_id),
                    idempotency_key=str(idempotency_key),
                    organization_id=str(organization_id),
                    project_id=str(project_id),
                    run_id=str(run_id),
                    stage=str(stage),
                    payload=payload if isinstance(payload, dict) else json.loads(payload),
                    required_capabilities=frozenset(required if isinstance(required, list) else json.loads(required)),
                    attempt=attempt,
                    max_attempts=int(max_attempts),
                    worker_id=worker_id,
                    fencing_token=token,
                    lease_expires_at=expires,
                )

    def _check_lease(self, cursor: Any, lease: StageLease, now: float) -> None:
        cursor.execute(
            """
            SELECT 1 FROM harness_stage_jobs
            WHERE job_id=%s AND state='running' AND lease_owner=%s
              AND fencing_token=%s AND lease_expires_at>%s
            FOR UPDATE
            """,
            (lease.job_id, lease.worker_id, lease.fencing_token, now),
        )
        if cursor.fetchone() is None:
            raise LeaseLost("stage lease expired or was superseded by a newer fencing token")

    def heartbeat(
        self,
        lease: StageLease,
        *,
        lease_seconds: float,
        now: float | None = None,
    ) -> StageLease:
        if lease_seconds <= 0:
            raise ValueError("lease_seconds must be positive")
        current = time.time() if now is None else float(now)
        expires = current + lease_seconds
        with self.connection_factory() as connection:
            with connection.cursor() as cursor:
                self._check_lease(cursor, lease, current)
                cursor.execute(
                    """
                    UPDATE harness_stage_jobs SET lease_expires_at=%s,updated_at=%s
                    WHERE job_id=%s AND lease_owner=%s AND fencing_token=%s
                    """,
                    (expires,current,lease.job_id,lease.worker_id,lease.fencing_token),
                )
                self._event(
                    cursor, lease.job_id, "stage.heartbeat", lease.fencing_token,
                    lease.worker_id, {"lease_expires_at": expires}, current,
                )
        return StageLease(**{**lease.__dict__, "lease_expires_at": expires})

    def complete(
        self,
        lease: StageLease,
        output: dict[str, Any],
        output_sha256: str,
        *,
        now: float | None = None,
    ) -> None:
        current = time.time() if now is None else float(now)
        encoded = _json(output)
        actual = sha256(encoded.encode("utf-8")).hexdigest()
        if actual != output_sha256:
            raise ValueError("stage output digest does not match canonical output")
        with self.connection_factory() as connection:
            with connection.cursor() as cursor:
                self._check_lease(cursor, lease, current)
                cursor.execute(
                    """
                    UPDATE harness_stage_jobs
                    SET state='succeeded',output_json=%s::jsonb,output_sha256=%s,
                        lease_owner=NULL,lease_expires_at=NULL,updated_at=%s
                    WHERE job_id=%s AND lease_owner=%s AND fencing_token=%s
                    """,
                    (encoded,actual,current,lease.job_id,lease.worker_id,lease.fencing_token),
                )
                self._event(
                    cursor, lease.job_id, "stage.succeeded", lease.fencing_token,
                    lease.worker_id, {"output_sha256": actual}, current,
                )

    def retry(
        self,
        lease: StageLease,
        error_code: str,
        error_message: str,
        *,
        available_at: float,
        now: float | None = None,
    ) -> None:
        current = time.time() if now is None else float(now)
        if available_at < current:
            raise ValueError("retry availability cannot be in the past")
        state = "retry_wait" if lease.attempt < lease.max_attempts else "failed"
        with self.connection_factory() as connection:
            with connection.cursor() as cursor:
                self._check_lease(cursor, lease, current)
                cursor.execute(
                    """
                    UPDATE harness_stage_jobs
                    SET state=%s,available_at=%s,lease_owner=NULL,lease_expires_at=NULL,
                        error_code=%s,error_message=%s,updated_at=%s
                    WHERE job_id=%s
                    """,
                    (state,available_at,error_code[:64],error_message[:512],current,lease.job_id),
                )
                self._event(
                    cursor, lease.job_id, "stage.retry_scheduled" if state == "retry_wait" else "stage.failed",
                    lease.fencing_token, lease.worker_id,
                    {"error_code": error_code[:64], "message": error_message[:512], "available_at": available_at},
                    current,
                )

    def fail(
        self,
        lease: StageLease,
        error_code: str,
        error_message: str,
        *,
        now: float | None = None,
    ) -> None:
        current = time.time() if now is None else float(now)
        with self.connection_factory() as connection:
            with connection.cursor() as cursor:
                self._check_lease(cursor, lease, current)
                cursor.execute(
                    """
                    UPDATE harness_stage_jobs SET state='failed',lease_owner=NULL,
                        lease_expires_at=NULL,error_code=%s,error_message=%s,updated_at=%s
                    WHERE job_id=%s
                    """,
                    (error_code[:64],error_message[:512],current,lease.job_id),
                )
                self._event(
                    cursor, lease.job_id, "stage.failed", lease.fencing_token,
                    lease.worker_id, {"error_code": error_code[:64], "message": error_message[:512]},
                    current,
                )

    def get(self, job_id: str) -> StageSnapshot:
        with self.connection_factory() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT state,attempts,max_attempts,fencing_token,organization_id,
                           project_id,run_id,stage,available_at,output_json,
                           output_sha256,error_code,error_message
                    FROM harness_stage_jobs WHERE job_id=%s
                    """,
                    (job_id,),
                )
                row = cursor.fetchone()
        if row is None:
            raise KeyError(job_id)
        (
            state,attempts,max_attempts,token,organization_id,project_id,run_id,
            stage,available_at,output,digest,error_code,error_message,
        ) = row
        if isinstance(output, str):
            output = json.loads(output)
        return StageSnapshot(
            job_id=job_id,
            state=str(state),
            attempt=int(attempts),
            max_attempts=int(max_attempts),
            fencing_token=int(token),
            organization_id=str(organization_id),
            project_id=str(project_id),
            run_id=str(run_id),
            stage=str(stage),
            available_at=float(available_at),
            output=output,
            output_sha256=digest,
            error_code=error_code,
            error_message=error_message,
        )
