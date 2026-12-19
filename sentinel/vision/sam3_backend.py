"""Lazy, pinned SAM image/video backend adapters.

The adapter never downloads checkpoints. It validates a local checkpoint pin before
loading SAM and maps provider output to raw-frame, half-open Harness geometry.
SAM video sessions are deliberately bounded to one frame-window directory.
"""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import file_digest
from pathlib import Path
import re
from typing import Any, Iterator

import numpy as np

from sentinel.vision.geometry import mask_to_tight_bbox


class Sam3BackendError(RuntimeError):
    """SAM provider failed, is unavailable, or returned invalid geometry."""


@dataclass(frozen=True)
class Sam3CheckpointPin:
    model_id: str
    version: str
    path: Path
    sha256: str
    source_revision: str
    licence_receipt_id: str
    use_authorized: bool

    def verify(self) -> Path:
        if not self.use_authorized:
            raise Sam3BackendError("SAM licence/use-case approval is required before loading weights")
        if not re.fullmatch(r"[0-9a-f]{64}", self.sha256):
            raise Sam3BackendError("checkpoint pin requires a lowercase SHA-256 digest")
        if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", self.source_revision):
            raise Sam3BackendError("SAM source revision must be an immutable Git commit")
        if not self.licence_receipt_id or len(self.licence_receipt_id) > 128:
            raise Sam3BackendError("a recorded model licence receipt is required")
        path = Path(self.path).expanduser()
        if path.is_symlink() or not path.is_file():
            raise Sam3BackendError("checkpoint must be an existing regular local file, not a symlink")
        with path.open("rb") as stream:
            actual = file_digest(stream, "sha256").hexdigest()
        if actual != self.sha256:
            raise Sam3BackendError("checkpoint SHA-256 does not match the model registry pin")
        return path.resolve(strict=True)


@dataclass(frozen=True)
class Sam3BackendConfig:
    image_checkpoint: Sam3CheckpointPin | None = None
    video_checkpoint: Sam3CheckpointPin | None = None
    device: str = "cuda"
    image_resolution: int = 1008
    max_frames_per_window: int = 128
    max_objects: int = 16
    multiplex_count: int = 16
    output_threshold: float = 0.5
    compile: bool = False

    def __post_init__(self) -> None:
        if self.device not in ("cuda", "cpu"):
            raise ValueError("SAM device must be cuda or cpu")
        if self.image_resolution < 224 or self.image_resolution > 2048:
            raise ValueError("image resolution is outside the supported admission range")
        if not 1 <= self.max_frames_per_window <= 512:
            raise ValueError("SAM window must contain 1–512 frames")
        if not 1 <= self.max_objects <= 128 or not 1 <= self.multiplex_count <= 128:
            raise ValueError("SAM object capacity must be between 1 and 128")
        if not 0.0 <= self.output_threshold <= 1.0:
            raise ValueError("output threshold must be in [0, 1]")


@dataclass(frozen=True)
class Sam3ImageCandidate:
    object_index: int
    bbox_xyxy: tuple[int, int, int, int]
    score: float
    mask: np.ndarray


@dataclass(frozen=True)
class Sam3TrackedObject:
    sam_object_id: int
    bbox_xyxy: tuple[int, int, int, int]
    score: float
    mask: np.ndarray


@dataclass(frozen=True)
class Sam3TrackedFrame:
    frame_index: int
    objects: tuple[Sam3TrackedObject, ...]


def _as_numpy(value: Any) -> np.ndarray:
    """Convert torch/numpy provider tensors without importing torch at module load."""
    if hasattr(value, "detach"):
        value = value.detach()
    if hasattr(value, "cpu"):
        value = value.cpu()
    if hasattr(value, "numpy"):
        value = value.numpy()
    return np.asarray(value)


