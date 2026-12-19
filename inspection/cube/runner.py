"""Server-owned inspection runs on the durable ledger.

The browser submits once and polls. The runner owns the work: it holds a fenced
lease, commits every frame outcome to the ledger before advancing, and checks
its lease before each commit, so a superseded worker stops instead of
double-writing. A restart resumes from the checkpoint; committed frames are
skipped by index (idempotent).

Nothing here writes to CVAT: results are proposals for human review.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from hashlib import sha256
import json
import threading
from typing import Callable

from sentinel.core.ledger import Ledger


def submission_key(job_key: str, seed: list[int], command: str, model: str) -> tuple[str, str]:
    """(request_key, request_hash): the same content always maps to the same run."""
    content = json.dumps({"job": job_key, "seed": seed, "command": command, "model": model},
                         sort_keys=True)
    return sha256(f"{job_key}:{command}".encode()).hexdigest()[:40], sha256(content.encode()).hexdigest()


@dataclass
class RunStatus:
    run_id: str
    status: str
    processed: int = 0
    total: int = 0
    review: int = 0
    unresolved: list[int] = field(default_factory=list)
    boxes: list[dict] = field(default_factory=list)  # per processed frame, in order
    error: str = ""

    @property
    def done(self) -> bool:
        return self.status in ("prepared", "failed", "cancelled")


class InspectionRunner:
    """Executes a submitted run in a background thread."""

    def __init__(self, ledger: Ledger, step: Callable[[int], dict], total: int,
                 task_id: int, worker_id: str):
        self.ledger = ledger
        self.step = step          # frame index -> {"box": ..., "state": ...} (never touches CVAT)
        self.total = total
        self.task_id = task_id
        self.worker_id = worker_id
        self._threads: dict[str, threading.Thread] = {}
        self._lock = threading.Lock()

    # -- submission -------------------------------------------------------
    def submit(self, session_id: str, job_key: str, seed: list[int], command: str,
               model: str) -> tuple[str, bool]:
        key, content = submission_key(job_key, seed, command, model)
        run_id = sha256(f"{session_id}:{key}".encode()).hexdigest()[:32]
        job, created = self.ledger.submit_job(run_id, session_id, self.task_id,
                                             f"inspect:{job_key}", key, content)
        return job["job_id"], created

    def start(self, run_id: str) -> None:
        with self._lock:
            if run_id in self._threads and self._threads[run_id].is_alive():
                return
            t = threading.Thread(target=self._run, args=(run_id,), daemon=True)
            self._threads[run_id] = t
            t.start()

    def join(self, run_id: str, timeout: float | None = None) -> None:
        t = self._threads.get(run_id)
        if t:
            t.join(timeout)

    def resume_unfinished(self) -> list[str]:
        """Restart runs left in ``running`` by a previous process (server-owned)."""
        rows = self.ledger.db.execute(
            "SELECT job_id FROM jobs WHERE status = 'running' ORDER BY created_at"
        ).fetchall()
        resumed = [row[0] for row in rows]
        for run_id in resumed:
            self.start(run_id)
        return resumed

    def drain(self, timeout: float = 10.0) -> None:
        """Shutdown: wait briefly for in-flight runs; leases keep the rest resumable."""
        for run_id in list(self._threads):
            self.join(run_id, timeout=timeout)

    # -- execution --------------------------------------------------------
    def _run(self, run_id: str) -> None:
        job = self.ledger.job(run_id)
        session = job["session_id"]
        token = self.ledger.acquire_lease(self.task_id, session, self.worker_id, ttl_seconds=120)
        if token is None:
            self.ledger.update_job(run_id, error="task is leased by another worker")
            return
        start = (job.get("checkpoint") or {}).get("next", 0)
        try:
            for index in range(start, self.total):
                if not self.ledger.lease_valid(self.task_id, session, token):
                    self.ledger.record(session, "run.fenced", {"run_id": run_id, "at": index})
                    return
                current = self.ledger.job(run_id)
                if current["status"] == "cancel_requested":
                    self.ledger.acknowledge_cancel(run_id, "cancelled")
                    return
                result = self.step(index)
                with self.ledger.atomic():  # commit the frame and its checkpoint together
                    self.ledger.record(session, "frame.done",
                                       {"run_id": run_id, "index": index, **result})
                    self.ledger.update_job(run_id, checkpoint={"next": index + 1})
            self.ledger.update_job(run_id, status="prepared")
        except Exception as exc:  # durable failure detail, never a silent stop
            self.ledger.update_job(run_id, status="failed", error=f"{type(exc).__name__}: {exc}")
        finally:
            self.ledger.release_lease(self.task_id, session, token)

    # -- status -----------------------------------------------------------
    def status(self, run_id: str) -> RunStatus:
        job = self.ledger.job(run_id)
        if job is None:
            raise KeyError(run_id)
        frames = [e for e in self.ledger.events(job["session_id"])
                  if e["kind"] == "frame.done" and e["payload"].get("run_id") == run_id]
        frames.sort(key=lambda e: e["payload"]["index"])
        review = sum(1 for e in frames if e["payload"].get("state") == "review_required")
        unresolved = sorted(e["payload"]["index"] for e in frames
                            if e["payload"].get("state") != "suggestion")
        boxes = [{"index": e["payload"]["index"], "box": e["payload"].get("box"),
                  "state": e["payload"].get("state")} for e in frames]
        return RunStatus(run_id=run_id, status=job["status"], processed=len(frames),
                         total=self.total, review=review, unresolved=unresolved, boxes=boxes,
                         error=job.get("error") or "")

    def cancel(self, run_id: str, reason: str = "operator stopped") -> None:
        self.ledger.request_cancel(run_id, reason)