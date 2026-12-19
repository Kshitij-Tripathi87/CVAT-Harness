from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image

from sentinel.agent.tools import ToolError, ToolRegistry
from sentinel.core.schemas import ContextSnapshot
from sentinel.vision.sam3_backend import (
    Sam3ImageCandidate,
    Sam3TrackedFrame,
    Sam3TrackedObject,
)
from sentinel.vision.sam3_tools import register_sam3_tools


def context() -> ContextSnapshot:
    return ContextSnapshot(
        organization_id="org-1",
        project_id="project-1",
        run_id="run-1",
        task_id=101,
        job_id=202,
        frame_idx=0,
        selection=[],
        ontology_revision="labels-v1",
        annotation_revision="a" * 64,
    )


class FakeSamBackend:
    def __init__(self):
        self.config = SimpleNamespace(max_frames_per_window=8)
        self.image_calls = []
        self.video_calls = []

    def segment_image(self, rgb, *, text_prompt, box_prompt_xyxy, confidence_threshold):
        self.image_calls.append((rgb.shape, text_prompt, box_prompt_xyxy, confidence_threshold))
        mask = np.zeros(rgb.shape[:2], dtype=bool)
        mask[2:5, 4:8] = True
        return [
            Sam3ImageCandidate(
                object_index=0,
                bbox_xyxy=(4, 2, 8, 5),
                score=0.95,
                mask=mask,
            )
        ]

    def track_window(
        self,
        window_dir,
        *,
        frame_count,
        text_prompt,
        prompt_box_xyxy,
        prompt_frame_index,
    ):
        self.video_calls.append((Path(window_dir), frame_count, text_prompt, prompt_box_xyxy, prompt_frame_index))
        mask = np.zeros((10, 12), dtype=bool)
        mask[3:6, 5:9] = True
        return iter([
            Sam3TrackedFrame(
                frame_index=0,
                objects=(
                    Sam3TrackedObject(
                        sam_object_id=7,
                        bbox_xyxy=(5, 3, 9, 6),
                        score=0.91,
                        mask=mask,
                    ),
                ),
            ),
            Sam3TrackedFrame(frame_index=1, objects=()),
        ])


def test_sam_image_tool_dispatches_internally_and_stores_mask_artifact():
    backend = FakeSamBackend()
    registry = ToolRegistry()
    saved = []

    def writer(mask, metadata):
        saved.append((mask.copy(), metadata))
        return f"artifact://mask/{len(saved)}"

    names = register_sam3_tools(
        registry,
        backend,
        frame_loader=lambda task_id, frame_idx: np.zeros((10, 12, 3), dtype=np.uint8),
        mask_writer=writer,
        label_resolver=lambda _ctx: {"vehicle"},
    )
    assert names == ["sam.segment_image"]
    assert registry.get("sam.segment_image").risk == "inference"
    assert "sam.segment_image" in [tool.name for tool in registry.planner_tools()]

    result = registry.dispatch(
        "sam.segment_image",
        {
            "text_prompt": "red vehicle",
            "label_name": "vehicle",
            "confidence_threshold": 0.7,
        },
        context(),
    )

    assert result.task_id == 101
    assert result.frame_idx == 0
    assert len(result.candidates) == 1
    assert result.candidates[0].bbox_xyxy == (4, 2, 8, 5)
    assert result.candidates[0].mask_artifact_ref == "artifact://mask/1"
    assert len(result.candidates[0].mask_sha256) == 64
    assert saved[0][1]["label_name"] == "vehicle"
    assert backend.image_calls[0][1] == "red vehicle"


def test_sam_tool_rejects_label_outside_authoritative_ontology():
    backend = FakeSamBackend()
    registry = ToolRegistry()
    register_sam3_tools(
        registry,
        backend,
        frame_loader=lambda *_: np.zeros((10, 12, 3), dtype=np.uint8),
        mask_writer=lambda *_: "artifact://mask/1",
        label_resolver=lambda _ctx: {"vehicle"},
    )
    with pytest.raises(ToolError, match="not in the active CVAT project ontology"):
        registry.dispatch(
            "sam.segment_image",
            {"text_prompt": "truck", "label_name": "truck"},
            context(),
        )
    assert backend.image_calls == []


def test_video_tool_maps_window_frames_and_sam_ids_to_artifact_refs(tmp_path):
    window = tmp_path / "window-0000"
    window.mkdir()
    for idx in range(2):
        Image.fromarray(np.zeros((10, 12, 3), dtype=np.uint8)).save(window / f"{idx:06d}.jpg")

    backend = FakeSamBackend()
    registry = ToolRegistry()
    saved = []
    def writer(mask, metadata):
        saved.append(metadata)
        return f"artifact://mask/{len(saved)}"

    names = register_sam3_tools(
        registry,
        backend,
        frame_loader=lambda *_: np.zeros((10, 12, 3), dtype=np.uint8),
        mask_writer=writer,
        label_resolver=lambda _ctx: {"vehicle"},
        window_resolver=lambda _ctx, start, end: window,
    )
    assert names == ["sam.segment_image", "sam.track_window"]

    result = registry.dispatch(
        "sam.track_window",
        {
            "frame_start": 0,
            "frame_end": 2,
            "text_prompt": "vehicle",
            "label_name": "vehicle",
        },
        context(),
    )

    assert result.frame_start == 0
    assert result.frame_end == 2
    assert result.frames[0].frame_idx == 0
    assert result.frames[0].objects[0].sam_object_id == 7
    assert result.frames[0].objects[0].mask_artifact_ref == "artifact://mask/1"
    assert result.frames[1].objects == []
    assert saved[-1]["frame_idx"] == 0
    assert saved[-1]["provider"] == "sam3.1-video"