def _normalize_masks(value: Any, height: int, width: int) -> np.ndarray:
    masks = _as_numpy(value)
    if masks.size == 0:
        return np.zeros((0, height, width), dtype=bool)
    if masks.ndim == 4 and masks.shape[1] == 1:
        masks = masks[:, 0]
    if masks.ndim == 2:
        masks = masks[None, ...]
    if masks.ndim != 3 or masks.shape[1:] != (height, width):
        raise Sam3BackendError(
            f"SAM returned masks with shape {masks.shape}; expected N x {height} x {width}"
        )
    return masks > 0


def _score_list(value: Any, count: int) -> list[float]:
    if value is None:
        return [0.0] * count
    raw = _as_numpy(value).reshape(-1)
    if raw.size != count:
        raise Sam3BackendError("SAM score count does not match mask count")
    return [float(x) for x in raw]


def _positive_prompt_box(box_xyxy: tuple[int, int, int, int], width: int, height: int) -> list[list[float]]:
    x1, y1, x2, y2 = box_xyxy
    if not (0 <= x1 < x2 <= width and 0 <= y1 < y2 <= height):
        raise ValueError("prompt box is outside the raw frame")
    # Official video predictor expects relative centre-x, centre-y, width, height.
    return [[
        ((x1 + x2) / 2.0) / width,
        ((y1 + y2) / 2.0) / height,
        (x2 - x1) / width,
        (y2 - y1) / height,
    ]]


