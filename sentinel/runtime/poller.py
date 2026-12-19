"""Queue-agnostic polling runner for local and on-prem StageStore deployments."""
from __future__ import annotations

import threading
import time

from sentinel.runtime.worker import StageWorker


class StagePoller:
    """Runs one stage at a time; the StageStore lease remains the source of truth."""

    def __init__(
        self,
        worker: StageWorker,
        *,
        poll_interval_seconds: float = 0.5,
        error_backoff_seconds: float = 2.0,
    ):
        if poll_interval_seconds < 0 or error_backoff_seconds <= 0:
            raise ValueError("invalid stage poller timing")
        self.worker = worker
        self.poll_interval_seconds = poll_interval_seconds
        self.error_backoff_seconds = error_backoff_seconds

    def run_once(self) -> bool:
        return self.worker.run_once()

    def run_forever(self, stop_event: threading.Event) -> None:
        while not stop_event.is_set():
            try:
                handled = self.run_once()
                if not handled and self.poll_interval_seconds:
                    stop_event.wait(self.poll_interval_seconds)
            except Exception:
                # The supervisor logs only exception types; job payloads and credentials stay private.
                stop_event.wait(self.error_backoff_seconds)
