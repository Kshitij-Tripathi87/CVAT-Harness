"""Portable leased stage runner. CVAT mutation is intentionally not an allowed stage."""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json
from threading import Event, Lock, Thread
import time
from typing import Any, Callable, Mapping

from sentinel.runtime.supervisor import hard_deadline

from sentinel.runtime.contracts import (
    ArtifactStore,
    LeaseLost,
    RetryableStageError,
    StageJobRequest,
    ArtifactRef,
    StageLease,
    StageStore,
    WorkerProfile,
)


StageHandler = Callable[["StageContext"], Mapping[str, Any]]


@dataclass(frozen=True)
class StageContext:
    lease: StageLease
    artifacts: ArtifactStore | None
    heartbeat: Callable[[], StageLease]

    @property
    def artifact_scope(self) -> dict[str, str]:
        return {
            "organization_id": self.lease.organization_id,
            "project_id": self.lease.project_id,
            "run_id": self.lease.run_id,
        }

    def put_artifact(self, payload: bytes, *, media_type: str) -> ArtifactRef:
        if self.artifacts is None:
            raise RuntimeError("this worker has no artifact store configured")
        return self.artifacts.put(payload, media_type=media_type, scope=self.artifact_scope)

    def get_artifact(self, ref: ArtifactRef) -> bytes:
        if self.artifacts is None:
            raise RuntimeError("this worker has no artifact store configured")
        return self.artifacts.get(ref, scope=self.artifact_scope)


class StageWorker:
    """One process-local worker loop with DB-backed claims and lease renewal.

    Worker handlers must be idempotent and stage outputs must contain artifact
    references rather than raw image/mask arrays. Non-idempotent CVAT mutation is
    handled by a separate commit service and cannot be registered here.
    stage_timeout_seconds also arms the external launcher watchdog when supervised.
    """

    def __init__(
        self,
        store: StageStore,
        profile: WorkerProfile,
        *,
        artifacts: ArtifactStore | None = None,
        retry_delay_seconds: float = 2.0,
        heartbeat_fraction: float = 0.30,
        clock: Callable[[], float] | None = None,
    ):
        if retry_delay_seconds < 0:
            raise ValueError("retry delay cannot be negative")
        if not 0.1 <= heartbeat_fraction <= 0.8:
            raise ValueError("heartbeat fraction must be between 0.1 and 0.8")
        self.store = store
        self.profile = profile
        self.artifacts = artifacts
        self.retry_delay_seconds = retry_delay_seconds
        self.heartbeat_fraction = heartbeat_fraction
        self.clock = clock or time.time
        self._handlers: dict[str, StageHandler] = {}

    def register(self, stage: str, handler: StageHandler) -> None:
        if not stage or len(stage) > 128:
            raise ValueError("stage name is required")
        if stage.startswith(("commit.", "cvat.commit", "cvat.write")):
            raise ValueError("CVAT writes must use the isolated human-approved commit service")
        if stage in self._handlers:
            raise ValueError(f"duplicate stage handler {stage!r}")
        self._handlers[stage] = handler

    def enqueue(self, request: StageJobRequest) -> str:
        if request.required_capabilities.intersection({"cvat.write", "cvat.delete"}):
            raise ValueError("inference workers cannot enqueue CVAT mutation stages")
        return self.store.enqueue(request)

    def run_once(self, *, job_id: str | None = None, now: float | None = None) -> bool:
        """Claim and execute one stage. Returns False when no compatible work exists."""
        current_time = self.clock() if now is None else float(now)
        lease = self.store.claim(
            self.profile.worker_id,
            self.profile.capabilities,
            lease_seconds=self.profile.lease_seconds,
            job_id=job_id,
            now=current_time,
        )
        if lease is None:
            return False

        if lease.required_capabilities.intersection({"cvat.write", "cvat.delete"}):
            self.store.fail(
                lease,
                "WRITE_STAGE_FORBIDDEN",
                "inference worker cannot execute CVAT mutations",
                now=current_time,
            )
            return True

        handler = self._handlers.get(lease.stage)
        if handler is None:
            self.store.fail(
                lease,
                "UNKNOWN_STAGE",
                f"no handler registered for stage {lease.stage}",
                now=current_time,
            )
            return True

        heartbeat_stop = Event()
        heartbeat_lost = Event()
        holder_lock = Lock()
        holder = {"lease": lease}
        heartbeat_interval = max(0.5, self.profile.lease_seconds * self.heartbeat_fraction)

        def heartbeat_once() -> StageLease:
            with holder_lock:
                current_lease = holder["lease"]
            renewed = self.store.heartbeat(
                current_lease,
                lease_seconds=self.profile.lease_seconds,
                now=self.clock(),
            )
            with holder_lock:
                holder["lease"] = renewed
            return renewed

        def heartbeat_loop() -> None:
            while not heartbeat_stop.wait(heartbeat_interval):
                try:
                    heartbeat_once()
                except Exception:
                    heartbeat_lost.set()
                    heartbeat_stop.set()
                    return

        thread = Thread(
            target=heartbeat_loop,
            name=f"stage-heartbeat-{lease.job_id[:8]}",
            daemon=True,
        )
        thread.start()
        started = time.monotonic()
        try:
            with hard_deadline(self.profile.stage_timeout_seconds):
                output = handler(StageContext(lease=lease, artifacts=self.artifacts, heartbeat=heartbeat_once))
            if not isinstance(output, Mapping):
                raise TypeError("stage handler must return a JSON-compatible mapping")
            if time.monotonic() - started > self.profile.stage_timeout_seconds:
                raise RetryableStageError("STAGE_TIMEOUT", "stage exceeded its wall-time budget")
            heartbeat_stop.set()
            thread.join(timeout=2.0)
            if heartbeat_lost.is_set():
                raise LeaseLost("stage lease was lost while the handler was running")
            encoded = json.dumps(
                dict(output),
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=False,
                allow_nan=False,
            )
            digest = sha256(encoded.encode("utf-8")).hexdigest()
            with holder_lock:
                current_lease = holder["lease"]
            self.store.complete(current_lease, dict(output), digest, now=(self.clock() if now is None else current_time))
        except LeaseLost:
            heartbeat_stop.set()
            thread.join(timeout=2.0)
            raise
        except RetryableStageError as exc:
            heartbeat_stop.set()
            thread.join(timeout=2.0)
            if heartbeat_lost.is_set():
                raise LeaseLost("stage lease was lost before retry could be recorded") from None
            with holder_lock:
                current_lease = holder["lease"]
            base = current_time
            self.store.retry(
                current_lease,
                exc.code,
                str(exc),
                available_at=base + self.retry_delay_seconds,
                now=base,
            )
        except Exception as exc:
            heartbeat_stop.set()
            thread.join(timeout=2.0)
            if heartbeat_lost.is_set():
                raise LeaseLost("stage lease was lost before failure could be recorded") from None
            with holder_lock:
                current_lease = holder["lease"]
            self.store.fail(
                current_lease,
                "STAGE_EXCEPTION",
                type(exc).__name__,
                now=current_time,
            )
        finally:
            heartbeat_stop.set()
            thread.join(timeout=2.0)
        return True
