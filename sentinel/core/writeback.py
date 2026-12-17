"""Safe CVAT write path: intent journaled before write, readback after."""

from __future__ import annotations

from dataclasses import dataclass

from sentinel.core.ledger import Ledger
from sentinel.core.schemas import MutationIntent, digest


@dataclass
class WriteResult:
    written: int
    reconciled: bool
    reason: str = ""


class MutationService:
    """The ONLY path from proposals to CVAT.

    Order is fixed: approve -> journal intent -> write -> readback -> reconcile.
    A lost response leaves the ledger row ``unreconciled`` and blocks further
    writes for the session until a human reconciles. No blind retry, ever.
    """

    def __init__(self, adapter, ledger: Ledger, session_id: str):
        self.adapter = adapter
        self.ledger = ledger
        self.session_id = session_id

    def _is_approved(self, object_id: str) -> bool:
        return object_id in {r["proposal"]["object_id"] for r in self.ledger.rows(self.session_id, "approved")}

    def commit(self, approved: list[dict], before_state: dict) -> WriteResult:
        if not approved:
            return WriteResult(0, True, "nothing to write")
        if not self.ledger.can_write(self.session_id):
            return WriteResult(0, False, "unreconciled write pending; reconcile first")
        for item in approved:
            if not self._is_approved(item["object_id"]):
                return WriteResult(0, False, f"proposal {item['object_id']} was not approved")

        shapes = [
            {
                "label_id": item["label_id"],
                "type": "polygon" if item.get("polygon") else "rectangle",
                "points": [c for xy in item["polygon"] for c in xy]
                if item.get("polygon")
                else list(item["bbox_xyxy"]),
                "frame": item["frame_idx"],
                "attributes": [],
            }
            for item in approved
        ]
        intent = MutationIntent(
            session_id=self.session_id,
            task_id=self.adapter.target.task_id,
            operation="create_shapes",
            payload_digest=digest(shapes),
            before_state_digest=digest(before_state),
            proposal_ids=[i["object_id"] for i in approved],
        )
        self.ledger.record(self.session_id, "mutation.intent", intent.model_dump())

        try:
            ids = self.adapter.write_shapes(shapes)
        except Exception as exc:  # outcome unknown: never retry blindly
            for item in approved:
                self.ledger.set_state(item["object_id"], self.session_id, "unreconciled")
            self.ledger.record(self.session_id, "mutation.failed", {"error": type(exc).__name__})
            return WriteResult(0, False, f"write outcome unknown: {type(exc).__name__}")

        after = self.adapter.read_annotations()
        present = {s["id"] for s in after.get("shapes", [])}
        missing = [i for i in ids if i not in present]
        # The server must return exactly one id per requested shape; otherwise
        # pairing ids to proposals would be a guess.
        if len(ids) not in (len(approved), 0):
            for item in approved:
                self.ledger.set_state(item["object_id"], self.session_id, "unreconciled")
            return WriteResult(len(ids), False, f"server returned {len(ids)} ids for {len(approved)} shapes")
        reconciled = bool(ids) and not missing and len(ids) == len(approved)
        reason = "" if reconciled else f"readback mismatch: ids={ids} missing={missing}"
        for item, server_id in zip(approved, ids):
            self.ledger.set_state(
                item["object_id"], self.session_id, "reconciled" if reconciled else "unreconciled", [server_id]
            )
        self.ledger.record(
            self.session_id,
            "mutation.readback",
            {"ids": ids, "reconciled": reconciled, "readback_digest": digest(after)},
        )
        return WriteResult(len(ids), reconciled, reason)

    def undo(self, session_id: str | None = None) -> int:
        """Delete shapes written by this session, only if the server still has them."""
        sid = session_id or self.session_id
        server_ids = self.ledger.rollback(sid)
        if server_ids:
            self.adapter.delete_shapes(server_ids)
        self.ledger.record(sid, "rollback.done", {"deleted": server_ids})
        return len(server_ids)