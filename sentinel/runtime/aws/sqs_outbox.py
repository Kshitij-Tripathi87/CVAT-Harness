"""Transactional-outbox publisher to AWS SQS standard queues.

The Postgres ledger remains authoritative. SQS messages are at-least-once
wake-up notifications; consumers must claim a job with the Postgres fencing
protocol rather than trusting a message as an execution lease.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
import time
from typing import Any, Mapping
import uuid


@dataclass(frozen=True)
class OutboxPublishReport:
    published: int
    deferred: int
    failed: int


class SqsOutboxDispatcher:
    """Publish pending Postgres outbox entries to per-capability SQS queues."""

    def __init__(
        self,
        connection_factory,
        sqs_client,
        queue_urls: Mapping[str, str],
        *,
        base_backoff_seconds: float = 2.0,
        max_backoff_seconds: float = 300.0,
    ):
        if not queue_urls or any(not key or not value for key, value in queue_urls.items()):
            raise ValueError("queue_urls must map queue names to non-empty SQS URLs")
        if base_backoff_seconds <= 0 or max_backoff_seconds < base_backoff_seconds:
            raise ValueError("invalid outbox retry backoff")
        self.connection_factory = connection_factory
        self.sqs = sqs_client
        self.queue_urls = dict(queue_urls)
        self.base_backoff_seconds = base_backoff_seconds
        self.max_backoff_seconds = max_backoff_seconds

    def publish_batch(
        self,
        *,
        max_messages: int = 10,
        now: float | None = None,
    ) -> OutboxPublishReport:
        if not 1 <= max_messages <= 10:
            raise ValueError("SQS SendMessageBatch supports at most 10 entries")
        current = time.time() if now is None else float(now)
        published = deferred = failed = 0
        with self.connection_factory() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT outbox_id,job_id,queue_name,payload_json,publish_attempts
                    FROM harness_outbox
                    WHERE published_at IS NULL AND available_at<=%s
                    ORDER BY created_at ASC
                    LIMIT %s
                    FOR UPDATE SKIP LOCKED
                    """,
                    (current, max_messages),
                )
                rows = cursor.fetchall()
                for outbox_id,job_id,queue_name,payload,attempts in rows:
                    queue_url = self.queue_urls.get(str(queue_name))
                    if not queue_url:
                        # Configuration errors are visible and remain retryable after operator repair.
                        cursor.execute(
                            """
                            UPDATE harness_outbox
                            SET publish_attempts=publish_attempts+1,
                                available_at=%s,
                                last_error_code='QUEUE_URL_NOT_CONFIGURED'
                            WHERE outbox_id=%s
                            """,
                            (current + self.max_backoff_seconds, outbox_id),
                        )
                        failed += 1
                        continue
                    try:
                        body = payload if isinstance(payload, dict) else json.loads(payload)
                        self.sqs.send_message(
                            QueueUrl=queue_url,
                            MessageBody=json.dumps(
                                body,
                                sort_keys=True,
                                separators=(",", ":"),
                                ensure_ascii=False,
                                allow_nan=False,
                            ),
                            MessageAttributes={
                                "outbox_id": {
                                    "DataType": "String",
                                    "StringValue": str(outbox_id),
                                },
                                "job_id": {
                                    "DataType": "String",
                                    "StringValue": str(job_id),
                                },
                            },
                        )
                        cursor.execute(
                            """
                            UPDATE harness_outbox
                            SET published_at=%s,publish_attempts=publish_attempts+1,
                                last_error_code=NULL
                            WHERE outbox_id=%s
                            """,
                            (current, outbox_id),
                        )
                        published += 1
                    except Exception as exc:
                        next_attempt = int(attempts) + 1
                        delay = min(
                            self.max_backoff_seconds,
                            self.base_backoff_seconds * (2 ** min(next_attempt - 1, 12)),
                        )
                        cursor.execute(
                            """
                            UPDATE harness_outbox
                            SET publish_attempts=publish_attempts+1,
                                available_at=%s,last_error_code=%s
                            WHERE outbox_id=%s
                            """,
                            (current + delay, type(exc).__name__[:64], outbox_id),
                        )
                        deferred += 1
        return OutboxPublishReport(published=published, deferred=deferred, failed=failed)


def outbox_message_id() -> str:
    """Helper for test harnesses and manually staged outbox rows."""
    return uuid.uuid4().hex
