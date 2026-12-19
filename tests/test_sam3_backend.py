from __future__ import annotations

from hashlib import sha256
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from sentinel.vision.sam3_backend import (
    Sam3Backend,
    Sam3BackendConfig,
    Sam3BackendError,
    Sam3CheckpointPin,
)


def checkpoint_pin(path: Path, *, use_authorized: bool = True) -> Sam3CheckpointPin:
    payload = b"fixture-checkpoint-not-a-real-model"
    path.write_bytes(payload)
    return Sam3CheckpointPin(
        model_id="sam3-fixture",
        version="fixture-v1",
        path=path,
        sha256=sha256(payload).hexdigest(),
        source_revision="a" * 40,
        licence_receipt_id="fixture-licence-review",
        use_authorized=use_authorized,
    )


class FakeImageProcessor:
    def __init__(self, model, *, resolution, device, confidence_threshold):
        self.model = model
        self.resolution = resolution
        self.device = device
        self.confidence_threshold = confidence_threshold

    def set_image(self, image):
        return {"width": image.width, "height": image.height}

    def set_text_prompt(self, *, prompt, state):
        state["prompt"] = prompt
        state["masks"] = np.zeros((2, 1, state["height"], state["width"]), dtype=bool)
        state["masks"][0, 0, 2:6, 3:8] = True
        state["masks"][1, 0, 1:3, 1:3] = True
        state["scores"] = np.asarray([0.93, 0.2], dtype=np.float32)
        return state

    def add_geometric_prompt(self, *, box, label, state):
        state["box_prompt"] = box
        state["box_label"] = label
        height, width = state["height"], state["width"]
        state["masks"] = np.zeros((1, 1, height, width), dtype=bool)
        state["masks"][0, 0, 2:6, 3:8] = True
        state["scores"] = np.asarray([0.94], dtype=np.float32)
        return state


def test_checkpoint_pin_requires_authorization_and_exact_digest(tmp_path):
    path = tmp_path / "sam3.pt"
    pin = checkpoint_pin(path, use_authorized=False)
    with pytest.raises(Sam3BackendError, match="licence"):
        pin.verify()

    bad = Sam3CheckpointPin(
        model_id=pin.model_id,
        version=pin.version,
        path=path,
        sha256="0" * 64,
        source_revision=pin.source_revision,
        licence_receipt_id=pin.licence_receipt_id,
        use_authorized=True,
    )
    with pytest.raises(Sam3BackendError, match="does not match"):
        bad.verify()


def test_image_backend_loads_only_pinned_local_checkpoint_and_converts_masks(tmp_path):
    path = tmp_path / "sam3-image.pt"
    pin = checkpoint_pin(path)
    backend = Sam3Backend(Sam3BackendConfig(image_checkpoint=pin, device="cpu"))
    calls = {}

    def builder(**kwargs):
        calls.update(kwargs)
        return object()

    backend.load_image(builder=builder, processor_factory=FakeImageProcessor)
    assert calls["checkpoint_path"] == str(path.resolve())
    assert calls["load_from_HF"] is False
    assert calls["eval_mode"] is True

    rgb = np.zeros((10, 12, 3), dtype=np.uint8)
    result = backend.segment_image(rgb, text_prompt="red vehicle")

    assert len(result) == 1  # low-score candidate is filtered
    assert result[0].bbox_xyxy == (3, 2, 8, 6)
    assert result[0].score == pytest.approx(0.93)
    assert result[0].mask.shape == (10, 12)
    assert result[0].mask.dtype == np.bool_


def test_image_backend_supports_visual_box_prompt_without_text(tmp_path):
    path = tmp_path / "sam3-image.pt"
    backend = Sam3Backend(
        Sam3BackendConfig(image_checkpoint=checkpoint_pin(path), device="cpu")
    )
    backend.load_image(builder=lambda **kwargs: object(), processor_factory=FakeImageProcessor)
    rgb = np.zeros((10, 20, 3), dtype=np.uint8)

    result = backend.segment_image(rgb, box_prompt_xyxy=(2, 1, 12, 9))
    assert result
    with pytest.raises(ValueError, match="outside"):
        backend.segment_image(rgb, box_prompt_xyxy=(-1, 1, 12, 9))


class FakeVideoPredictor:
    def __init__(self):
        self.requests = []
        self.closed = []

    def handle_request(self, request):
        self.requests.append(request)
        if request["type"] == "start_session":
            return {"session_id": "fixture-session"}
        return {"is_success": True}

    def handle_stream_request(self, request):
        self.requests.append(request)
        for frame_idx in range(2):
            masks = np.zeros((2, 10, 12), dtype=bool)
            masks[0, 2:6, 3 + frame_idx:8 + frame_idx] = True
            masks[1, 0:2, 0:2] = True
            yield {
                "frame_index": frame_idx,
                "outputs": {
                    "out_binary_masks": masks,
                    "out_obj_ids": np.asarray([9, 12]),
                    "out_probs": np.asarray([0.94, 0.81]),
                },
            }


def test_video_backend_uses_bounded_window_maps_masks_and_closes_session(tmp_path):
    directory = tmp_path / "window-0000"
    directory.mkdir()
    for i in range(2):
        Image.fromarray(np.zeros((10, 12, 3), dtype=np.uint8)).save(directory / f"{i:06d}.jpg")

    path = tmp_path / "sam3.1-video.pt"
    backend = Sam3Backend(
        Sam3BackendConfig(video_checkpoint=checkpoint_pin(path), max_frames_per_window=2)
    )
    fake = FakeVideoPredictor()
    captured = {}

    def builder(**kwargs):
        captured.update(kwargs)
        return fake

    backend.load_video(builder=builder)
    assert captured["checkpoint_path"] == str(path.resolve())
    assert captured["version"] == "sam3.1"
    assert captured["use_fa3"] is False

    results = list(
        backend.track_window(
            directory,
            frame_count=2,
            text_prompt="vehicle",
            prompt_box_xyxy=(3, 2, 8, 6),
            prompt_frame_index=0,
        )
    )
    assert [frame.frame_index for frame in results] == [0, 1]
    assert [obj.sam_object_id for obj in results[0].objects] == [9, 12]
    assert results[0].objects[0].bbox_xyxy == (3, 2, 8, 6)
    assert fake.requests[0]["type"] == "start_session"
    assert fake.requests[1]["type"] == "add_prompt"
    assert fake.requests[1]["bounding_box_labels"] == [1]
    assert fake.requests[-1]["type"] == "close_session"


def test_video_backend_rejects_window_larger_than_budget_before_start(tmp_path):
    directory = tmp_path / "window"
    directory.mkdir()
    for i in range(2):
        Image.fromarray(np.zeros((8, 8, 3), dtype=np.uint8)).save(directory / f"{i:06d}.png")

    path = tmp_path / "sam3.1-video.pt"
    backend = Sam3Backend(
        Sam3BackendConfig(video_checkpoint=checkpoint_pin(path), max_frames_per_window=1)
    )
    fake = FakeVideoPredictor()
    backend.load_video(builder=lambda **kwargs: fake)

    with pytest.raises(ValueError, match="window"):
        list(backend.track_window(directory, frame_count=2, text_prompt="car"))
    assert fake.requests == []
