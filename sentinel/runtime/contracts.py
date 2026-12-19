"""Portable contracts for durable, idempotent Harness stage workers."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Protocol


@dataclass(frozen=True)
class StageJobRequest:
    """Immutable request for one independently recoverable stage."""

    idempotency_key: str
    organization_id: str
    project_id: str
    run_id: str
    stage: str
    payload: Mapping[str, Any]
    required_capabilities: frozenset[str] = frozenset({"cpu"})
    priority: int = 0
    max_attempts: int = 3

    def __post_init__(self) -> None:
        for name in ("idempotency_key", "organization_id", "project_id", "run_id", "stage"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip() or len(value) > 128:
                raise ValueError(f"{name} must be a non-empty string of at most 128 characters")
        if not 1 <= self.max_attempts <= 20:
            raise ValueError("max_attempts must be between 1 and 20")
        if not -1000 <= self.priority <= 1000:
            raise ValueError("priority must be between -1000 and 1000")
        if not self.required_capabilities:
            raise ValueError("at least one worker capability is required")


@dataclass(frozen=True)
class StageLease:
    job_id: str
    idempotency_key: str
    organization_id: str
    project_id: str
    run_id: str
    stage: str
    payload: dict[str, Any]
    required_capabilities: frozenset[str]
    attempt: int
    max_attempts: int
    worker_id: str
    fencing_token: int
    lease_expires_at: float


@dataclass(frozen=True)
class StageSnapshot:
    job_id: str
    state: str
    attempt: int
    max_attempts: int
    fencing_token: int
    organization_id: str = ""
    project_id: str = ""
    run_id: str = ""
    stage: str = ""
    available_at: float = 0.0
    output: dict[str, Any] | None = None
    output_sha256: str | None = None
    error_code: str | None = None
    error_message: str | None = None


@dataclass(frozen=True)
class ArtifactRef:
    uri: str
    sha256: str
    size_bytes: int
    media_type: str


class LeaseLost(RuntimeError):
    """A worker no longer owns the current fenced lease."""


class IdempotencyConflict(ValueError):
    """The same idempotency key was reused for a different stage input."""


class RetryableStageError(RuntimeError):
    """A stage failure known to be safe to retry from its durable checkpoint."""

    def __init__(self, code: str, message: str = ""):
        super().__init__(message or code)
        self.code = code


class StageStore(Protocol):
    """Atomic stage ledger; production implementations use PostgreSQL."""

    def enqueue(self, request: StageJobRequest, *, now: float | None = None) -> str: ...

    def claim(
        self,
        worker_id: str,
        capabilities: frozenset[str],
        *,
        lease_seconds: float,
        job_id: str | None = None,
        now: float | None = None,
    ) -> StageLease | None: ...

    def heartbeat(
        self,
        lease: StageLease,
        *,
        lease_seconds: float,
        now: float | None = None,
    ) -> StageLease: ...

    def complete(
        self,
        lease: StageLease,
        output: Mapping[str, Any],
        output_sha256: str,
        *,
        now: float | None = None,
    ) -> None: ...

    def retry(
        self,
        lease: StageLease,
        error_code: str,
        error_message: str,
        *,
        available_at: float,
        now: float | None = None,
    ) -> None: ...

    def fail(
        self,
        lease: StageLease,
        error_code: str,
        error_message: str,
        *,
        now: float | None = None,
    ) -> None: ...

    def get(self, job_id: str) -> StageSnapshot: ...


class ArtifactStore(Protocol):
    """Content-addressed storage; implementations are S3 or local object storage."""

    def put(self, payload: bytes, *, media_type: str, scope: Mapping[str, str] | None = None) -> ArtifactRef: ...

    def get(self, ref: ArtifactRef, *, scope: Mapping[str, str] | None = None) -> bytes: ...


@dataclass(frozen=True)
class WorkerProfile:
    worker_id: str
    capabilities: frozenset[str]
    max_concurrency: int = 1
    lease_seconds: float = 60.0
    stage_timeout_seconds: float = 900.0
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.worker_id or len(self.worker_id) > 128:
            raise ValueError("worker_id is required")
        if not self.capabilities:
            raise ValueError("worker must advertise at least one capability")
        if self.max_concurrency < 1:
            raise ValueError("max_concurrency must be positive")
        if self.lease_seconds <= 0 or self.stage_timeout_seconds <= 0:
            raise ValueError("worker time budgets must be positive")
