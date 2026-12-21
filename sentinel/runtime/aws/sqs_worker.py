"""SQS wake-up consumer for the portable database-leased StageWorker.

SQS messages never grant authority. The consumer validates the message against
the authoritative PostgreSQL stage row and then asks StageWorker to claim that
exact job under a database fencing token.
"""
from __future__ import annotations

import json
import threading
import time
from typing import Any

from sentinel.runtime.worker import StageWorker


class SqsWorkerError(RuntimeError):
    """SQS message or queue configuration is invalid."""


class SqsStageConsumer:
    """Consumes one CPU or GPU SQS queue and dispatches exact job IDs.

    SQS visibility is renewed while StageWorker renews its database lease.
    The database lease must be shorter than the SQS visibility timeout so a
    dead worker can be recovered without waiting for an unnecessarily long
    message timeout. Messages remain unacknowledged when a stage is retry_wait.
    """

    TERMINAL = frozenset({"succeeded", "failed", "cancelled", "quarantined"})

    def __init__(
        self,
        worker: StageWorker,
        sqs_client: Any,
        queue_url: str,
        *,
        visibility_timeout: int = 180,
        wait_time_seconds: int = 20,
        empty_poll_sleep: float = 0.5,
    ):
        if not queue_url:
            raise ValueError("an explicit SQS queue URL is required")
        if not 30 <= visibility_timeout <= 43200:
            raise ValueError("SQS visibility timeout must be 30–43200 seconds")
        if not 0 <= wait_time_seconds <= 20:
            raise ValueError("SQS long-poll wait must be 0–20 seconds")
        if visibility_timeout <= worker.profile.lease_seconds:
            raise ValueError("SQS visibility timeout must exceed the database stage lease")
        if empty_poll_sleep < 0:
            raise ValueError("empty poll sleep cannot be negative")
        self.worker = worker
        self.sqs = sqs_client
        self.queue_url = queue_url
        self.visibility_timeout = visibility_timeout
        self.wait_time_seconds = wait_time_seconds
        self.empty_poll_sleep = empty_poll_sleep

    @staticmethod
    def _parse_message(body: str) -> dict[str, Any]:
        if not isinstance(body, str) or len(body.encode("utf-8")) > 64_000:
            raise SqsWorkerError("SQS wake-up message exceeds the 64 KB limit")
        try:
            payload = json.loads(body)
        except (TypeError, ValueError):
            raise SqsWorkerError("SQS wake-up message is not valid JSON") from None
        if not isinstance(payload, dict):
            raise SqsWorkerError("SQS wake-up message must be a JSON object")
        required = {
            "job_id", "organization_id", "project_id", "run_id", "stage", "queue_name"
        }
        if not required.issubset(payload):
            raise SqsWorkerError("SQS wake-up message omitted required identity fields")
        if any(not isinstance(payload[key], str) or not payload[key] for key in required):
            raise SqsWorkerError("SQS wake-up identity fields must be non-empty strings")
        return payload

    def _renew_visibility(
        self,
        receipt_handle: str,
        stop: threading.Event,
        errors: list[str],
    ) -> None:
        interval = max(5.0, self.visibility_timeout / 3.0)
        while not stop.wait(interval):
            try:
                self.sqs.change_message_visibility(
                    QueueUrl=self.queue_url,
                    ReceiptHandle=receipt_handle,
                    VisibilityTimeout=self.visibility_timeout,
                )
            except Exception as exc:
                errors.append(type(exc).__name__)
                return

    def _delete(self, receipt_handle: str) -> None:
        self.sqs.delete_message(
            QueueUrl=self.queue_url,
            ReceiptHandle=receipt_handle,
        )

    def _defer(self, receipt_handle: str, delay_seconds: float) -> None:
        delay = max(1, min(43200, int(delay_seconds)))
        self.sqs.change_message_visibility(
            QueueUrl=self.queue_url,
            ReceiptHandle=receipt_handle,
            VisibilityTimeout=delay,
        )

    def handle_message(self, message: dict[str, Any]) -> str:
        """Validate and dispatch a single SQS message; returns a disposition."""
        receipt = message.get("ReceiptHandle")
        if not isinstance(receipt, str) or not receipt:
            raise SqsWorkerError("SQS message has no receipt handle")
        payload = self._parse_message(message.get("Body", ""))
        if payload["queue_name"] not in ("cpu", "gpu"):
            raise SqsWorkerError("SQS message contains an unsupported worker queue name")

        try:
            snapshot = self.worker.store.get(payload["job_id"])
        except KeyError:
            # A wake-up for an unknown/deleted job has no authority and is discarded.
            self._delete(receipt)
            return "discarded_unknown_job"

        identity = (
            snapshot.organization_id,
            snapshot.project_id,
            snapshot.run_id,
            snapshot.stage,
        )
        expected = (
            payload["organization_id"],
            payload["project_id"],
            payload["run_id"],
            payload["stage"],
        )
        if identity != expected:
            self._delete(receipt)
            return "discarded_identity_mismatch"

        if snapshot.state in self.TERMINAL:
            self._delete(receipt)
            return "already_terminal"

        stop = threading.Event()
        heartbeat_errors: list[str] = []
        heartbeat = threading.Thread(
            target=self._renew_visibility,
            args=(receipt, stop, heartbeat_errors),
            name=f"sqs-visibility-{payload['job_id'][:8]}",
            daemon=True,
        )
        heartbeat.start()
        try:
            self.worker.run_once(job_id=payload["job_id"])
        except Exception:
            # A lost DB lease or worker error must not acknowledge the only wake-up.
            self._defer(receipt, min(30, self.visibility_timeout))
            return "deferred_worker_error"
        finally:
            stop.set()
            heartbeat.join(timeout=2.0)

        # Read the authoritative state after the StageWorker transaction commits.
        latest = self.worker.store.get(payload["job_id"])
        if latest.state in self.TERMINAL:
            self._delete(receipt)
            return "completed_or_failed"
        if latest.state == "running":
            # Another worker owns the active DB lease; its checkpoint/commit is authoritative.
            self._delete(receipt)
            return "owned_by_another_worker"
        if latest.state == "retry_wait":
            self._defer(receipt, max(1, latest.available_at - time.time()))
            return "retry_wait"
        if heartbeat_errors:
            self._defer(receipt, min(30, self.visibility_timeout))
            return "visibility_renewal_failed"
        # Queued but not claimed usually means worker capability/queue mismatch.
        self._defer(receipt, min(60, self.visibility_timeout))
        return "not_claimed"

    def run_once(self) -> int:
        """Poll one message batch and return the number of handled messages."""
        response = self.sqs.receive_message(
            QueueUrl=self.queue_url,
            MaxNumberOfMessages=1,
            WaitTimeSeconds=self.wait_time_seconds,
            VisibilityTimeout=self.visibility_timeout,
            MessageAttributeNames=["All"],
            AttributeNames=["ApproximateReceiveCount"],
        )
        messages = response.get("Messages", [])
        for message in messages:
            self.handle_message(message)
        return len(messages)

    def run_forever(self, stop_event: threading.Event) -> None:
        """Long-poll until the process supervisor requests a graceful shutdown."""
        while not stop_event.is_set():
            count = self.run_once()
            if count == 0 and self.empty_poll_sleep:
                stop_event.wait(self.empty_poll_sleep)
