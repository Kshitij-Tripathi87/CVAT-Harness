"""In-memory CVAT stand-in implementing the operations the adapters use."""

from __future__ import annotations

import io

import numpy as np


class _Handle(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False


class FakeTask:
    def __init__(self, task_id=3, project_id=2, organization=None, size=4):
        self.id = task_id
        self.project_id = project_id
        self.organization = organization
        self.size = size
        self.mode = "annotation"
        self.shapes: list[dict] = []
        self._serial = 100

    def get_labels(self):
        class L:
            def __init__(self, i, n):
                self.id, self.name = i, n
        return [L(1, "person"), L(2, "vehicle_wheeled")]

    def get_frame(self, index, quality="original"):
        if not 0 <= index < self.size:
            raise IndexError(index)
        img = np.full((8, 8, 3), index * 10, np.uint8)
        ok, buf = __import__("cv2").imencode(".png", img)
        return _Handle(buf.tobytes())

    def get_annotations(self):
        class A:
            def __init__(self, shapes):
                self.shapes = shapes

            def to_dict(self):
                return {"shapes": self.shapes, "tracks": [], "tags": []}
        return A(self.shapes)

    def update_annotations(self, payload):
        for shape in payload.get("shapes", []):
            if shape.get("deleted"):
                self.shapes = [s for s in self.shapes if s["id"] != shape["id"]]
            elif "id" in shape:
                for s in self.shapes:
                    if s["id"] == shape["id"]:
                        s.update(shape)
            else:
                self._serial += 1
                self.shapes.append({**shape, "id": self._serial})
        return {"shapes": [s for s in self.shapes if s["id"] >= 100]}


class FakeTasksApi:
    def __init__(self, task: FakeTask):
        self._task = task

    def retrieve(self, task_id):
        if task_id != self._task.id:
            raise KeyError(task_id)
        return self._task


class FakeClient:
    def __init__(self, task: FakeTask | None = None):
        self.tasks = FakeTasksApi(task or FakeTask())

# Test-only atomic mutation adapter. Never imported by production code.
from dataclasses import replace  # noqa: E402
from threading import RLock  # noqa: E402

from sentinel.bridge.adapters import CommunityAdapter  # noqa: E402
from sentinel.core.schemas import digest  # noqa: E402


class ConditionalFakeAdapter(CommunityAdapter):
    def __init__(self, task, target):
        super().__init__(FakeClient(task), target)
        self._mutation_lock = RLock()

    def preflight(self):
        return replace(super().preflight(), writable=True)

    def write_shapes(self, shapes):
        if any(s["label_id"] not in self.task_labels() for s in shapes):
            raise ValueError("shape references unknown label")
        before = {s["id"] for s in self._task.shapes}
        self._task.update_annotations({"shapes": shapes})
        return [s["id"] for s in self._task.shapes if s["id"] not in before]

    def delete_shapes(self, ids):
        self._task.update_annotations({"shapes": [{"id": i, "deleted": True} for i in ids]})

    def write_shapes_if_revision(self, shapes, revision):
        with self._mutation_lock:
            if digest(self.read_annotations()) != revision:
                raise RuntimeError("conditional revision mismatch")
            return self.write_shapes(shapes)

    def delete_shapes_if_revision(self, ids, revision):
        with self._mutation_lock:
            if digest(self.read_annotations()) != revision:
                raise RuntimeError("conditional revision mismatch")
            return self.delete_shapes(ids)
