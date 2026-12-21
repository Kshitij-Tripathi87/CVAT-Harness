"""Exercise MutationService in a freshly provisioned, single-writer loopback sandbox.

The fixture owns the only writer. Its read-before-PATCH check depends on that
isolation. It must never be registered in the production adapter factory.
"""
from dataclasses import replace
from pathlib import Path

from cvat_sdk import models

from sentinel.bridge.adapters import CommunityAdapter
from sentinel.core.confirmation import Principal, ReviewError
from sentinel.core.ledger import Ledger
from sentinel.core.schemas import CvatTarget, digest
from sentinel.core.writeback import MutationService
from sentinel.ui.desktop_review import review_on_desktop


def exercise_review(client, task, project, marker, directory: Path, *, desktop=False):
    if not marker.startswith("harness-synthetic-") or task.name != marker or project.name != marker:
        raise ValueError("expected newly provisioned sandbox objects")
    target = CvatTarget(edition="community", server_url="http://127.0.0.1:8080",
                        project_id=project.id, task_id=task.id)
    if client.api_client.configuration.host.rstrip("/") != target.server_url:
        raise ValueError("sandbox requires the exact loopback server")

    class IsolatedTask(CommunityAdapter):
        def preflight(self):
            return replace(super().preflight(), writable=True)

        def patch(self, action, shapes):
            body = models.PatchedLabeledDataRequest(shapes=[models.LabeledShapeRequest(**s) for s in shapes])
            result, response = task.api.partial_update_annotations(
                action=action, id=task.id, patched_labeled_data_request=body)
            if response.status != 200:
                raise RuntimeError("sandbox PATCH failed")
            return result

        def checked_snapshot(self, revision):
            current = self.read_annotations()
            if digest(current) != revision:
                raise ValueError("sandbox revision changed")
            return current

        def write_shapes_if_revision(self, shapes, revision):
            self.checked_snapshot(revision)
            return [s.id for s in self.patch("create", shapes).shapes]

        def delete_shapes_if_revision(self, ids, revision):
            records = self.checked_snapshot(revision)
            shapes = [s for s in records["shapes"] if s["id"] in ids]
            if len(shapes) != len(ids):
                raise ValueError("sandbox receipt IDs differ")
            self.patch("delete", shapes)

    adapter = IsolatedTask(client, target)
    initial = adapter.read_annotations()
    if any(initial[k] for k in ("tags", "tracks", "shapes")):
        raise ValueError("review fixture requires empty annotations")
    ledger = Ledger(directory / "dual-review.sqlite3")
    try:
        principal = Principal("sandbox-operator", marker)
        service = MutationService(adapter, ledger, marker, principal=principal)
        item = {"object_id": "review-box", "label_id": min(adapter.task_labels()), "frame_idx": 0,
                "bbox_xyxy": [1, 1, 6, 6]}
        ledger.stage(marker, item)
        review = service.prepare_create([item])

        def run(review):
            if desktop:
                return review_on_desktop(service, review.review_id)
            # Scripted channel inputs are strictly a CI fixture.
            service.confirm_verbal(review.review_id, review.confirmation_digest, "confirm " + review.challenge)
            if review.operation == "create" and service.commit(review.review_id).reconciled:
                raise AssertionError("voice alone dispatched")
            service.confirm_screen(review.review_id, review.confirmation_digest)
            return service.commit(review.review_id) if review.operation == "create" else service.undo(review.review_id)

        created = run(review)
        if not created.reconciled or created.written != 1:
            raise RuntimeError("sandbox dual review create: " + created.reason)
        undone = run(service.prepare_undo([item["object_id"]]))
        if undone.unresolved or len(undone.deleted) != 1:
            raise RuntimeError("sandbox dual review undo: " + undone.reason)
        final = adapter.read_annotations()
        if any(final[k] != initial[k] for k in ("tags", "tracks", "shapes")):
            raise RuntimeError("final independent sandbox readback differs")
        if not desktop:
            changed_item = {**item, "object_id": "subsequently-edited"}
            ledger.stage(marker, changed_item)
            if not run(service.prepare_create([changed_item])).reconciled:
                raise RuntimeError("second reviewed create failed")
            stored = adapter.read_annotations()["shapes"]
            if len(stored) != 1:
                raise RuntimeError("unexpected fixture shape count")
            adapter.patch("update", [{**stored[0], "occluded": True}])
            edited = adapter.read_annotations()
            if not edited["shapes"][0]["occluded"]:
                raise RuntimeError("subsequent edit did not persist")
            try:
                service.prepare_undo([changed_item["object_id"]])
            except ReviewError as exc:
                if "undo conflict" not in str(exc):
                    raise
            else:
                raise RuntimeError("subsequent edit admitted to undo")
            if adapter.read_annotations() != edited:
                raise RuntimeError("subsequent edit was changed")
        return {"create_verified": True, "undo_verified": True, "subsequent_edit_preserved": not desktop,
                "inputs": "native Windows dialog" if desktop else "scripted CI"}
    finally:
        ledger.close()
