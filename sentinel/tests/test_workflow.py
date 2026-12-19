"""End-to-end controller tests: voice -> describe -> annotate -> verify.

The VLM and the perception tool are deterministic fixtures; the CVAT side is
the repository's fake adapter. This proves the *completion logic*, not model
quality. Live model/CVAT evidence is tracked in docs/workflow-evidence.md.
"""

import numpy as np
import pytest

from sentinel.agent.workflow import (
    CoverageReport,
    WorkflowResult,
    annotate_units,
    apply_and_verify,
    describe_frame,
    partial_approval,
)
from sentinel.bridge.adapters import adapter_for
from sentinel.core.ledger import Ledger
from sentinel.core.schemas import ContextSnapshot, CvatTarget
from sentinel.core.writeback import MutationService
from sentinel.tests.fakes import FakeClient, FakeTask


def snapshot(**kw):
    base = dict(task_id=3, frame_idx=5, selection=["shape_7"], ontology_revision="onto-v1",
                annotation_revision="a" * 64)
    return ContextSnapshot(**{**base, **kw})


class FixtureVlm:
    """Deterministic stand-in for a VLM; records what it was asked."""

    def __init__(self, observations=("two components visible",), uncertainty=("left component occluded",)):
        self.observations = list(observations)
        self.uncertainty = list(uncertainty)
        self.calls = []

    def complete_json(self, system, user, schema):
        self.calls.append((system, user, schema.__name__))
        return schema(observations=self.observations, uncertainty=self.uncertainty)


def test_describe_is_read_only_and_bound_to_snapshot():
    vlm = FixtureVlm()
    desc = describe_frame(vlm, snapshot(), "frame#5.png sha256=...", ["person", "vehicle_wheeled"])
    assert desc.frame_idx == 5 and desc.existing_annotations == ["person", "vehicle_wheeled"]
    assert desc.uncertainty and desc.snapshot_digest
    assert vlm.calls and "existing CVAT labels" in vlm.calls[0][1]


# -- annotate: completion is decided by the controller ----------------------
def test_empty_frame_without_coverage_is_partial_not_success():
    empty = [np.zeros((64, 64, 3), np.uint8)]
    r = annotate_units(snapshot(), empty, lambda f, s: ([], ["no objects"]), spec=None,
                       coverage=None, budget_units=10)
    assert r.outcome == "partial" and r.reason == "no_coverage_check"
    assert r.unresolved == 1


def test_empty_frame_with_complete_coverage_and_no_misses_is_review_ready():
    empty = [np.zeros((64, 64, 3), np.uint8)]
    cov = CoverageReport(checked_regions=4, planned_regions=4, method="tiles-4x-with-overlap")
    r = annotate_units(snapshot(), empty, lambda f, s: ([], []), spec=None,
                       coverage=cov, budget_units=10)
    assert r.outcome == "review_ready"


def test_coverage_that_finds_a_miss_is_partial():
    empty = [np.zeros((64, 64, 3), np.uint8)]
    cov = CoverageReport(checked_regions=4, planned_regions=4, missed_objects=1, method="tiles")
    r = annotate_units(snapshot(), empty, lambda f, s: ([], []), spec=None,
                       coverage=cov, budget_units=10)
    assert r.outcome == "partial" and r.reason == "coverage_found_misses"


def test_incomplete_coverage_is_partial():
    empty = [np.zeros((64, 64, 3), np.uint8)]
    cov = CoverageReport(checked_regions=2, planned_regions=4, method="tiles")
    assert annotate_units(snapshot(), empty, lambda f, s: ([], []), spec=None,
                          coverage=cov, budget_units=10).outcome == "partial"


def test_units_over_budget_preserve_the_gap():
    frames = [np.zeros((8, 8, 3), np.uint8)] * 5
    r = annotate_units(snapshot(), frames, lambda f, s: ([], []), spec=None,
                       coverage=None, budget_units=3)
    assert r.outcome == "partial" and r.unresolved == 2


