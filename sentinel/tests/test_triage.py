from sentinel.configs import load
from sentinel.core.schemas import Proposal
from sentinel.core.triage import (
    is_shape_protected,
    score_and_route,
    should_trip_delta_breaker,
)

D = "b" * 64


def prop(**kw):
    base = dict(object_id="o1", frame_idx=0, label="person", bbox_xyxy=(1, 1, 9, 9),
                det_conf=0.9, sam_iou=0.9, geom_score=0.9, frame_digest=D)
    return Proposal(**{**base, **kw})


def test_bands_never_auto_commit():
    sc = load("scenarios")
    high = score_and_route(prop(), sc["scenarios"]["clear_eo"], sc["defaults"])
    low = score_and_route(prop(det_conf=0.1, sam_iou=0.1, geom_score=0.1), sc["scenarios"]["clear_eo"], sc["defaults"])
    assert high.route == "REVIEW_HIGH"
    assert low.route == "REVIEW_LOW"
    assert {high.route, low.route} <= {"REVIEW_HIGH", "REVIEW_MID", "REVIEW_LOW"}


def test_retry_cap_downgrades():
    sc = load("scenarios")
    p = score_and_route(prop(retries=3, det_conf=0.4, sam_iou=0.4), sc["scenarios"]["clear_eo"], sc["defaults"])
    assert p.route == "REVIEW_LOW" and "max_retries_exhausted" in p.flags


def test_delta_breaker():
    assert should_trip_delta_breaker(10, 20, False)[0]
    assert not should_trip_delta_breaker(10, 12, False)[0]
    assert not should_trip_delta_breaker(10, 200, True)[0]  # scene cut
    assert not should_trip_delta_breaker(0, 99, False)[0]


def test_human_locks():
    assert is_shape_protected({"source": "human_verified"})
    assert is_shape_protected({"verified": True})
    assert not is_shape_protected({"source": "agent_draft"})