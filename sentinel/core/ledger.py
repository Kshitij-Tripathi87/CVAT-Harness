"""Append-only proposal ledger (SQLite, WAL).

Every proposal is staged before any CVAT write. A write intent is persisted
BEFORE the network call and resolved only by readback, so a crash leaves an
``unreconciled`` row instead of a silent double-write.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from sentinel.core.schemas import digest

SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    payload TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE TABLE IF NOT EXISTS proposals (
    object_id TEXT NOT NULL,
    session_id TEXT NOT NULL,
    frame_idx INTEGER NOT NULL,
    payload TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN
        ('staged', 'approved', 'written', 'unreconciled', 'reconciled', 'rolled_back', 'rejected', 'conflict')),
    server_shape_ids TEXT NOT NULL DEFAULT '[]',
    payload_digest TEXT,
    PRIMARY KEY (object_id, session_id)
);
CREATE INDEX IF NOT EXISTS idx_proposals_state ON proposals (state);
CREATE TABLE IF NOT EXISTS leases (
    task_id INTEGER PRIMARY KEY,
    session_id TEXT NOT NULL UNIQUE,
    worker_id TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    token TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS jobs (
    job_id TEXT NOT NULL PRIMARY KEY,
    session_id TEXT NOT NULL,
    task_id INTEGER NOT NULL,
    action TEXT NOT NULL,
    status TEXT NOT NULL
        CHECK (status IN ('running', 'clarification', 'prepared', 'verified',
                          'reconciliation', 'failed', 'cancelled')),
    step TEXT NOT NULL DEFAULT '',
    checkpoint TEXT,
    error TEXT,
    receipt TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE INDEX IF NOT EXISTS idx_jobs_session ON jobs (session_id);
CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs (status);
"""

# ``conflict``: the server copy no longer matches what was written (a human
# edited or deleted it), or an undo could not be verified. Both need a human.
WRITE_BLOCKING_STATES = ("unreconciled", "conflict")
_STATES = ("staged", "approved", "written", "unreconciled", "reconciled",
           "rolled_back", "rejected", "conflict")


