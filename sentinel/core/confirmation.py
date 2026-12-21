"""Durable, scoped two-channel review and mutation journal.

Only an authenticated human-facing controller may call the confirmation
methods. They are deliberately not registered as agent tools. This module
does not authenticate a microphone or HUD; the transport must establish
the principal and source of each event before invoking it.
"""
from __future__ import annotations

import json
import secrets
import time
from contextlib import contextmanager
from dataclasses import dataclass

from sentinel.core.ledger import Ledger
from sentinel.core.schemas import digest


@dataclass(frozen=True)
class Principal:
    actor_id: str
    device_session_id: str

    def __post_init__(self):
        for value in (self.actor_id, self.device_session_id):
            if not isinstance(value, str) or not value.strip() or len(value) > 128:
                raise ValueError("authenticated actor and device session are required")


@dataclass(frozen=True)
class Review:
    review_id: str
    confirmation_digest: str
    challenge: str
    revision: str
    expires_at: float
    operation: str
    payload: tuple[dict, ...]


class ReviewError(ValueError):
    pass


class MutationJournal:
    """SQLite write transactions fence all sessions sharing a target.

    In-flight is durable before dispatch; after a crash it remains blocked.
    No automatic retry or generic clear operation exists.
    """

    def __init__(self, ledger: Ledger):
        self.ledger = ledger
        ledger.db.executescript("""
        CREATE TABLE IF NOT EXISTS mutation_reviews (
            review_id TEXT PRIMARY KEY, scope TEXT NOT NULL,
            session_id TEXT NOT NULL, actor TEXT NOT NULL, device TEXT NOT NULL,
            operation TEXT NOT NULL, payload TEXT NOT NULL,
            revision TEXT NOT NULL, challenge TEXT NOT NULL,
            confirmation_digest TEXT NOT NULL, expires_at REAL NOT NULL,
            state TEXT NOT NULL CHECK(state IN
                ('pending','spoken','ready','in_flight','completed','uncertain','conflict','invalid'))
        );
        CREATE INDEX IF NOT EXISTS mutation_scope_state ON mutation_reviews(scope,state);
        CREATE TABLE IF NOT EXISTS mutation_receipts (
            scope TEXT NOT NULL, session_id TEXT NOT NULL, object_id TEXT NOT NULL,
            shape_id INTEGER NOT NULL, shape TEXT NOT NULL,
            PRIMARY KEY(scope,session_id,object_id)
        );
        """)

    @contextmanager
    def _transaction(self):
        db = self.ledger.db
        db.execute("BEGIN IMMEDIATE")
        try:
            yield db
            db.execute("COMMIT")
        except BaseException:
            db.execute("ROLLBACK")
            raise

    def _row(self, db, review_id, scope, session, principal):
        cur = db.execute(
            "SELECT * FROM mutation_reviews WHERE review_id=? AND scope=? AND session_id=? AND actor=? AND device=?",
            (review_id, scope, session, principal.actor_id, principal.device_session_id),
        )
        row = cur.fetchone()
        if row is None:
            raise ReviewError("no live approval for this authenticated scope")
        return dict(zip((c[0] for c in cur.description), row))

    @staticmethod
    def _blocked(db, scope, session):
        return bool(db.execute(
            "SELECT 1 FROM mutation_reviews WHERE scope=? AND state IN ('in_flight','uncertain','conflict') LIMIT 1",
            (scope,),
        ).fetchone() or db.execute(
            "SELECT 1 FROM proposals WHERE session_id=? AND state IN ('unreconciled','conflict','written') LIMIT 1",
            (session,),
        ).fetchone())

    def blocked(self, scope, session):
        return self._blocked(self.ledger.db, scope, session)

    def create(self, scope, session, principal, operation, payload, revision, ttl_seconds):
        if operation not in ("create", "undo") or not payload or not 0 < ttl_seconds <= 900:
            raise ReviewError("review needs a bounded nonempty operation")
        review_id = secrets.token_hex(24)
        challenge = f"{secrets.randbelow(1000000):06d}"
        expires = time.time() + ttl_seconds
        binding = digest({"id": review_id, "scope": scope, "session": session,
                          "actor": principal.actor_id, "device": principal.device_session_id,
                          "operation": operation, "payload": payload, "revision": revision,
                          "challenge": challenge, "expires_at": expires})
        with self._transaction() as db:
            if self._blocked(db, scope, session):
                raise ReviewError("unreconciled mutation pending; reconcile first")
            db.execute(
                """INSERT INTO mutation_reviews VALUES (?,?,?,?,?,?,?,?,?,?,?, 'pending')""",
                (review_id, scope, session, principal.actor_id, principal.device_session_id,
                 operation, json.dumps(payload, sort_keys=True), revision, challenge, binding, expires),
            )
            self.ledger.record(session, "review.created", {"id": review_id, "operation": operation, "digest": binding})
        # Round-trip the immutable persisted payload; callers cannot mutate DB state.
        return Review(review_id, binding, challenge, revision, expires, operation,
                      tuple(json.loads(json.dumps(payload))))

    def confirm(self, scope, session, principal, review_id, binding, channel, transcript=None):
        with self._transaction() as db:
            row = self._row(db, review_id, scope, session, principal)
            if row["expires_at"] <= time.time() or row["confirmation_digest"] != binding:
                raise ReviewError("expired or changed review")
            if channel == "verbal":
                if row["state"] != "pending" or not isinstance(transcript, str):
                    raise ReviewError("verbal confirmation must come first")
                if transcript.strip().casefold() != "confirm " + row["challenge"]:
                    raise ReviewError("verbal confirmation challenge mismatch")
                state = "spoken"
            elif channel == "screen" and row["state"] == "spoken":
                state = "ready"
            else:
                raise ReviewError("deliberate screen confirmation requires the preceding verbal confirmation")
            db.execute("UPDATE mutation_reviews SET state=? WHERE review_id=?", (state, review_id))
            self.ledger.record(session, "review." + channel, {"id": review_id, "digest": binding})

    def invalidate(self, scope, session, principal, review_id):
        """Cancel an unconsumed review; never erase in-flight/unknown outcomes."""
        with self._transaction() as db:
            row = self._row(db, review_id, scope, session, principal)
            if row["state"] not in ("pending", "spoken", "ready"):
                raise ReviewError("review cannot be invalidated after dispatch")
            db.execute("UPDATE mutation_reviews SET state='invalid' WHERE review_id=?", (review_id,))
            self.ledger.record(session, "review.invalidated", {"id": review_id})

    def inspect(self, scope, session, principal, review_id):
        return self._row(self.ledger.db, review_id, scope, session, principal)

    def claim(self, scope, session, principal, review_id, operation, payload, revision):
        """Atomic exact-batch claim, scope fence, and pre-dispatch journal."""
        with self._transaction() as db:
            if self._blocked(db, scope, session):
                raise ReviewError("unreconciled mutation pending; reconcile first")
            row = self._row(db, review_id, scope, session, principal)
            if row["state"] != "ready" or row["expires_at"] <= time.time():
                raise ReviewError("no live approval: both confirmations and nonexpired review required")
            if row["operation"] != operation or digest(json.loads(row["payload"])) != digest(payload):
                raise ReviewError("exact batch changed after approval")
            if row["revision"] != revision:
                raise ReviewError("stale revision")
            if operation == "create":
                # Check every staged proposal before consuming anything.
                for item in payload:
                    staged = db.execute(
                        "SELECT payload,state FROM proposals WHERE session_id=? AND object_id=?",
                        (session, item["object_id"]),
                    ).fetchone()
                    if not staged or staged[1] != "staged" or digest(json.loads(staged[0])) != digest(item):
                        raise ReviewError("staged proposal changed after approval")
                for item in payload:
                    db.execute(
                        "UPDATE proposals SET state='unreconciled',payload_digest=? WHERE session_id=? AND object_id=?",
                        (digest(item), session, item["object_id"]),
                    )
            else:
                for item in payload:
                    staged = db.execute(
                        "SELECT state FROM proposals WHERE session_id=? AND object_id=?",
                        (session, item["object_id"]),
                    ).fetchone()
                    receipt = db.execute(
                        "SELECT shape_id,shape FROM mutation_receipts WHERE scope=? AND session_id=? AND object_id=?",
                        (scope, session, item["object_id"]),
                    ).fetchone()
                    if (not staged or staged[0] != "reconciled" or not receipt
                            or receipt[0] != item["shape_id"]
                            or digest(json.loads(receipt[1])) != digest(item["shape"])):
                        raise ReviewError("undo ownership or receipt changed")
                for item in payload:
                    db.execute("UPDATE proposals SET state='unreconciled' WHERE session_id=? AND object_id=?",
                               (session, item["object_id"]))
            db.execute("UPDATE mutation_reviews SET state='in_flight' WHERE review_id=?", (review_id,))
            self.ledger.record(session, "mutation.intent", {
                "review_id": review_id, "scope": scope, "operation": operation,
                "payload_digest": digest(payload), "before_state_digest": revision,
                "actor": principal.actor_id, "device_session": principal.device_session_id,
            })

    def finish(self, scope, session, principal, review_id, operation, payload, *,
               state, snapshots=(), ids=(), reason="", readback_digest=None):
        """Persist every item and result atomically; an uncertain batch stays fenced."""
        if state not in ("completed", "uncertain", "conflict"):
            raise ValueError("invalid mutation result")
        with self._transaction() as db:
            row = self._row(db, review_id, scope, session, principal)
            if row["state"] != "in_flight":
                raise ReviewError("mutation is not in flight")
            if operation != row["operation"] or digest(payload) != digest(json.loads(row["payload"])):
                raise ReviewError("mutation receipt scope mismatch")
            for i, item in enumerate(payload):
                proposal_state = ("reconciled" if operation == "create" else "rolled_back") if state == "completed" else (
                    "conflict" if state == "conflict" else "unreconciled")
                if operation == "create":
                    sid = [ids[i]] if len(ids) == len(payload) else []
                    db.execute("UPDATE proposals SET state=?,server_shape_ids=? WHERE session_id=? AND object_id=?",
                               (proposal_state, json.dumps(sid), session, item["object_id"]))
                    if state == "completed":
                        db.execute("INSERT INTO mutation_receipts VALUES (?,?,?,?,?)",
                                   (scope, session, item["object_id"], ids[i], json.dumps(snapshots[i], sort_keys=True)))
                else:
                    db.execute("UPDATE proposals SET state=? WHERE session_id=? AND object_id=?",
                               (proposal_state, session, item["object_id"]))
            db.execute("UPDATE mutation_reviews SET state=? WHERE review_id=?", (state, review_id))
            self.ledger.record(session, "mutation.readback" if state == "completed" else "mutation.uncertain", {
                "review_id": review_id, "state": state, "ids": list(ids), "reason": reason,
                "readback_digest": readback_digest,
            })

    def receipts(self, scope, session):
        rows = self.ledger.db.execute(
            """SELECT r.object_id,r.shape_id,r.shape FROM mutation_receipts r JOIN proposals p
               ON p.session_id=r.session_id AND p.object_id=r.object_id
               WHERE r.scope=? AND r.session_id=? AND p.state='reconciled' ORDER BY r.object_id""",
            (scope, session),
        )
        return [{"object_id": oid, "shape_id": sid, "shape": json.loads(shape)} for oid, sid, shape in rows]
