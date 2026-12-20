"""Human-reviewed, conditional CVAT writes; default adapters are proposal-only.

A real adapter must independently qualify an atomic compare-and-mutate primitive.
A client-side read followed by a write is NOT such a primitive.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
import math
import json

from sentinel.bridge.adapters import RevisionConflict
from sentinel.core.confirmation import MutationJournal, Principal, ReviewError
from sentinel.core.ledger import Ledger
from sentinel.core.schemas import digest
from sentinel.vision.geometry import validate_shape


@dataclass
class WriteResult:
    written: int
    reconciled: bool
    reason: str = ""


@dataclass
class UndoResult:
    deleted: list[int]
    preserved: list[int]
    missing: list[int]
    unresolved: bool
    reason: str = ""


def _shape_from(item: dict) -> dict:
    if any(item.get(k) is not None for k in ("mask", "rle", "rle_mask", "mask_rle", "cuboid", "track")):
        raise ReviewError("this mutation adapter only supports rectangles and polygons")
    polygon = item.get("polygon")
    if polygon is not None and (not isinstance(polygon, list) or len(polygon) < 3
                                or any(not isinstance(pair, (list, tuple)) or len(pair) != 2 for pair in polygon)):
        raise ReviewError("malformed polygon")
    if item.get("shape_mode") not in (None, "bbox", "polygon") or item.get("shape_type") not in (None, "rectangle", "polygon"):
        raise ReviewError("unsupported annotation type")
    attrs = item.get("attributes", [])
    if not isinstance(attrs, list) or any(not isinstance(a, dict) for a in attrs):
        raise ReviewError("invalid attributes")
    points = [c for xy in polygon for c in xy] if polygon else list(item["bbox_xyxy"])
    if any(type(p) is not int or p < 0 for p in points):
        raise ReviewError("raw-frame integer coordinates are required")
    if not all(type(item[k]) is int for k in ("frame_idx", "label_id")):
        raise ReviewError("invalid frame or label")
    for k in ("outside", "occluded"):
        if k in item and type(item[k]) is not bool:
            raise ReviewError("invalid shape flag")
    return {"label_id": item["label_id"], "type": "polygon" if polygon else "rectangle",
            "points": points, "frame": item["frame_idx"], "attributes": item.get("attributes", []),
            "outside": item.get("outside", False), "occluded": item.get("occluded", False),
            "group": 0, "rotation": 0, "z_order": 0, "source": "auto"}


def _matches(server: dict, shape: dict) -> bool:
    """Compare requested semantics. Undo uses the stronger full stored snapshot."""
    try:
        for key in ("label_id", "type", "frame", "points", "outside", "occluded",
                    "group", "rotation", "z_order", "source"):
            if server.get(key) != shape[key]:
                return False
        return digest(sorted(server.get("attributes", []), key=digest)) == digest(
            sorted(shape["attributes"], key=digest))
    except (KeyError, TypeError, ValueError):
        return False


def _shapes(snapshot: dict) -> dict[int, dict]:
    if not isinstance(snapshot, dict) or not isinstance(snapshot.get("shapes"), list):
        raise ReviewError("invalid annotation readback")
    rows = snapshot["shapes"]
    if any(not isinstance(s, dict) or type(s.get("id")) is not int for s in rows):
        raise ReviewError("annotation readback missing stable shape IDs")
    indexed = {s["id"]: s for s in rows}
    if len(indexed) != len(rows):
        raise ReviewError("duplicate shape IDs")
    return indexed


def _without(snapshot: dict, ids: set[int]) -> dict:
    result = deepcopy(snapshot)
    # CVAT may advance the top-level annotation revision on a successful write.
    result.pop("version", None)
    result["shapes"] = sorted((s for k, s in _shapes(result).items() if k not in ids),
                              key=lambda s: s["id"])
    # Other annotations must not change; conservatively reject any difference.
    return result


class MutationService:
    """Internal human-controller service, not a planner tool.

    Principal must come from authenticated transport/session state; accepting
    raw client actor/device fields as authentication is prohibited. Production
    CVAT adapters remain disabled until conditional mutation is demonstrated.
    """

    def __init__(self, adapter, ledger: Ledger, session_id: str, *, principal: Principal | None = None):
        self.adapter = adapter
        self.ledger = ledger
        self.session_id = session_id
        self.principal = principal
        self.scope = digest(adapter.target.model_dump(mode="json"))
        self.journal = MutationJournal(ledger)

    def _actor(self) -> Principal:
        if not isinstance(self.principal, Principal):
            raise ReviewError("authenticated human session is required")
        return self.principal

    def _capability(self):
        if not self.adapter.preflight().writable:
            raise ReviewError("conditional mutation not qualified; proposal-only")

    def _snapshot(self):
        snapshot = deepcopy(self.adapter.read_annotations())
        json.dumps(snapshot, allow_nan=False)  # fail closed on non-canonical provider data
        _shapes(snapshot)
        return snapshot

    def _validate(self, items):
        if not items or len(items) > 1000:
            raise ReviewError("empty or oversized batch")
        if any(not isinstance(i.get("object_id"), str) or not i["object_id"] for i in items):
            raise ReviewError("missing proposal identity")
        if len({i["object_id"] for i in items}) != len(items):
            raise ReviewError("duplicate proposal identity")
        shapes = [_shape_from(i) for i in items]
        labels = self.adapter.task_labels()
        dimensions = {}
        import cv2
        import numpy as np

        for shape in shapes:
            frame = shape["frame"]
            if not 0 <= frame < self.adapter.frame_count() or shape["label_id"] not in labels:
                raise ReviewError("label or frame outside authorized task")
            if frame not in dimensions:
                raw = self.adapter.read_frame(frame)
                image = cv2.imdecode(np.frombuffer(raw, dtype=np.uint8), cv2.IMREAD_UNCHANGED)
                if image is None:
                    raise ReviewError("frame cannot be decoded")
                dimensions[frame] = (image.shape[1], image.shape[0])
            validate_shape(shape["type"], shape["points"], *dimensions[frame])
            if shape["type"] == "polygon":
                area = cv2.contourArea(np.array(shape["points"], dtype=np.int32).reshape(-1, 2))
                if not math.isfinite(area) or area <= 0:
                    raise ReviewError("degenerate polygon area")
        return shapes

    def prepare_create(self, items: list[dict], *, ttl_seconds: int = 300):
        actor = self._actor()
        self._capability()
        self._validate(items)
        snapshot = self._snapshot()
        staged = {r["proposal"]["object_id"]: r for r in self.ledger.rows(self.session_id)}
        if any(i["object_id"] not in staged or staged[i["object_id"]]["state"] != "staged"
               or digest(staged[i["object_id"]]["proposal"]) != digest(i) for i in items):
            raise ReviewError("only exact staged proposals may be reviewed")
        return self.journal.create(self.scope, self.session_id, actor, "create", items, digest(snapshot), ttl_seconds)

    def confirm_verbal(self, review_id: str, binding: str, transcript: str) -> None:
        """Trusted speech ingress only, with exact review-specific challenge."""
        self.journal.confirm(self.scope, self.session_id, self._actor(), review_id, binding, "verbal", transcript)

    def confirm_screen(self, review_id: str, binding: str) -> None:
        """Trusted deliberate GUI control only; a planner cannot invoke this."""
        self.journal.confirm(self.scope, self.session_id, self._actor(), review_id, binding, "screen")

    def cancel_review(self, review_id: str) -> None:
        self.journal.invalidate(self.scope, self.session_id, self._actor(), review_id)

    def approve(self, *args, **kwargs):
        raise ReviewError("legacy single-step approval disabled; use dual confirmation")

    def commit(self, review_id: str, approved: list[dict] | None = None) -> WriteResult:
        """Only the persisted reviewed batch can be committed. No caller revision is trusted."""
        try:
            actor = self._actor()
            self._capability()
            if self.journal.blocked(self.scope, self.session_id):
                raise ReviewError("unreconciled mutation pending; reconcile first")
            row = self.journal.inspect(self.scope, self.session_id, actor, review_id)
            items = json.loads(row["payload"])
            if approved is not None and digest(approved) != digest(items):
                raise ReviewError("exact batch changed after approval")
            if row["operation"] != "create":
                raise ReviewError("review is not a create authorization")
            shapes = self._validate(items)
            before = self._snapshot()
            revision = digest(before)
            self.journal.claim(self.scope, self.session_id, actor, review_id, "create", items, revision)
        except Exception as exc:
            return WriteResult(0, False, str(exc) if isinstance(exc, (ReviewError, ValueError)) else "preflight unavailable")

        ids = []
        state, reason, snapshots, after = "uncertain", "write outcome unknown", [], None
        try:
            ids = list(self.adapter.write_shapes_if_revision(shapes, revision))
            if len(ids) != len(items) or any(type(i) is not int for i in ids) or len(set(ids)) != len(ids):
                reason = "no ids" if not ids else f"invalid readback IDs: {len(ids)} ids for {len(items)} shapes"
            elif set(ids) & set(_shapes(before)):
                reason = "readback IDs overlap existing human or agent shapes"
            else:
                after = self._snapshot()
                stored = _shapes(after)
                snapshots = [stored[i] for i in ids]
                if not all(_matches(s, wanted) for s, wanted in zip(snapshots, shapes)):
                    reason = "readback mismatch"
                elif digest(_without(after, set(ids))) != digest(_without(before, set())):
                    reason = "readback indicates unrelated annotations changed"
                else:
                    state, reason = "completed", ""
        except RevisionConflict:
            state, reason = "conflict", "conditional write rejected; reconcile first"
        except Exception as exc:
            reason = f"write or readback outcome unknown: {type(exc).__name__}"
        try:
            self.journal.finish(self.scope, self.session_id, actor, review_id, "create", items,
                                state=state, snapshots=snapshots, ids=ids, reason=reason,
                                readback_digest=digest(after) if after is not None else None)
        except Exception:
            # The durable in-flight fence survives failed receipt persistence.
            return WriteResult(len(ids), False, "write outcome unknown: receipt persistence failed")
        return WriteResult(len(ids), state == "completed", reason)

    def prepare_undo(self, object_ids: list[str], *, ttl_seconds: int = 300):
        actor = self._actor()
        self._capability()
        if not object_ids or len(set(object_ids)) != len(object_ids):
            raise ReviewError("select exact distinct agent-created proposals to undo")
        receipts = {r["object_id"]: r for r in self.journal.receipts(self.scope, self.session_id)}
        if not set(object_ids) <= receipts.keys():
            raise ReviewError("undo requires owned verified write receipts")
        payload = [receipts[i] for i in object_ids]
        before = self._snapshot()
        stored = _shapes(before)
        changed = [r["shape_id"] for r in payload if r["shape_id"] not in stored
                   or digest(stored[r["shape_id"]]) != digest(r["shape"])]
        if changed:
            self.ledger.record(self.session_id, "undo.conflict", {"preserved_or_missing": changed})
            raise ReviewError("undo conflict: human changes or missing shapes preserved; reconcile first")
        return self.journal.create(self.scope, self.session_id, actor, "undo", payload, digest(before), ttl_seconds)

    def undo(self, review_id: str) -> UndoResult:
        try:
            actor = self._actor()
            self._capability()
            if self.journal.blocked(self.scope, self.session_id):
                raise ReviewError("unreconciled mutation pending; reconcile first")
            row = self.journal.inspect(self.scope, self.session_id, actor, review_id)
            payload = json.loads(row["payload"])
            if row["operation"] != "undo":
                raise ReviewError("review is not an undo authorization")
            before = self._snapshot()
            stored = _shapes(before)
            ids = [r["shape_id"] for r in payload]
            missing = [i for i in ids if i not in stored]
            changed = [r["shape_id"] for r in payload if r["shape_id"] in stored
                       and digest(stored[r["shape_id"]]) != digest(r["shape"])]
            if changed or missing:
                return UndoResult([], changed, missing, True, "undo conflict; re-review required")
            revision = digest(before)
            self.journal.claim(self.scope, self.session_id, actor, review_id, "undo", payload, revision)
        except Exception as exc:
            return UndoResult([], [], [], True, str(exc) if isinstance(exc, (ReviewError, ValueError)) else "preflight unavailable")
        after = None
        try:
            self.adapter.delete_shapes_if_revision(ids, revision)
            after = self._snapshot()
            if set(ids) & set(_shapes(after)):
                state, reason = "conflict", "undo readback mismatch"
            elif digest(_without(after, set())) != digest(_without(before, set(ids))):
                state, reason = "conflict", "undo changed unrelated annotations"
            else:
                state, reason = "completed", ""
        except RevisionConflict:
            state, reason = "conflict", "conditional undo rejected; reconcile first"
        except Exception as exc:
            state, reason = "uncertain", f"undo outcome unknown: {type(exc).__name__}"
        try:
            self.journal.finish(self.scope, self.session_id, actor, review_id, "undo", payload,
                                state=state, ids=ids, reason=reason,
                                readback_digest=digest(after) if after is not None else None)
        except Exception:
            return UndoResult([], [], [], True, "undo outcome unknown: receipt persistence failed")
        return UndoResult(ids if state == "completed" else [], [], [], state != "completed", reason)

    def reconciliation_report(self, review_id: str) -> dict:
        actor = self._actor()
        row = self.journal.inspect(self.scope, self.session_id, actor, review_id)
        if row["state"] not in ("in_flight", "uncertain", "conflict"):
            raise ReviewError("review has no unresolved mutation")
        snapshot = self._snapshot()
        return {
            "review_id": review_id,
            "state": row["state"],
            "operation": row["operation"],
            "prior_revision": row["revision"],
            "observed_revision": digest(snapshot),
            "reviewed_payload": json.loads(row["payload"]),
            "observed_annotations": snapshot,
            "requires_independent_reconciliation": True,
        }

    def resolve_conflict(self, *args, **kwargs):
        raise ReviewError("unverified conflict clearing disabled; independent reconciliation required")
