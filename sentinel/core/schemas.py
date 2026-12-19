"""Versioned Pydantic v2 contracts shared by every stage.

Coordinates are integer pixels in the RAW frame, half-open boxes [x1, y1, x2, y2).
Models may see enhanced or tiled copies, but only inverted-to-raw geometry is stored here.
"""

from __future__ import annotations

import json
from hashlib import sha256
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Name = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")]
Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]

ScenarioName = Literal["clear_eo", "foggy_degraded", "infrared_thermal", "seasonal_shift"]
Edition = Literal["community", "online", "enterprise"]
ExecutionMode = Literal["SUPERVISED", "AUTONOMOUS_PREPARE"]
DecisionType = Literal["STAGE", "REVIEW", "REJECT", "BLOCK"]
RouteBand = Literal["REVIEW_HIGH", "REVIEW_MID", "REVIEW_LOW"]


class Contract(BaseModel):
    """Every persisted contract is strict and frozen."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class CvatTarget(Contract):
    edition: Edition
    # HTTPS is required for hosted/on-prem servers; HTTP is allowed only for local loopback development.
    server_url: str = Field(
        pattern=r"^(https?://(127\.0\.0\.1|localhost|\[::1\])(:\d{1,5})?|https://[A-Za-z0-9]([A-Za-z0-9.-]{0,252}[A-Za-z0-9])?(:\d{1,5})?)$"
    )
    organization_id: int | None = Field(default=None, gt=0)
    project_id: int = Field(gt=0)
    task_id: int = Field(gt=0)

    @model_validator(mode="after")
    def edition_scope(self):
        if self.edition == "community" and self.organization_id is not None:
            raise ValueError("community CVAT has no organizations")
        return self

    @property
    def is_loopback(self) -> bool:
        host = self.server_url.split("://", 1)[1].split(":", 1)[0].split("/", 1)[0]
        return host in ("127.0.0.1", "localhost", "[::1]")


class TaskSpec(Contract):
    schema_version: Literal["task-spec.v1"] = "task-spec.v1"
    cvat: CvatTarget
    scenario: ScenarioName
    mode: ExecutionMode
    target_labels: list[Name] = Field(min_length=1, max_length=32)
    exclude_rules: list[str] = Field(default_factory=list, max_length=16)
    shape_mode: Literal["bbox", "polygon", "rle_mask"] = "polygon"
    frame_start: int = Field(default=0, ge=0)
    frame_end: int = Field(default=0, ge=0)  # exclusive, half-open
    preserve_existing: bool = True  # additive-only in v1
    allow_overwrite_human: Literal[False] = False  # v1 hard lock

    @model_validator(mode="after")
    def ordered_range(self):
        if self.frame_end and self.frame_end <= self.frame_start:
            raise ValueError("frame_end must exceed frame_start (half-open)")
        return self


class Proposal(Contract):
    object_id: Name
    frame_idx: int = Field(ge=0)
    label: Name
    bbox_xyxy: tuple[int, int, int, int]
    polygon: list[tuple[int, int]] | None = None
    det_conf: float = Field(ge=0.0, le=1.0)
    sam_iou: float = Field(ge=0.0, le=1.0)
    temporal_iou: float = Field(default=0.75, ge=0.0, le=1.0)
    geom_score: float = Field(ge=0.0, le=1.0)
    occlusion_prob: float = Field(default=0.0, ge=0.0, le=1.0)
    composite_score: float = Field(default=0.0, ge=0.0, le=1.0)
    route: RouteBand = "REVIEW_LOW"
    track_id: str | None = None
    flags: list[str] = Field(default_factory=list)
    retries: int = Field(default=0, ge=0)
    source_tag: Literal["agent_draft"] = "agent_draft"
    frame_digest: Digest
    model_digests: dict[Name, Digest] = Field(default_factory=dict)

    @model_validator(mode="after")
    def valid_box(self):
        x1, y1, x2, y2 = self.bbox_xyxy
        if not (0 <= x1 < x2 and 0 <= y1 < y2):
            raise ValueError("empty or inverted bbox")
        return self


class VlmVerdict(Contract):
    object_id: Name
    frame_idx: int = Field(ge=0)
    decision: Literal["ACCEPT", "REPROMPT_POINTS", "SPLIT_INSTANCE", "REJECT_FALSE_POSITIVE"]
    reason: str = Field(max_length=512)
    positive_points_norm: list[tuple[float, float]] = Field(default_factory=list, max_length=8)
    negative_points_norm: list[tuple[float, float]] = Field(default_factory=list, max_length=8)
    confidence: float = Field(ge=0.0, le=1.0)

    @model_validator(mode="after")
    def unit_range(self):
        for x, y in self.positive_points_norm + self.negative_points_norm:
            if not (0.0 <= x <= 1.0 and 0.0 <= y <= 1.0):
                raise ValueError("points must be normalized to [0, 1]")
        return self


class MutationIntent(Contract):
    schema_version: Literal["mutation-intent.v1"] = "mutation-intent.v1"
    session_id: Name
    task_id: int = Field(gt=0)
    operation: Literal["create_shapes", "delete_shapes"]
    payload_digest: Digest
    before_state_digest: Digest
    proposal_ids: list[Name] = Field(min_length=1)


class ContextSnapshot(Contract):
    """What a command was resolved against. A command is only valid while it matches.

    ``annotation_revision`` is the server's annotation revision digest, so any
    human edit, another session's write or a task switch makes old plans stale.
    """

    schema_version: Literal["context-snapshot.v1"] = "context-snapshot.v1"
    organization_id: str | None = Field(default=None, min_length=1, max_length=128)
    project_id: str | None = Field(default=None, min_length=1, max_length=128)
    run_id: str | None = Field(default=None, min_length=1, max_length=128)
    task_id: int = Field(gt=0)
    job_id: int | None = Field(default=None, gt=0)
    frame_idx: int = Field(ge=0)
    selection: list[Name] = Field(default_factory=list)
    ontology_revision: Name
    annotation_revision: Digest

    def superseded_by(self, current: "ContextSnapshot") -> bool:
        """True if anything a resolved command depends on has changed."""
        return (
            self.organization_id != current.organization_id
            or self.project_id != current.project_id
            or self.run_id != current.run_id
            or self.task_id != current.task_id
            or self.job_id != current.job_id
            or self.ontology_revision != current.ontology_revision
            or self.annotation_revision != current.annotation_revision
        )


class InspectionCommand(Contract):
    """A validated inspection plan. The model proposes; the controller re-checks it.

    Frame ranges are half-open internally like every other contract; the UI
    shows the inclusive range the annotator spoke.
    """

    schema_version: Literal["inspection-command.v1"] = "inspection-command.v1"
    action: Literal["track_selected", "refine_selected", "annotate_all", "clarify"]
    target_shape_id: str | None = None
    frame_start: int = Field(default=0, ge=0)
    frame_end: int = Field(default=0, ge=0)  # exclusive
    needs_clarification: bool = False
    question: str = Field(default="", max_length=256)
    rationale: str = Field(default="", max_length=256)

    @model_validator(mode="after")
    def consistent(self):
        if self.action == "clarify" and not (self.needs_clarification and self.question):
            raise ValueError("clarify requires needs_clarification and a question")
        if self.action != "clarify" and self.needs_clarification:
            raise ValueError("an executable action cannot be flagged as needing clarification")
        if self.frame_end and self.frame_end <= self.frame_start:
            raise ValueError("frame_end must exceed frame_start (half-open)")
        if self.action in ("track_selected", "refine_selected") and not self.target_shape_id:
            raise ValueError(f"{self.action} requires a target shape")
        return self


class Receipt(Contract):
    schema_version: Literal["receipt.v1"] = "receipt.v1"
    intent_digest: Digest
    server_shape_ids: list[int] = Field(default_factory=list)
    readback_digest: Digest
    reconciled: bool
    undo_eligible: bool


def digest(value: object) -> str:
    """Canonical digest of a JSON-serializable value."""
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False, default=str)
    return sha256(raw.encode()).hexdigest()