class Ledger:
    def __init__(self, path: str | Path):
        self.path = str(path)
        self.db = sqlite3.connect(self.path, isolation_level=None)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.executescript(SCHEMA)

    def close(self) -> None:
        self.db.close()

    # -- events -----------------------------------------------------------
    def record(self, session_id: str, kind: str, payload: dict) -> None:
        self.db.execute(
            "INSERT INTO events (session_id, kind, payload) VALUES (?, ?, ?)",
            (session_id, kind, json.dumps(payload, sort_keys=True)),
        )

    def events(self, session_id: str) -> list[dict]:
        rows = self.db.execute(
            "SELECT kind, payload FROM events WHERE session_id = ? ORDER BY seq", (session_id,)
        ).fetchall()
        return [{"kind": k, "payload": json.loads(p)} for k, p in rows]

    # -- proposals --------------------------------------------------------
    def stage(self, session_id: str, proposal: dict) -> None:
        self.db.execute(
            "INSERT INTO proposals (object_id, session_id, frame_idx, payload, state) "
            "VALUES (?, ?, ?, ?, 'staged')",
            (proposal["object_id"], session_id, proposal["frame_idx"], json.dumps(proposal, sort_keys=True)),
        )

    def set_state(
        self, object_id: str, session_id: str, state: str, server_shape_ids: list[int] | None = None
    ) -> None:
        if state not in _STATES:
            raise ValueError(f"bad state {state}")
        cur = self.db.execute(
            "UPDATE proposals SET state = ?, server_shape_ids = COALESCE(?, server_shape_ids) "
            "WHERE object_id = ? AND session_id = ?",
            (state, json.dumps(server_shape_ids) if server_shape_ids is not None else None, object_id, session_id),
        )
        if cur.rowcount != 1:
            raise KeyError(f"no proposal {object_id} in session {session_id}")

    # -- approval bound to content ---------------------------------------
    def approve(self, object_id: str, session_id: str) -> str:
        """Approve the exact staged content and return its digest.

        The digest covers everything the proposal would write (label, geometry,
        frame, attributes), so changing any of it after approval changes the
        digest and invalidates the approval.
        """
        row = self.db.execute(
            "SELECT payload, state FROM proposals WHERE object_id = ? AND session_id = ?",
            (object_id, session_id),
        ).fetchone()
        if row is None:
            raise KeyError(f"no proposal {object_id} in session {session_id}")
        payload, state = row
        if state != "staged":
            raise ValueError(f"proposal {object_id} is {state}, not staged")
        payload_digest = digest(json.loads(payload))
        self.db.execute(
            "UPDATE proposals SET state = 'approved', payload_digest = ? "
            "WHERE object_id = ? AND session_id = ?",
            (payload_digest, object_id, session_id),
        )
        return payload_digest

    def approval(self, object_id: str, session_id: str) -> dict | None:
        """The approved payload digest, or None if this proposal is not approved."""
        row = self.db.execute(
            "SELECT payload_digest FROM proposals WHERE object_id = ? AND session_id = ? AND state = 'approved'",
            (object_id, session_id),
        ).fetchone()
        return {"payload_digest": row[0]} if row else None

    def rows(self, session_id: str, state: str | None = None) -> list[dict]:
        sql = "SELECT payload, state, server_shape_ids FROM proposals WHERE session_id = ?"
        args: list = [session_id]
        if state:
            sql += " AND state = ?"
            args.append(state)
        out = []
        for payload, st, ids in self.db.execute(sql + " ORDER BY frame_idx, object_id", args):
            out.append({"proposal": json.loads(payload), "state": st, "server_shape_ids": json.loads(ids)})
        return out

    def can_write(self, session_id: str) -> bool:
        (count,) = self.db.execute(
            f"SELECT COUNT(*) FROM proposals WHERE session_id = ? AND state IN ({','.join('?' * len(WRITE_BLOCKING_STATES))})",
            (session_id, *WRITE_BLOCKING_STATES),
        ).fetchone()
        return count == 0

    def undo_eligible(self, session_id: str) -> list[dict]:
        """Written proposals with their ids and recorded payload digest."""
        rows = self.db.execute(
            "SELECT object_id, server_shape_ids, payload_digest, payload FROM proposals "
            "WHERE session_id = ? AND state IN ('written', 'reconciled') ORDER BY frame_idx, object_id",
            (session_id,),
        ).fetchall()
        return [
            {"object_id": oid, "server_shape_ids": json.loads(raw), "payload_digest": pd,
             "proposal": json.loads(payload)}
            for oid, raw, pd, payload in rows
        ]

    # -- worker leases with fencing --------------------------------------
    # A lease is a capability, not a lock: it has an expiry and a fresh
    # fencing token on every grant. A stalled worker's lease expires and
    # another worker resumes; the old worker's token is then rejected, so it
    # can no longer publish a result. All times are UTC ISO strings.
    def acquire_lease(
        self, task_id: int, session_id: str, worker_id: str, ttl_seconds: int = 300,
        now: str | None = None,
    ) -> str | None:
        """Take or renew a lease. Returns the fencing token, or None if held elsewhere."""
        import uuid
        from datetime import datetime, timedelta, timezone

        now_dt = datetime.fromisoformat(now) if now else datetime.now(timezone.utc)
        stamp = now_dt.isoformat()
        expires = (now_dt + timedelta(seconds=ttl_seconds)).isoformat()
        token = uuid.uuid4().hex
        row = self.db.execute(
            "SELECT worker_id, expires_at FROM leases WHERE task_id = ? AND session_id = ?",
            (task_id, session_id),
        ).fetchone()
        if row is None:
            try:
                self.db.execute(
                    "INSERT INTO leases (task_id, session_id, worker_id, expires_at, token) "
                    "VALUES (?,?,?,?,?)",
                    (task_id, session_id, worker_id, expires, token),
                )
            except sqlite3.IntegrityError:  # task leased to a different session
                return None
            return token
        holder, holder_expires = row
        if holder != worker_id and holder_expires > stamp:  # live lease, someone else
            return None
        # Expired (or ours): renew with a NEW token, which fences the old holder.
        self.db.execute(
            "UPDATE leases SET worker_id = ?, expires_at = ?, token = ? "
            "WHERE task_id = ? AND session_id = ?",
            (worker_id, expires, token, task_id, session_id),
        )
        return token

    def lease_valid(self, task_id: int, session_id: str, token: str, now: str | None = None) -> bool:
        from datetime import datetime, timezone

        stamp = now or datetime.now(timezone.utc).isoformat()
        row = self.db.execute(
            "SELECT token, expires_at FROM leases WHERE task_id = ? AND session_id = ?",
            (task_id, session_id),
        ).fetchone()
        return row is not None and row[0] == token and row[1] > stamp

    def release_lease(self, task_id: int, session_id: str, token: str | None = None) -> bool:
        """Release only if the caller still holds the current fencing token."""
        if token is None:
            cur = self.db.execute("DELETE FROM leases WHERE task_id = ? AND session_id = ?",
                                  (task_id, session_id))
        else:
            cur = self.db.execute(
                "DELETE FROM leases WHERE task_id = ? AND session_id = ? AND token = ?",
                (task_id, session_id, token),
            )
        return cur.rowcount == 1

    # -- durable jobs -----------------------------------------------------
    # Statuses match docs/agent-operating-design.md, so the user-facing
    # status always has a stored record behind it (checkpoint, receipt, ...).
    _TRANSITIONS = {
        "running": {"prepared", "clarification", "reconciliation", "failed", "cancelled"},
        "prepared": {"verified", "reconciliation", "failed", "cancelled"},
        "clarification": {"running", "cancelled", "failed"},
        "reconciliation": {"verified", "failed"},
        "verified": set(),
        "failed": set(),
        "cancelled": set(),
    }

    def start_job(self, job_id: str, session_id: str, task_id: int, action: str) -> None:
        self.db.execute(
            "INSERT INTO jobs (job_id, session_id, task_id, action, status) "
            "VALUES (?,?,?,?,'running')",
            (job_id, session_id, task_id, action),
        )

    def job(self, job_id: str) -> dict | None:
        row = self.db.execute(
            "SELECT job_id, session_id, task_id, action, status, step, checkpoint, error, receipt "
            "FROM jobs WHERE job_id = ?",
            (job_id,),
        ).fetchone()
        if row is None:
            return None
        keys = ("job_id", "session_id", "task_id", "action", "status", "step",
                "checkpoint", "error", "receipt")
        return {k: (json.loads(v) if k in ("checkpoint", "receipt") and v else v)
                for k, v in zip(keys, row)}

    def update_job(self, job_id: str, status: str | None = None, step: str | None = None,
                   checkpoint: dict | None = None, error: str | None = None,
                   receipt: dict | None = None) -> None:
        """Advance a job. Illegal transitions are rejected, never silently applied."""
        current = self.job(job_id)
        if current is None:
            raise KeyError(job_id)
        if status is not None and status != current["status"]:
            if status not in self._TRANSITIONS[current["status"]]:
                raise ValueError(f"job {job_id}: {current['status']} -> {status} not allowed")
        self.db.execute(
            "UPDATE jobs SET status = COALESCE(?, status), step = COALESCE(?, step), "
            "checkpoint = COALESCE(?, checkpoint), error = COALESCE(?, error), "
            "receipt = COALESCE(?, receipt), updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') "
            "WHERE job_id = ?",
            (status, step, json.dumps(checkpoint) if checkpoint is not None else None,
             error, json.dumps(receipt) if receipt is not None else None, job_id),
        )