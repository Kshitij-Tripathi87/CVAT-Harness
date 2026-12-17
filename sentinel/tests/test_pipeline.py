import numpy as np

from sentinel.core.schemas import CvatTarget, TaskSpec
from sentinel.synth.generator import generate_scene
from sentinel.vision.pipeline import run_frames


def spec(scenario="clear_eo"):
    return TaskSpec(
        cvat=CvatTarget(edition="community", server_url="http://127.0.0.1:8080", project_id=1, task_id=1),
        scenario=scenario, mode="SUPERVISED", target_labels=["person"],
    )


def frames(scenario="clear_eo", n=5):
    return [f.image for f in generate_scene(scenario, 1, length=n)]


def test_pipeline_raw_coordinates_and_digests():
    raw = frames()
    proposals, events = run_frames(raw, spec())
    assert events and all(p.source_tag == "agent_draft" for p in proposals)
    for p in proposals:
        h, w = raw[p.frame_idx].shape[:2]
        x1, y1, x2, y2 = p.bbox_xyxy
        assert 0 <= x1 < x2 <= w and 0 <= y1 < y2 <= h
        assert len(p.frame_digest) == 64


def test_pipeline_bands_are_review_only():
    proposals, _ = run_frames(frames(), spec())
    assert {p.route for p in proposals} <= {"REVIEW_HIGH", "REVIEW_MID", "REVIEW_LOW"}


def test_pipeline_is_deterministic():
    a, ea = run_frames(frames(), spec())
    b, eb = run_frames(frames(), spec())
    assert [p.model_dump() for p in a] == [p.model_dump() for p in b]
    assert ea == eb


def test_pipeline_handles_thermal():
    proposals, _ = run_frames(frames("infrared_thermal"), spec("infrared_thermal"))
    assert all(p.frame_digest for p in proposals)