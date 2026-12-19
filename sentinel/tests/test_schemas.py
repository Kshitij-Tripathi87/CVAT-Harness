import pytest
from pydantic import ValidationError

from sentinel.core.schemas import CvatTarget, Proposal, TaskSpec, VlmVerdict, digest

D = "a" * 64


def target(**kw):
    base = dict(edition="community", server_url="http://127.0.0.1:8080", project_id=2, task_id=3)
    return CvatTarget(**{**base, **kw})


def test_loopback_only():
    with pytest.raises(ValidationError):
        target(server_url="http://10.0.0.5:8080")  # plain HTTP is loopback-only
    private = target(server_url="https://cvat-harness.internal.example")
    assert not private.is_loopback
    assert target().is_loopback


def test_community_rejects_organization():
    with pytest.raises(ValidationError):
        target(organization_id=7)
    assert target(edition="enterprise", organization_id=7).organization_id == 7


def test_spec_rejects_backwards_range():
    with pytest.raises(ValidationError):
        TaskSpec(
            cvat=target(), scenario="clear_eo", mode="SUPERVISED",
            target_labels=["person"], frame_start=100, frame_end=50,
        )


def test_spec_rejects_unknown_field():
    with pytest.raises(ValidationError):
        TaskSpec(cvat=target(), scenario="clear_eo", mode="SUPERVISED",
                 target_labels=["person"], sneaky=True)


def test_spec_cannot_overwrite_human():
    with pytest.raises(ValidationError):
        TaskSpec(cvat=target(), scenario="clear_eo", mode="SUPERVISED",
                 target_labels=["person"], allow_overwrite_human=True)


def prop(**kw):
    base = dict(object_id="o1", frame_idx=0, label="person", bbox_xyxy=(10, 10, 30, 40),
                det_conf=0.9, sam_iou=0.8, geom_score=0.9, frame_digest=D)
    return Proposal(**{**base, **kw})


def test_proposal_rejects_empty_box():
    with pytest.raises(ValidationError):
        prop(bbox_xyxy=(30, 10, 30, 40))
    with pytest.raises(ValidationError):
        prop(bbox_xyxy=(10, 40, 30, 10))


def test_proposal_is_immutable():
    p = prop()
    with pytest.raises(ValidationError):
        p.det_conf = 0.1


def test_proposal_source_tag_is_fixed():
    with pytest.raises(ValidationError):
        prop(source_tag="human")


def test_verdict_points_must_be_normalized():
    ok = VlmVerdict(object_id="o1", frame_idx=0, decision="ACCEPT", reason="r",
                    positive_points_norm=[(0.5, 0.5)], confidence=0.9)
    assert ok.decision == "ACCEPT"
    with pytest.raises(ValidationError):
        VlmVerdict(object_id="o1", frame_idx=0, decision="ACCEPT", reason="r",
                   positive_points_norm=[(1.5, 0.5)], confidence=0.9)


def test_digest_is_canonical():
    assert digest({"b": 1, "a": 2}) == digest({"a": 2, "b": 1})
    assert digest({"a": 1}) != digest({"a": 2})