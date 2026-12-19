"""Safe CVAT write path: intent journaled before write, content readback after.

Guarantees (each has a failure test in tests/test_writeback.py):

- approval is bound to the exact proposal content: any change to label,
  geometry, frame or attributes after approval invalidates it;
- readback compares the stored shape's label, geometry, frame and attributes
  with the approved payload, not only its id;
- an uncertain outcome (exception, no ids, partial ids) is persisted as
  ``unreconciled`` and blocks further writes: no blind retry, no duplicate;
- undo checks each server shape against what was written before deleting it,
  preserves shapes a human changed, and reports an unresolved conflict.
"""

from __future__ import annotations

from dataclasses import dataclass

from sentinel.core.ledger import Ledger
from sentinel.core.schemas import MutationIntent, digest


@dataclass
class WriteResult:
    written: int
    reconciled: bool
    reason: str = ""


@dataclass
class UndoResult:
    deleted: list[int]
    preserved: list[int]      # changed by a human since the write: left untouched
    missing: list[int]        # already gone on the server
    unresolved: bool


def _shape_from(item: dict) -> dict:
    shape = {
        "label_id": item["label_id"],
        "type": "polygon" if item.get("polygon") else "rectangle",
        "points": [c for xy in item["polygon"] for c in xy]
        if item.get("polygon")
        else list(item["bbox_xyxy"]),
        "frame": item["frame_idx"],
        "attributes": item.get("attributes", []),
    }
    if item.get("outside") is not None:
        shape["outside"] = bool(item["outside"])
    if item.get("occluded") is not None:
        shape["occluded"] = bool(item["occluded"])
    return shape