class Sam3Backend:
    """SAM 3 image + SAM 3.1 video provider behind the Harness boundary.

    Heavy imports and GPU allocations happen only when load_* is called. A caller
    may construct the backend in a no-SAM/no-VLM runtime without loading either.
    """

    def __init__(self, config: Sam3BackendConfig):
        self.config = config
        self._image_model = None
        self._image_processor = None
        self._video_predictor = None
        self._video_session_ids: set[str] = set()

    def load_image(self, *, builder=None, processor_factory=None) -> None:
        pin = self.config.image_checkpoint
        if pin is None:
            raise Sam3BackendError("SAM image checkpoint is not configured")
        checkpoint = pin.verify()
        try:
            if builder is None:
                from sam3.model_builder import build_sam3_image_model
                builder = build_sam3_image_model
            if processor_factory is None:
                from sam3.model.sam3_image_processor import Sam3Processor
                processor_factory = Sam3Processor
            model = builder(
                device=self.config.device,
                eval_mode=True,
                checkpoint_path=str(checkpoint),
                load_from_HF=False,
                enable_segmentation=True,
            )
            self._image_model = model
            self._image_processor = processor_factory(
                model,
                resolution=self.config.image_resolution,
                device=self.config.device,
                confidence_threshold=self.config.output_threshold,
            )
        except Sam3BackendError:
            raise
        except Exception as exc:
            self._image_model = None
            self._image_processor = None
            raise Sam3BackendError(f"SAM image model could not be loaded ({type(exc).__name__})") from None

    def segment_image(
        self,
        rgb: np.ndarray,
        *,
        text_prompt: str | None = None,
        box_prompt_xyxy: tuple[int, int, int, int] | None = None,
        confidence_threshold: float | None = None,
    ) -> list[Sam3ImageCandidate]:
        if self._image_processor is None:
            raise Sam3BackendError("SAM image provider is not loaded")
        if (
            not isinstance(rgb, np.ndarray)
            or rgb.dtype != np.uint8
            or rgb.ndim != 3
            or rgb.shape[2] != 3
        ):
            raise ValueError("SAM image input must be H x W x 3 RGB uint8")
        prompt = text_prompt.strip() if text_prompt is not None else None
        if prompt is not None and (not prompt or len(prompt) > 256):
            raise ValueError("SAM text prompt must contain 1–256 characters")
        if prompt is None and box_prompt_xyxy is None:
            raise ValueError("SAM image segmentation requires a text or box prompt")
        threshold = (
            self.config.output_threshold
            if confidence_threshold is None
            else float(confidence_threshold)
        )
        if not 0.0 <= threshold <= 1.0:
            raise ValueError("confidence threshold must be in [0, 1]")
        normalized_box = None
        if box_prompt_xyxy is not None:
            height, width = rgb.shape[:2]
            normalized_box = _positive_prompt_box(box_prompt_xyxy, width, height)[0]

        try:
            from PIL import Image

            state = self._image_processor.set_image(Image.fromarray(rgb, mode="RGB"))
            if prompt is not None:
                state = self._image_processor.set_text_prompt(prompt=prompt, state=state)
            if normalized_box is not None:
                state = self._image_processor.add_geometric_prompt(
                    box=normalized_box, label=True, state=state
                )
            state = state if state is not None else {}
            height, width = rgb.shape[:2]
            masks = _normalize_masks(state.get("masks", []), height, width)
            scores = _score_list(state.get("scores"), len(masks))
            results = []
            for index, (mask, score) in enumerate(zip(masks, scores, strict=True)):
                if score < threshold or not mask.any():
                    continue
                bbox = mask_to_tight_bbox(mask)
                results.append(
                    Sam3ImageCandidate(
                        object_index=index,
                        bbox_xyxy=bbox,
                        score=score,
                        mask=mask.copy(),
                    )
                )
            return results
        except Sam3BackendError:
            raise
        except Exception as exc:
            raise Sam3BackendError(f"SAM image inference failed ({type(exc).__name__})") from None

    def load_video(self, *, builder=None) -> None:
        pin = self.config.video_checkpoint
        if pin is None:
            raise Sam3BackendError("SAM 3.1 video checkpoint is not configured")
        if self.config.device != "cuda":
            raise Sam3BackendError(
                "The selected SAM 3.1 video predictor requires CUDA; choose another approved CPU segmenter"
            )
        checkpoint = pin.verify()
        try:
            if builder is None:
                from sam3.model_builder import build_sam3_predictor
                builder = build_sam3_predictor
            # FlashAttention 3 is optional. Start with the broadly supported path
            # and qualify compile/FA3 separately on the actual worker image.
            self._video_predictor = builder(
                checkpoint_path=str(checkpoint),
                version="sam3.1",
                compile=self.config.compile,
                warm_up=False,
                max_num_objects=self.config.max_objects,
                multiplex_count=self.config.multiplex_count,
                use_fa3=False,
                use_rope_real=True,
                async_loading_frames=True,
            )
        except Exception as exc:
            self._video_predictor = None
            raise Sam3BackendError(f"SAM 3.1 video model could not be loaded ({type(exc).__name__})") from None

    @staticmethod
    def _window_frames(window_dir: Path, expected_count: int, max_count: int) -> list[Path]:
        directory = Path(window_dir).expanduser()
        if directory.is_symlink() or not directory.is_dir():
            raise ValueError("video window must be a local directory of extracted frames")
        frames = sorted(
            p for p in directory.iterdir()
            if p.is_file() and p.suffix.lower() in {".jpg", ".jpeg", ".png"}
        )
        if not 1 <= len(frames) <= max_count or len(frames) != expected_count:
            raise ValueError("video window frame count is outside the admitted bound or does not match")
        return frames

    def track_window(
        self,
        window_dir: str | Path,
        *,
        frame_count: int,
        text_prompt: str | None = None,
        prompt_box_xyxy: tuple[int, int, int, int] | None = None,
        prompt_frame_index: int = 0,
        max_frames: int | None = None,
    ) -> Iterator[Sam3TrackedFrame]:
        """Propagate one prompt inside a bounded extracted-frame directory.

        The caller converts global frame indexes to/from this window. SAM session
        IDs are temporary; Harness track IDs must be assigned by the caller.
        """
        if self._video_predictor is None:
            raise Sam3BackendError("SAM 3.1 video provider is not loaded")
        files = self._window_frames(
            Path(window_dir), frame_count, self.config.max_frames_per_window
        )
        if not 0 <= prompt_frame_index < frame_count:
            raise ValueError("prompt frame is outside the window")
        if text_prompt is None and prompt_box_xyxy is None:
            raise ValueError("video tracking requires a text or positive box prompt")
        if text_prompt is not None and (not text_prompt.strip() or len(text_prompt) > 256):
            raise ValueError("text prompt must contain 1–256 characters")
        if max_frames is not None and not 1 <= max_frames <= frame_count:
            raise ValueError("max_frames must be within the selected window")

        session_id = None
        try:
            opened = self._video_predictor.handle_request(
                {"type": "start_session", "resource_path": str(Path(window_dir).resolve())}
            )
            session_id = str(opened["session_id"])
            self._video_session_ids.add(session_id)
            prompt = {
                "type": "add_prompt",
                "session_id": session_id,
                "frame_index": prompt_frame_index,
            }
            if text_prompt:
                prompt["text"] = text_prompt
            if prompt_box_xyxy is not None:
                # SAM's video API uses normalised centre-x/centre-y/width/height.
                height, width = self._read_frame_size(files[prompt_frame_index])
                prompt["bounding_boxes"] = _positive_prompt_box(
                    prompt_box_xyxy, width, height
                )
                prompt["bounding_box_labels"] = [1]
            self._video_predictor.handle_request(prompt)
            stream_request = {
                "type": "propagate_in_video",
                "session_id": session_id,
                "propagation_direction": "forward",
                "start_frame_index": prompt_frame_index,
                "max_frame_num_to_track": (
                    max_frames - 1 if max_frames is not None else frame_count - 1
                ),
                "evict_cached_frame_outputs": True,
                "output_prob_thresh": self.config.output_threshold,
            }
            frame_sizes = [self._read_frame_size(frame) for frame in files]
            for item in self._video_predictor.handle_stream_request(stream_request):
                index = int(item["frame_index"])
                if not 0 <= index < frame_count:
                    raise Sam3BackendError("SAM returned a frame outside the active window")
                output = item.get("outputs") or {}
                width, height = frame_sizes[index]
                masks = _normalize_masks(
                    output.get("out_binary_masks", []), height, width
                )
                object_ids = _as_numpy(output.get("out_obj_ids", [])).reshape(-1)
                scores = _score_list(output.get("out_probs"), len(masks))
                if len(object_ids) != len(masks):
                    raise Sam3BackendError("SAM object ID count does not match mask count")
                objects = []
                for object_id, mask, score in zip(object_ids, masks, scores, strict=True):
                    if not mask.any() or score < self.config.output_threshold:
                        continue
                    objects.append(
                        Sam3TrackedObject(
                            sam_object_id=int(object_id),
                            bbox_xyxy=mask_to_tight_bbox(mask),
                            score=score,
                            mask=mask.copy(),
                        )
                    )
                yield Sam3TrackedFrame(frame_index=index, objects=tuple(objects))
        except Sam3BackendError:
            raise
        except Exception as exc:
            raise Sam3BackendError(f"SAM video propagation failed ({type(exc).__name__})") from None
        finally:
            if session_id is not None:
                try:
                    self._video_predictor.handle_request(
                        {"type": "close_session", "session_id": session_id}
                    )
                finally:
                    self._video_session_ids.discard(session_id)

    @staticmethod
    def _read_frame_size(path: Path) -> tuple[int, int]:
        from PIL import Image

        with Image.open(path) as image:
            width, height = image.size
        return width, height

    def close(self) -> None:
        """Close any leaked video sessions and release provider references."""
        predictor = self._video_predictor
        if predictor is not None:
            for session_id in tuple(self._video_session_ids):
                try:
                    predictor.handle_request({"type": "close_session", "session_id": session_id})
                finally:
                    self._video_session_ids.discard(session_id)
            shutdown = getattr(predictor, "shutdown", None)
            if callable(shutdown):
                shutdown()
        self._video_predictor = None
        self._image_processor = None
        self._image_model = None
