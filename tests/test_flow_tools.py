from __future__ import annotations

import numpy as np
import pytest

from sentinel.agent.tools import ToolError, ToolRegistry
from sentinel.core.schemas import ContextSnapshot
from sentinel.vision.flow_tools import register_optical_flow_tool


def context(frame=1):
    return ContextSnapshot(
        organization_id="org-1",
        project_id="project-1",
        run_id="run-1",
        task_id=10,
        job_id=20,
        frame_idx=frame,
        selection=[],
        ontology_revision="labels-v1",
        annotation_revision="a" * 64,
    )


def rgb():
    return np.zeros((32, 40, 3), dtype=np.uint8)


def test_optical_flow_tool_stores_a_scoped_mask_artifact(monkeypatch):
    import sentinel.vision.optical_flow as flow

    def field(dx):
        result = np.zeros((32, 40, 2), dtype=np.float32)
        result[..., 0] = dx
        return result

    items = [field(2.0), field(-2.0)]
    monkeypatch.setattr(flow.cv2, "calcOpticalFlowFarneback", lambda *_a, **_k: items.pop(0))
    previous_mask = np.zeros((32, 40), dtype=bool)
    previous_mask[10:20, 6:14] = True
    saved = []
    registry = ToolRegistry()

    register_optical_flow_tool(
        registry,
        frame_loader=lambda _task, _frame: rgb(),
        mask_loader=lambda _ref, _ctx: previous_mask,
        mask_writer=lambda mask, metadata: (saved.append((mask.copy(), metadata)) or "artifact://flow/1"),
    )
    result = registry.dispatch(
        "track.optical_flow",
        {
            "previous_frame_idx": 0,
            "current_frame_idx": 1,
            "mask_artifact_ref": "artifact://mask/0",
        },
        context(frame=1),
    )
    assert result.abstained is False
    assert result.bbox_xyxy == (8, 10, 16, 20)
    assert result.propagated_mask_artifact_ref == "artifact://flow/1"
    assert saved[0][1]["organization_id"] == "org-1"
    assert saved[0][1]["project_id"] == "project-1"
    assert saved[0][1]["run_id"] == "run-1"


def test_optical_flow_tool_rejects_wrong_active_frame_before_reading_media():
    registry = ToolRegistry()
    called = []
    register_optical_flow_tool(
        registry,
        frame_loader=lambda *_: (called.append(True) or rgb()),
        mask_loader=lambda *_: np.ones((32, 40), dtype=bool),
        mask_writer=lambda *_: "artifact://flow/1",
    )
    with pytest.raises(ToolError, match="active CVAT context"):
        registry.dispatch(
            "track.optical_flow",
            {
                "previous_frame_idx": 0,
                "current_frame_idx": 1,
                "mask_artifact_ref": "artifact://mask/0",
            },
            context(frame=2),
        )
    assert called == []


@pytest.mark.parametrize(("previous", "current", "reason"), [
    ("visible", "fully_occluded", "fully_occluded"),
    ("visible", "uncertain", "uncertain"),
    ("visible", "outside", "outside"),
    ("fully_occluded", "visible", "fresh_seed_required"),
    ("outside", "visible", "fresh_seed_required"),
])
def test_visibility_break_abstains_before_media_access(previous, current, reason):
    def unexpected(*args):
        pytest.fail("visibility hold touched media")

    registry = ToolRegistry()
    register_optical_flow_tool(
        registry, frame_loader=unexpected, mask_loader=unexpected, mask_writer=unexpected
    )
    output = registry.dispatch("track.optical_flow", {
        "previous_frame_idx": 0, "current_frame_idx": 1, "mask_artifact_ref": "seed",
        "previous_visibility": previous, "current_visibility": current,
    }, context())
    assert output.abstained and output.review_required
    assert output.reason == reason
    assert output.bbox_xyxy is None and output.propagated_mask_artifact_ref is None
    assert output.forward_backward_error is None
    assert not output.identity_verified and not output.exit_verified
