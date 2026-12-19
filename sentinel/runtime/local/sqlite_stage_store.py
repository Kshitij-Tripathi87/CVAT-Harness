"""SQLite WAL stage ledger for development and single-user local installs.

Cloud deployments use PostgreSQL + transactional outbox + SQS. This adapter is
kept intentionally single-host and implements the same fenced StageStore contract.
"""
from __future__ import annotations

from contextlib import contextmanager
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import time
from typing import Any, Iterator
import uuid

from sentinel.runtime.contracts import (
    IdempotencyConflict,
    LeaseLost,
    StageJobRequest,
    StageLease,
    StageSnapshot,
)


def _canonical_json(value: Any) -> str:
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )


def _digest_json(value: Any) -> str:
    return sha256(_canonical_json(value).encode("utf-8")).hexdigest()


class SQLiteStageStore:
    """Durable local stage store with atomic claim and monotonically increasing fences."""

    def __init__(self, path: str | Path):
        self.path = Path(path).expanduser()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA synchronous=FULL")
            db.executescript(
                """
                CREATE TABLE IF NOT EXISTS stage_jobs (
                    job_id TEXT PRIMARY KEY,
                    idempotency_key TEXT NOT NULL UNIQUE,
                    input_digest TEXT NOT NULL,
                    organization_id TEXT NOT NULL,
                    project_id TEXT NOT NULL,
                    run_id TEXT NOT NULL,
                    stage TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    capabilities_json TEXT NOT NULL,
                    priority INTEGER NOT NULL,
                    max_attempts INTEGER NOT NULL,
                    attempts INTEGER NOT NULL DEFAULT 0,
                    state TEXT NOT NULL,
                    available_at REAL NOT NULL,
                    lease_owner TEXT,
                    lease_expires_at REAL,
                    fencing_token INTEGER NOT NULL DEFAULT 0,
                    output_json TEXT,
                    output_sha256 TEXT,
                    error_code TEXT,
                    error_message TEXT,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS ix_stage_jobs_claim
                    ON stage_jobs(state, available_at, priority, created_at);
                CREATE INDEX IF NOT EXISTS ix_stage_jobs_run
                    ON stage_jobs(run_id, stage, state);
                CREATE TABLE IF NOT EXISTS stage_events (
                    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    job_id TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    fencing_token INTEGER NOT NULL,
                    worker_id TEXT,
                    detail_json TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    FOREIGN KEY(job_id) REFERENCES stage_jobs(job_id)
                );
                """
            )

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=15.0, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA busy_timeout=15000")
        return db

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        db = self._connect()
        try:
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    @staticmethod
    def _event(
        db: sqlite3.Connection,
        job_id: str,
        event_type: str,
        fencing_token: int,
        worker_id: str | None,
        detail: dict[str, Any],
        now: float,
    ) -> None:
        db.execute(
            """
            INSERT INTO stage_events(
                job_id,event_type,fencing_token,worker_id,detail_json,created_at
            ) VALUES (?,?,?,?,?,?)
            """,
            (
                job_id,
                event_type,
                fencing_token,
                worker_id,
                _canonical_json(detail),
                now,
            ),
        )

    def enqueue(self, request: StageJobRequest, *, now: float | None = None) -> str:
        payload = dict(request.payload)
        payload_json = _canonical_json(payload)
        input_digest = _digest_json(
            {
                "organization_id": request.organization_id,
                "project_id": request.project_id,
                "run_id": request.run_id,
                "stage": request.stage,
                "payload": payload,
                "capabilities": sorted(request.required_capabilities),
            }
        )
        current = time.time() if now is None else float(now)
        job_id = uuid.uuid4().hex
        with self._transaction() as db:
            try:
                db.execute(
                    """
                    INSERT INTO stage_jobs(
                        job_id,idempotency_key,input_digest,organization_id,project_id,
                        run_id,stage,payload_json,capabilities_json,priority,max_attempts,
                        state,available_at,created_at,updated_at
                    ) VALUES (?,?,?,?,?,?,?,?,?,?,?,'queued',?,?,?)
                    """,
                    (
                        job_id,
                        request.idempotency_key,
                        input_digest,
                        request.organization_id,
                        request.project_id,
                        request.run_id,
                        request.stage,
                        payload_json,
                        _canonical_json(sorted(request.required_capabilities)),
                        request.priority,
                        request.max_attempts,
                        current,
                        current,
                        current,
                    ),
                )
            except sqlite3.IntegrityError:
                row = db.execute(
                    "SELECT job_id,input_digest FROM stage_jobs WHERE idempotency_key=?",
                    (request.idempotency_key,),
                ).fetchone()
                if row is None:
                    raise
                if row["input_digest"] != input_digest:
                    raise IdempotencyConflict(
                        "stage idempotency key was reused with different scope or input"
                    ) from None
                return str(row["job_id"])
            self._event(
                db,
                job_id,
                "stage.queued",
                0,
                None,
                {"stage": request.stage, "input_digest": input_digest},
                current,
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
        with self._transaction() as db:
            exhausted = db.execute(
                """
                SELECT job_id,fencing_token FROM stage_jobs
                WHERE state='running' AND lease_expires_at<=? AND attempts>=max_attempts
                """,
                (current,),
            ).fetchall()
            for expired in exhausted:
                db.execute(
                    """
                    UPDATE stage_jobs SET state='failed',lease_owner=NULL,lease_expires_at=NULL,
                        error_code='MAX_ATTEMPTS',error_message='lease expired after the final attempt',
                        updated_at=? WHERE job_id=?
                    """,
                    (current, expired["job_id"]),
                )
                self._event(
                    db,
                    str(expired["job_id"]),
                    "stage.failed",
                    int(expired["fencing_token"]),
                    None,
                    {"error_code": "MAX_ATTEMPTS", "message": "lease expired after the final attempt"},
                    current,
                )
            rows = db.execute(
                """
                SELECT * FROM stage_jobs
                WHERE (
                    (state IN ('queued','retry_wait') AND available_at<=?)
                    OR (state='running' AND lease_expires_at<=?)
                )
                AND attempts < max_attempts
                AND (? IS NULL OR job_id=?)
                ORDER BY priority DESC, created_at ASC
                LIMIT 128
                """,
                (current, current, job_id, job_id),
            ).fetchall()
            selected = None
            required = None
            for row in rows:
                candidate = frozenset(json.loads(row["capabilities_json"]))
                if candidate.issubset(capabilities):
                    selected = row
                    required = candidate
                    break
            if selected is None:
                return None

            token = int(selected["fencing_token"]) + 1
            attempt = int(selected["attempts"]) + 1
            expires = current + lease_seconds
            previous_state = str(selected["state"])
            db.execute(
                """
                UPDATE stage_jobs
                SET state='running',attempts=?,lease_owner=?,lease_expires_at=?,
                    fencing_token=?,error_code=NULL,error_message=NULL,updated_at=?
                WHERE job_id=?
                """,
                (attempt, worker_id, expires, token, current, selected["job_id"]),
            )
            self._event(
                db,
                str(selected["job_id"]),
                "stage.lease_recovered" if previous_state == "running" else "stage.claimed",
                token,
                worker_id,
                {"attempt": attempt, "previous_state": previous_state, "lease_expires_at": expires},
                current,
            )
            return StageLease(
                job_id=str(selected["job_id"]),
                idempotency_key=str(selected["idempotency_key"]),
                organization_id=str(selected["organization_id"]),
                project_id=str(selected["project_id"]),
                run_id=str(selected["run_id"]),
                stage=str(selected["stage"]),
                payload=json.loads(selected["payload_json"]),
                required_capabilities=required or frozenset(),
                attempt=attempt,
                max_attempts=int(selected["max_attempts"]),
                worker_id=worker_id,
                fencing_token=token,
                lease_expires_at=expires,
            )

    def _owned_row(
        self,
        db: sqlite3.Connection,
        lease: StageLease,
        now: float,
    ) -> sqlite3.Row:
        row = db.execute(
            """
            SELECT * FROM stage_jobs
            WHERE job_id=? AND state='running' AND lease_owner=?
              AND fencing_token=? AND lease_expires_at>?
            """,
            (lease.job_id, lease.worker_id, lease.fencing_token, now),
        ).fetchone()
        if row is None:
            raise LeaseLost("stage lease expired or was superseded by a newer fencing token")
        return row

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
        with self._transaction() as db:
            self._owned_row(db, lease, current)
            db.execute(
                "UPDATE stage_jobs SET lease_expires_at=?,updated_at=? WHERE job_id=?",
                (expires, current, lease.job_id),
            )
            self._event(
                db,
                lease.job_id,
                "stage.heartbeat",
                lease.fencing_token,
                lease.worker_id,
                {"lease_expires_at": expires},
                current,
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
        encoded = _canonical_json(output)
        actual_digest = sha256(encoded.encode("utf-8")).hexdigest()
        if actual_digest != output_sha256:
            raise ValueError("stage output digest does not match canonical output")
        with self._transaction() as db:
            self._owned_row(db, lease, current)
            db.execute(
                """
                UPDATE stage_jobs SET state='succeeded',output_json=?,output_sha256=?,
                    lease_owner=NULL,lease_expires_at=NULL,updated_at=?
                WHERE job_id=?
                """,
                (encoded, actual_digest, current, lease.job_id),
            )
            self._event(
                db,
                lease.job_id,
                "stage.succeeded",
                lease.fencing_token,
                lease.worker_id,
                {"output_sha256": actual_digest},
                current,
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
        with self._transaction() as db:
            self._owned_row(db, lease, current)
            db.execute(
                """
                UPDATE stage_jobs SET state=?,available_at=?,lease_owner=NULL,
                    lease_expires_at=NULL,error_code=?,error_message=?,updated_at=?
                WHERE job_id=?
                """,
                (state, available_at, error_code[:64], error_message[:512], current, lease.job_id),
            )
            self._event(
                db,
                lease.job_id,
                "stage.retry_scheduled" if state == "retry_wait" else "stage.failed",
                lease.fencing_token,
                lease.worker_id,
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
        with self._transaction() as db:
            self._owned_row(db, lease, current)
            db.execute(
                """
                UPDATE stage_jobs SET state='failed',lease_owner=NULL,lease_expires_at=NULL,
                    error_code=?,error_message=?,updated_at=? WHERE job_id=?
                """,
                (error_code[:64], error_message[:512], current, lease.job_id),
            )
            self._event(
                db,
                lease.job_id,
                "stage.failed",
                lease.fencing_token,
                lease.worker_id,
                {"error_code": error_code[:64], "message": error_message[:512]},
                current,
            )

    def get(self, job_id: str) -> StageSnapshot:
        with self._connect() as db:
            row = db.execute("SELECT * FROM stage_jobs WHERE job_id=?", (job_id,)).fetchone()
        if row is None:
            raise KeyError(job_id)
        return StageSnapshot(
            job_id=str(row["job_id"]),
            state=str(row["state"]),
            attempt=int(row["attempts"]),
            max_attempts=int(row["max_attempts"]),
            fencing_token=int(row["fencing_token"]),
            organization_id=str(row["organization_id"]),
            project_id=str(row["project_id"]),
            run_id=str(row["run_id"]),
            stage=str(row["stage"]),
            available_at=float(row["available_at"]),
            output=json.loads(row["output_json"]) if row["output_json"] else None,
            output_sha256=row["output_sha256"],
            error_code=row["error_code"],
            error_message=row["error_message"],
        )

    def events(self, job_id: str) -> list[dict[str, Any]]:
        with self._connect() as db:
            rows = db.execute(
                "SELECT * FROM stage_events WHERE job_id=? ORDER BY event_id",
                (job_id,),
            ).fetchall()
        return [
            {
                "event_id": int(row["event_id"]),
                "event_type": str(row["event_type"]),
                "fencing_token": int(row["fencing_token"]),
                "worker_id": row["worker_id"],
                "detail": json.loads(row["detail_json"]),
                "created_at": float(row["created_at"]),
            }
            for row in rows
        ]

    def close(self) -> None:
        """No persistent connection is kept open; available for adapter symmetry."""
        return None
