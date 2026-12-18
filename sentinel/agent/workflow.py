"""Voice -> describe -> annotate -> verify controller for one authorized frame.

The model interprets and proposes; this controller decides. Every user-visible
outcome comes from stored evidence, never from model confidence or from a
write's HTTP status:

===============  ====================================================
outcome          evidence required
===============  ====================================================
described        valid snapshot, description with uncertainty noted
clarify          a specific missing scope/label/selection question
review_ready     every requested unit accounted for, checks passed
partial          at least one unit unresolved (budget, ambiguity, ...)
verified         independent readback matched the approved payload
reconciliation   a write may have happened; retry held
===============  ====================================================

An empty frame is never established by zero detections alone: without an
independent coverage check it is ``partial`` with reason ``no_coverage_check``.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from pydantic import BaseModel, Field

from sentinel.core.schemas import ContextSnapshot, Contract, digest

OUTCOMES = ("described", "clarify", "review_ready", "partial", "verified",
            "reconciliation", "failed", "cancelled")


class FrameDescription(Contract):
    """Structured VLM description: claims are separate from annotations."""

    frame_idx: int = Field(ge=0)
    observations: list[str] = Field(default_factory=list, max_length=64)
    existing_annotations: list[str] = Field(default_factory=list, max_length=64)
    uncertainty: list[str] = Field(default_factory=list, max_length=32)
    snapshot_digest: str


class CoverageReport(Contract):
    """An independently defined inspection procedure, not a model's opinion.

    ``checked_regions`` are the tiles/regions actually inspected and
    ``missed_objects`` what that procedure found after the first pass.
    """

    checked_regions: int = Field(ge=0)
    planned_regions: int = Field(ge=0)
    missed_objects: int = Field(default=0, ge=0)
    method: str = Field(min_length=1, max_length=128)

    def complete(self) -> bool:
        return self.planned_regions > 0 and self.checked_regions >= self.planned_regions


@dataclass
class UnitResult:
    """One scoped frame or region and what happened to it."""

    unit: str
    outcome: str  # one of OUTCOMES
    reason: str = ""
    proposals: int = 0
    unresolved: int = 0


@dataclass
class WorkflowResult:
    work_units: list[UnitResult] = field(default_factory=list)
    verified: list[str] = field(default_factory=list)
    pending_review: list[str] = field(default_factory=list)
    receipt: dict | None = None

    @property
    def outcome(self) -> str:
        """The job's overall outcome, aggregated deterministically."""
        outcomes = {u.outcome for u in self.work_units}
        if "reconciliation" in outcomes:
            return "reconciliation"
        if "failed" in outcomes or "cancelled" in outcomes:
            return "failed"
        if "clarify" in outcomes:
            return "clarify"
        if "partial" in outcomes:
            return "partial"
        if self.pending_review and self.verified:
            return "partial"  # some saved, some not: never report the batch as whole
        if self.pending_review or "review_ready" in outcomes:
            return "review_ready"
        return "verified" if self.verified else "partial"

    def spoken(self) -> str:
        """Durable state in words: never conflates 'ready' with 'saved'."""
        if self.outcome == "verified":
            return f"{len(self.verified)} saved and verified."
        if self.outcome == "review_ready":
            n = len(self.pending_review)
            return f"{n} ready for review. Nothing is saved until you approve."
        if self.outcome == "reconciliation":
            return "The write needs reconciliation. Retry is held until a human checks CVAT."
        if self.outcome == "clarify":
            return "I need clarification: " + "; ".join(u.reason for u in self.work_units if u.outcome == "clarify")
        if self.outcome == "partial":
            left = sum(u.unresolved for u in self.work_units) + len(self.pending_review)
            saved = f"{len(self.verified)} saved and verified. " if self.verified else ""
            return f"{saved}{left} still need review."
        return "The request failed or was cancelled."


class DescribeSchema(BaseModel):
    """What the VLM may return for a description (untrusted data)."""

    observations: list[str] = Field(default_factory=list, max_length=64)
    uncertainty: list[str] = Field(default_factory=list, max_length=32)


def describe_frame(vlm, snapshot: ContextSnapshot, frame_image: str,
                   existing_labels: list[str]) -> FrameDescription:
    """Read-only: ask the VLM to describe the authorized frame.

    ``frame_image`` is a text reference to the already-authorized pixels
    (path/digest), not a new file access. The result is bound to the snapshot
    digest so a stale description can be detected later.
    """
    system = (
        "You describe one frame for an annotator. Use only visible evidence. "
        "List what you see separately from what CVAT already labels. "
        "State uncertainty (occlusion, resolution). JSON only."
    )
    user = (
        f"frame {snapshot.frame_idx}; image {frame_image}; "
        f"existing CVAT labels {existing_labels}. "
        "existing_annotations are context, not proof of what pixels depict."
    )
    out = vlm.complete_json(system, user, DescribeSchema)
    return FrameDescription(
        frame_idx=snapshot.frame_idx,
        observations=list(out.observations),
        existing_annotations=list(existing_labels),
        uncertainty=list(out.uncertainty),
        snapshot_digest=digest(snapshot.model_dump()),
    )


def annotate_units(snapshot: ContextSnapshot, frames: list, run_frames, spec,
                   coverage: CoverageReport | None, budget_units: int) -> UnitResult:
    """Prepare proposals for a bounded frame range and judge completeness.

    ``run_frames(frames, spec)`` returns validated (proposals, events). This
    function never writes; it records whether the requested units were all
    accounted for and whether an empty result is actually established.
    """
    if not frames:
        return UnitResult("frames", "clarify", reason="no frames in scope")
    if len(frames) > budget_units:
        return UnitResult("frames", "partial", reason="over budget",
                          unresolved=len(frames) - budget_units)
    proposals, events = run_frames(frames, spec)
    by_frame: dict[int, int] = {}
    for p in proposals:
        by_frame[p.frame_idx] = by_frame.get(p.frame_idx, 0) + 1
    empty_frames = [i for i in range(len(frames)) if by_frame.get(i, 0) == 0]
    if not empty_frames:
        return UnitResult("frames", "review_ready", proposals=len(proposals))
    if coverage is None or not coverage.complete():
        # Zero detections is not proof that a frame is empty.
        return UnitResult("frames", "partial", reason="no_coverage_check",
                          proposals=len(proposals), unresolved=len(empty_frames))
    if coverage.missed_objects:
        return UnitResult("frames", "partial", reason="coverage_found_misses",
                          proposals=len(proposals), unresolved=coverage.missed_objects)
    return UnitResult("frames", "review_ready", proposals=len(proposals))


def apply_and_verify(service, approved: list[dict], before_state: dict,
                     current_revision: str) -> tuple[str, dict]:
    """Write through the P5 path and classify the outcome from its receipt."""
    result = service.commit(approved, before_state, current_revision=current_revision)
    if result.reconciled:
        return "verified", {"written": result.written, "reason": result.reason}
    if ("unreconciled" in result.reason or "unknown" in result.reason
            or "readback" in result.reason or "reconcile first" in result.reason):
        return "reconciliation", {"written": result.written, "reason": result.reason}
    return "failed", {"written": 0, "reason": result.reason}


def partial_approval(approved_ids: list[str], requested: list[str]) -> tuple[list[str], list[str]]:
    """Approving 3 of 5 verifies 3 and keeps 2 incomplete, never silently all 5."""
    approved = [i for i in requested if i in set(approved_ids)]
    remaining = [i for i in requested if i not in set(approved_ids)]
    return approved, remaining