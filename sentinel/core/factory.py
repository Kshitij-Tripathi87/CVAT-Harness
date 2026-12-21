"""Agent factory: qualify model-proposed worker definitions, decide replicas.

An installed model may *propose* a worker definition. Nothing it proposes is
trusted: ``qualify`` checks the definition against the engineers' recipe
registry and the project's permissions and budgets. A definition that fails is
rejected as a whole; it is never silently narrowed into something the model did
not ask for. The supervisor's replica decision is a separate, deterministic
function of queue age and measured capacity, bounded by configured limits.

This module decides only. Running a worker, calling a model and writing to
CVAT happen elsewhere, behind the durable job and commit-gate paths.
"""

from __future__ import annotations

from dataclasses import dataclass
from math import ceil
from typing import Literal

from sentinel.core.schemas import Contract, Digest, Field, Name, digest


@dataclass(frozen=True)
class RecipeSpec:
    """What an engineer registered for a recipe. The model cannot add to this."""

    name: str
    writes: bool = False            # touches CVAT annotations
    needs_model: bool = True
    retryable_errors: frozenset[str] = frozenset({"TimeoutError"})


class WorkerDefinition(Contract):
    """A typed worker definition, as an installed model would propose it."""

    schema_version: Literal["worker-definition.v1"] = "worker-definition.v1"
    worker_id: Name
    recipe: Name
    model_profile: Name
    model_digests: dict[Name, Digest] = Field(default_factory=dict, max_length=16)
    max_frames: int = Field(ge=1, le=3000)
    max_objects: int = Field(ge=1, le=20000)
    wall_seconds: float = Field(gt=0, le=7200)
    retryable_errors: list[Name] = Field(default_factory=list, max_length=8)
    validator: Name

    def content_digest(self) -> str:
        return digest(self.model_dump())


class ProjectPermissions(Contract):
    """The annotation owner's envelope for one project."""

    allowed_recipes: frozenset[Name] = frozenset()
    allowed_labels: frozenset[Name] = frozenset()
    max_frames: int = Field(ge=1, le=3000)
    max_objects: int = Field(ge=1, le=20000)
    wall_seconds: float = Field(gt=0, le=7200)
    allow_write: bool = False       # only the commit service may write


class QualificationError(ValueError):
    """A proposed definition is not deployable. The message names the field."""


def qualify(
    definition: WorkerDefinition,
    *,
    registry: dict[str, RecipeSpec],
    permissions: ProjectPermissions,
    validators: frozenset[str],
) -> None:
    """Accept a definition only if every part of it is registered and permitted.

    Checks, in order: the recipe exists and is permitted; a writing recipe
    needs write permission; the validator is registered; budgets fit the
    project envelope; retryable errors are a subset of the recipe's; and any
    model the recipe needs is pinned by digest.
    """
    spec = registry.get(definition.recipe)
    if spec is None:
        raise QualificationError(f"recipe {definition.recipe!r} is not registered")
    if definition.recipe not in permissions.allowed_recipes:
        raise QualificationError(f"recipe {definition.recipe!r} is not permitted in this project")
    if spec.writes and not permissions.allow_write:
        raise QualificationError(f"recipe {definition.recipe!r} writes; project forbids writes")
    if definition.validator not in validators:
        raise QualificationError(f"validator {definition.validator!r} is not registered")
    for budget, limit in (
        ("max_frames", permissions.max_frames),
        ("max_objects", permissions.max_objects),
        ("wall_seconds", permissions.wall_seconds),
    ):
        if getattr(definition, budget) > limit:
            raise QualificationError(f"{budget} {getattr(definition, budget)} exceeds project limit {limit}")
    extra = set(definition.retryable_errors) - spec.retryable_errors
    if extra:
        raise QualificationError(f"retryable errors {sorted(extra)} are not allowed for {spec.name}")
    if spec.needs_model and definition.model_profile not in definition.model_digests:
        raise QualificationError(f"model {definition.model_profile!r} is not pinned by digest")


@dataclass(frozen=True)
class ReplicaDecision:
    replicas: int
    reason: str


def replica_target(
    *,
    queued: int,
    queue_age_s: float,
    current: int,
    max_replicas: int,
    target_age_s: float = 30.0,
    capacity_per_replica: int = 1,
) -> ReplicaDecision:
    """Deterministic supervisor decision with hysteresis.

    Scale up when the oldest queued item waits longer than ``target_age_s``;
    scale down only below half that age, so a busy queue does not flap. The
    result is always within ``[0, max_replicas]`` and covers the backlog.
    """
    if max_replicas < 0 or capacity_per_replica < 1 or target_age_s <= 0:
        raise ValueError("invalid scaling configuration")
    if queued <= 0:
        return ReplicaDecision(0, "idle")
    needed = ceil(queued / capacity_per_replica)
    if queue_age_s > target_age_s:
        return ReplicaDecision(min(max_replicas, max(current + 1, needed)), "queue too old")
    if queue_age_s < target_age_s / 2 and current > needed:
        return ReplicaDecision(min(current - 1, max(needed, 1)), "queue draining")
    return ReplicaDecision(min(max(current, 1), max_replicas), "holding")