def test_no_frames_needs_clarification():
    assert annotate_units(snapshot(), [], lambda f, s: ([], []), spec=None,
                          coverage=None, budget_units=10).outcome == "clarify"


@pytest.fixture()
def cvat(tmp_path):
    task = FakeTask()
    adapter = adapter_for(FakeClient(task), CvatTarget(edition="community",
                                                      server_url="http://127.0.0.1:8080",
                                                      project_id=2, task_id=3))
    ledger = Ledger(tmp_path / "l.db")
    yield adapter, ledger, MutationService(adapter, ledger, "s1"), task
    ledger.close()


def item(oid="o1"):
    return {"object_id": oid, "frame_idx": 0, "label_id": 1, "bbox_xyxy": [1, 1, 5, 5]}


# -- verify: the outcome comes from the readback ----------------------------
def test_apply_and_verify_verified(cvat):
    _, ledger, svc, task = cvat
    ledger.stage("s1", item())
    svc.approve("o1", base_revision="rev-1")
    outcome, receipt = apply_and_verify(svc, [item()], {}, "rev-1")
    assert outcome == "verified" and receipt["written"] == 1 and task.shapes


def test_apply_and_verify_lost_response_needs_reconciliation(cvat):
    _, ledger, svc, _ = cvat
    ledger.stage("s1", item())
    svc.approve("o1", base_revision="rev-1")
    svc.adapter.write_shapes = lambda shapes: (_ for _ in ()).throw(TimeoutError("reset"))
    outcome, receipt = apply_and_verify(svc, [item()], {}, "rev-1")
    assert outcome == "reconciliation" and "unknown" in receipt["reason"]
    # and a retry is held
    again, reason = apply_and_verify(svc, [item()], {}, "rev-1")
    assert again == "reconciliation" and "reconcile first" in reason["reason"]


def test_apply_and_verify_stale_revision_is_failure_without_write(cvat):
    _, ledger, svc, task = cvat
    ledger.stage("s1", item())
    svc.approve("o1", base_revision="rev-1")
    outcome, reason = apply_and_verify(svc, [item()], {}, "rev-2")
    assert outcome == "failed" and "stale revision" in reason["reason"]
    assert task.shapes == []


def test_apply_and_verify_wrong_geometry_is_reconciliation(cvat):
    _, ledger, svc, task = cvat
    ledger.stage("s1", item())
    svc.approve("o1", base_revision="rev-1")

    def shifted(shapes):
        task.update_annotations({"shapes": [{**s, "points": [p + 2 for p in s["points"]]} for s in shapes]})
        return [s["id"] for s in task.shapes]

    svc.adapter.write_shapes = shifted
    outcome, _ = apply_and_verify(svc, [item()], {}, "rev-1")
    assert outcome == "reconciliation"


# -- aggregation and spoken feedback ---------------------------------------
def test_partial_approval_reports_saved_and_remaining():
    approved, remaining = partial_approval(["a", "b", "c"], ["a", "b", "c", "d", "e"])
    r = WorkflowResult(verified=approved, pending_review=remaining)
    assert r.spoken() == "3 saved and verified. 2 still need review."


def test_spoken_feedback_never_says_saved_before_approval():
    r = WorkflowResult(pending_review=["a"])
    assert "ready for review" in r.spoken() and "saved and verified" not in r.spoken()


def test_reconciliation_outranks_everything():
    r = WorkflowResult(verified=["a"])
    r.work_units.append(__import__("sentinel.agent.workflow", fromlist=["UnitResult"]).UnitResult(
        "frames", "reconciliation"))
    assert r.outcome == "reconciliation" and "reconciliation" in r.spoken()


def test_partial_outcome_names_the_gap():
    from sentinel.agent.workflow import UnitResult

    r = WorkflowResult(verified=["a"])
    r.work_units.append(UnitResult("frames", "partial", unresolved=2))
    assert r.outcome == "partial"
    assert r.spoken() == "1 saved and verified. 2 still need review."