def _matches(server: dict, shape: dict) -> bool:
    """True only if the stored shape still equals what we asked to write."""
    want_attrs = sorted((a.get("name") or str(a.get("spec_id")), str(a.get("value")))
                        for a in shape.get("attributes", []))
    got_attrs = sorted((a.get("name") or str(a.get("spec_id")), str(a.get("value")))
                       for a in server.get("attributes", []))
    return (
        server.get("label_id") == shape["label_id"]
        and server.get("type") == shape["type"]
        and server.get("frame") == shape["frame"]
        and [round(float(p), 3) for p in server.get("points", [])]
        == [round(float(p), 3) for p in shape["points"]]
        and got_attrs == want_attrs
    )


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

    def approve(self, object_id: str, base_revision: str, ttl_seconds: int = 900) -> dict:
        """Human approval bound to content, CVAT revision and an expiry."""
        return self.ledger.approve(object_id, self.session_id, base_revision, ttl_seconds)

    def _approval_problem(self, item: dict, current_revision: str | None) -> str:
        approval = self.ledger.approval(item["object_id"], self.session_id)
        if approval is None:
            return f"proposal {item['object_id']} has no live approval (absent or expired)"
        if approval["payload_digest"] != digest(item):
            return f"proposal {item['object_id']} changed after approval"
        if current_revision is not None and approval["base_revision"] != current_revision:
            return f"proposal {item['object_id']} approved against a stale revision"
        return ""

    def commit(self, approved: list[dict], before_state: dict,
               current_revision: str | None = None) -> WriteResult:
        """Apply approved changes. ``current_revision`` is the live CVAT revision
        (e.g. digest of read_annotations); a mismatch is a preflight conflict:
        nothing is written and no nonce is consumed."""
        if not approved:
            return WriteResult(0, True, "nothing to write")
        if not self.ledger.can_write(self.session_id):
            return WriteResult(0, False, "unreconciled write pending; reconcile first")
        for item in approved:
            problem = self._approval_problem(item, current_revision)
            if problem:
                return WriteResult(0, False, problem)

        shapes = [_shape_from(item) for item in approved]
        for item in approved:  # single use: consumed before the write is dispatched
            self.ledger.consume_approval(item["object_id"], self.session_id)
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
            self._mark_unreconciled(approved, "mutation.failed", {"error": type(exc).__name__})
            return WriteResult(0, False, f"write outcome unknown: {type(exc).__name__}")

        # The server must return exactly one id per requested shape; otherwise
        # pairing ids to proposals would be a guess.
        if not ids or len(ids) != len(approved):
            got = "no ids" if not ids else f"{len(ids)} ids for {len(approved)} shapes"
            self._mark_unreconciled(approved, "mutation.uncertain",
                                    {"ids": list(ids or []), "detail": got},
                                    server_ids=list(ids or []))
            return WriteResult(len(ids or []), False, f"server returned {got}")

        try:
            after = self.adapter.read_annotations()
        except Exception as exc:
            self._mark_unreconciled(approved, "mutation.uncertain",
                                    {"error": type(exc).__name__, "ids": ids}, server_ids=ids)
            return WriteResult(len(ids), False, f"readback unavailable: {type(exc).__name__}")

        stored = {s["id"]: s for s in after.get("shapes", []) if "id" in s}
        mismatched = [
            item["object_id"]
            for item, shape, server_id in zip(approved, shapes, ids)
            if server_id not in stored or not _matches(stored[server_id], shape)
        ]
        reconciled = not mismatched
        reason = "" if reconciled else f"readback mismatch: {mismatched}"
        for item, server_id in zip(approved, ids):
            ok = item["object_id"] not in mismatched
            self.ledger.set_state(
                item["object_id"], self.session_id, "reconciled" if ok else "unreconciled", [server_id]
            )
        self.ledger.record(
            self.session_id,
            "mutation.readback",
            {"ids": ids, "reconciled": reconciled, "mismatched": mismatched,
             "readback_digest": digest(after)},
        )
        return WriteResult(len(ids), reconciled, reason)

    def _mark_unreconciled(self, approved: list[dict], kind: str, payload: dict,
                           server_ids: list[int] | None = None) -> None:
        for pos, item in enumerate(approved):
            ids = None
            if server_ids and len(server_ids) == len(approved):
                ids = [server_ids[pos]]
            self.ledger.set_state(item["object_id"], self.session_id, "unreconciled", ids)
        self.ledger.record(self.session_id, kind, payload)

    def undo(self, session_id: str | None = None) -> UndoResult:
        """Delete shapes this session wrote, if a human has not changed them since.

        Each shape is compared with the approved payload before deletion and the
        deletion is verified by reading back. A changed shape is preserved and
        its proposal becomes ``conflict`` (blocks further writes until a human
        resolves it). An unverifiable deletion also becomes ``conflict``.
        """
        sid = session_id or self.session_id
        eligible = self.ledger.undo_eligible(sid)
        if not eligible:
            return UndoResult([], [], [], False)
        before = self.adapter.read_annotations()
        stored = {s["id"]: s for s in before.get("shapes", []) if "id" in s}

        to_delete: list[int] = []
        preserved: list[int] = []
        missing: list[int] = []
        for row in eligible:
            shape = _shape_from(row["proposal"])
            for server_id in row["server_shape_ids"]:
                if server_id not in stored:
                    missing.append(server_id)
                elif _matches(stored[server_id], shape):
                    to_delete.append(server_id)
                else:
                    preserved.append(server_id)
                    self.ledger.set_state(row["object_id"], sid, "conflict")

        if to_delete:
            self.adapter.delete_shapes(to_delete)
        after = self.adapter.read_annotations()
        still = {s["id"] for s in after.get("shapes", [])} & set(to_delete)
        for row in eligible:
            ids = [i for i in row["server_shape_ids"] if i in to_delete and i not in still]
            if ids:
                self.ledger.set_state(row["object_id"], sid, "rolled_back")
            elif any(i in still for i in row["server_shape_ids"]):
                self.ledger.set_state(row["object_id"], sid, "conflict")
        deleted = sorted(i for i in to_delete if i not in still)
        unresolved = bool(still) or bool(preserved)
        self.ledger.record(
            sid, "rollback.done",
            {"deleted": deleted, "preserved": sorted(preserved),
             "missing": sorted(missing), "unverified": sorted(still)},
        )
        return UndoResult(deleted, sorted(preserved), sorted(missing), unresolved)

    def resolve_conflict(self, object_id: str, resolution: str) -> None:
        """A human decided what to do with a conflict: ``resolved`` or ``rolled_back``."""
        if resolution not in ("reconciled", "rolled_back"):
            raise ValueError(f"bad resolution {resolution}")
        self.ledger.set_state(object_id, self.session_id, resolution)
        self.ledger.record(self.session_id, "conflict.resolved",
                           {"object_id": object_id, "resolution": resolution})