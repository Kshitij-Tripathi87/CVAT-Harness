"""Append-only proposal ledger (SQLite, WAL).

Every proposal is staged before any CVAT write. A write intent is persisted
BEFORE the network call and resolved only by readback, so a crash leaves an
``unreconciled`` row instead of a silent double-write.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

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
        ('staged', 'approved', 'written', 'unreconciled', 'reconciled', 'rolled_back', 'rejected')),
    server_shape_ids TEXT NOT NULL DEFAULT '[]',
    PRIMARY KEY (object_id, session_id)
);
CREATE INDEX IF NOT EXISTS idx_proposals_state ON proposals (state);
CREATE TABLE IF NOT EXISTS leases (
    task_id INTEGER PRIMARY KEY,
    session_id TEXT NOT NULL UNIQUE
);
"""

WRITE_BLOCKING_STATES = ("unreconciled",)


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
        allowed = {"staged", "approved", "written", "unreconciled", "reconciled", "rolled_back", "rejected"}
        if state not in allowed:
            raise ValueError(f"bad state {state}")
        cur = self.db.execute(
            "UPDATE proposals SET state = ?, server_shape_ids = COALESCE(?, server_shape_ids) "
            "WHERE object_id = ? AND session_id = ?",
            (state, json.dumps(server_shape_ids) if server_shape_ids is not None else None, object_id, session_id),
        )
        if cur.rowcount != 1:
            raise KeyError(f"no proposal {object_id} in session {session_id}")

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

    def rollback(self, session_id: str) -> list[int]:
        """Mark written proposals rolled back and return the server ids to delete."""
        ids: list[int] = []
        rows = self.db.execute(
            "SELECT object_id, server_shape_ids FROM proposals "
            "WHERE session_id = ? AND state IN ('written', 'reconciled')",
            (session_id,),
        ).fetchall()
        for object_id, raw in rows:
            ids.extend(json.loads(raw))
            self.set_state(object_id, session_id, "rolled_back")
        return sorted(ids)

    # -- task lease (single writer) ---------------------------------------
    def acquire_lease(self, task_id: int, session_id: str) -> bool:
        try:
            self.db.execute("INSERT INTO leases (task_id, session_id) VALUES (?, ?)", (task_id, session_id))
            return True
        except sqlite3.IntegrityError:
            return False

    def release_lease(self, task_id: int, session_id: str) -> None:
        self.db.execute("DELETE FROM leases WHERE task_id = ? AND session_id = ?", (task_id, session_id))