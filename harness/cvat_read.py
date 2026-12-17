"""Read-only adapter for scoped, unfiltered, independent CVAT image tasks."""
from hashlib import sha256
import io

from PIL import Image
from pydantic import Field

from harness.contracts import Contract, digest
from harness.geometry import dimensions, validate_shape


class Target(Contract):
    project_id: int = Field(gt=0)
    task_id: int = Field(gt=0)
    organization_id: int | None = Field(default=None, gt=0)


class ImageTask:
    def __init__(self, client, target: Target):
        task = client.tasks.retrieve(target.task_id)
        if (task.id != target.task_id or task.project_id != target.project_id
                or task.organization != target.organization_id or task.mode != "annotation"
                or not 1 <= task.size <= 3000):
            raise ValueError("scope or task mode mismatch")
        meta = task.get_meta()
        if (task.size != meta.size or meta.start_frame != 0 or meta.stop_frame != task.size-1
                or meta.frame_filter or meta.deleted_frames or len(meta.frames) != task.size):
            raise ValueError("filtered, offset or incomplete task")
        self.frames = []
        for frame in meta.frames:
            dimensions(frame.width, frame.height)
            self.frames.append((frame.width, frame.height))
        labels = task.get_labels()
        self.labels = {label.id: label.name for label in labels}
        if not labels or len(self.labels) != len(labels) or len(set(self.labels.values())) != len(labels):
            raise ValueError("ambiguous ontology")
        self.target = target
        self._task = task

    def frame(self, index):
        if type(index) is not int or not 0 <= index < len(self.frames):
            raise ValueError("frame outside task")
        with self._task.get_frame(index, quality="original") as source:
            raw = source.read(32 * 1024**2 + 1)
        if len(raw) > 32 * 1024**2:
            raise ValueError("frame over budget")
        with Image.open(io.BytesIO(raw), formats=["JPEG", "PNG"]) as image:
            if image.size != self.frames[index] or image.mode not in ("RGB", "L"):
                raise ValueError("unexpected image metadata")
            image.load()
            return image.copy(), sha256(raw).hexdigest()

    def annotations(self):
        records = self._task.get_annotations().to_dict()
        if records["tracks"] or records["tags"] or len(records["shapes"]) > 60_000:
            raise ValueError("unsupported annotation set")
        found = set()
        for shape in records["shapes"]:
            index = shape["frame"]
            if (type(index) is not int or not 0 <= index < len(self.frames)
                    or shape.get("rotation", 0) != 0 or shape.get("outside")
                    or shape["label_id"] not in self.labels or shape.get("elements")
                    or type(shape["id"]) is not int or shape["id"] <= 0 or shape["id"] in found):
                raise ValueError("invalid or unsupported shape")
            found.add(shape["id"])
            validate_shape(shape["type"], shape["points"], *self.frames[index])
        return records

    def inventory(self):
        records = self.annotations()
        return {"scope": self.target.model_dump(), "frames": len(self.frames),
                "labels_sha256": digest(self.labels), "shapes": len(records["shapes"]),
                "annotations_sha256": digest(records), "writable": False}
