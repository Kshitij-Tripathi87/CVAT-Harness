"""Direct tool adapter reusing the branch's pinned SAM3/SAM3.1 backend."""
from hashlib import file_digest
from pathlib import Path
import numpy as np

from sentinel.vision.sam3_backend import Sam3Backend, Sam3BackendConfig, Sam3CheckpointPin


def sha256_file(path: Path) -> str:
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


class PortableSam3:
    def __init__(self, backend, checkpoint_digest):
        self.backend = backend
        self.checkpoint_digest = checkpoint_digest

    @classmethod
    def load(cls, pin: Sam3CheckpointPin):
        pin.verify()
        import torch
        if not torch.cuda.is_available() or torch.cuda.device_count() != 1:
            raise RuntimeError("Expose exactly one CUDA GPU to this worker")
        backend = Sam3Backend(Sam3BackendConfig(video_checkpoint=pin,
                                               max_frames_per_window=300, max_objects=16))
        backend.load_video()
        return cls(backend, pin.sha256)

    def stream(self, directory, label):
        from PIL import Image
        paths = sorted(directory.glob("*.jpg"))
        with Image.open(paths[0]) as first:
            w, h = first.size
        try:
            stream = self.backend.track_window(directory, frame_count=len(paths), text_prompt=label)
            try:
                for frame in stream:
                    ids = np.asarray([obj.sam_object_id for obj in frame.objects], dtype=np.int64)
                    masks = (np.stack([obj.mask for obj in frame.objects]) if frame.objects
                             else np.zeros((0, h, w), dtype=bool))
                    yield frame.frame_index, ids, masks
            finally:
                stream.close()
        finally:
            self.backend.close()
