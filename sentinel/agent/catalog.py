"""Versioned agent catalog and per-agent tool allow-lists.

An agent release is declarative metadata. It does not create Python code or
network permissions. Only tools already registered by the backend can be
enabled, and only read/inference/prepare tools can be exposed to a planner.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from pydantic import Field

from sentinel.agent.tools import Tool, ToolDenied, ToolRegistry
from sentinel.core.schemas import Contract

AgentStatus = Literal["enabled", "planned", "disabled"]
AgentRole = Literal[
    "supervisor",
    "context",
    "voice_intent",
    "detector",
    "segmentation",
    "temporal_tracking",
    "mask_propagation",
    "geometry",
    "quality",
    "review",
    "commit_service",
    "memory",
    "worker_supervisor",
]


class AgentRelease(Contract):
    """Frozen, code-owned agent release descriptor."""

    schema_version: Literal["agent-release.v1"] = "agent-release.v1"
    agent_id: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
    version: str = Field(pattern=r"^\d+\.\d+\.\d+$")
    role: AgentRole
    status: AgentStatus = "planned"
    description: str = Field(min_length=1, max_length=512)
    tool_allowlist: list[str] = Field(default_factory=list, max_length=64)
    required_runtime_capabilities: list[str] = Field(default_factory=list, max_length=32)
    required_model_roles: list[str] = Field(default_factory=list, max_length=16)
    optional_model_roles: list[str] = Field(default_factory=list, max_length=16)
    requires_vlm: bool = False
    uses_gpu: bool = False
    planner_exposed: bool = True
    max_steps: int = Field(default=8, ge=1, le=64)
    max_frames: int = Field(default=128, ge=1, le=3000)
    max_objects: int = Field(default=16, ge=1, le=20000)

    @classmethod
    def model_validate_json_strict(cls, raw: str) -> "AgentRelease":
        return cls.model_validate_json(raw, strict=True)


@dataclass(frozen=True)
class AgentAvailability:
    agent_id: str
    status: str
    available: bool
    missing_tools: tuple[str, ...]
    missing_runtime_capabilities: tuple[str, ...]
    missing_model_roles: tuple[str, ...]
    reason: str


class AgentCatalog:
    """Engineer-owned allow-list over the backend ToolRegistry."""

    def __init__(
        self,
        tools: ToolRegistry,
        *,
        runtime_capabilities: frozenset[str] | None = None,
        available_model_roles: frozenset[str] | None = None,
    ):
        self.tools = tools
        # None means "not probed yet"; an explicit empty set means "nothing available".
        self.runtime_capabilities = runtime_capabilities
        self.available_model_roles = available_model_roles
        self._releases: dict[str, AgentRelease] = {}

    def register(self, release: AgentRelease) -> None:
        if release.agent_id in self._releases:
            raise ValueError(f"duplicate agent release {release.agent_id!r}")
        if len(set(release.tool_allowlist)) != len(release.tool_allowlist):
            raise ValueError(f"{release.agent_id}: duplicate tool in allow-list")
        if release.role == "commit_service" and release.planner_exposed:
            raise ValueError("the CVAT commit service must never be planner-exposed")
        if release.status == "enabled":
            if not release.tool_allowlist and release.role not in ("supervisor", "worker_supervisor"):
                raise ValueError("enabled specialist agent must have at least one registered tool")
            for tool_name in release.tool_allowlist:
                tool = self.tools.get(tool_name)
                if release.planner_exposed and tool.risk in ("human_only", "write"):
                    raise ValueError(
                        f"{release.agent_id}: planner cannot receive {tool.risk} tool {tool_name!r}"
                    )
        self._releases[release.agent_id] = release

    def get(self, agent_id: str) -> AgentRelease:
        try:
            return self._releases[agent_id]
        except KeyError:
            raise ToolDenied(f"agent {agent_id!r} is not registered") from None

    def availability(self, agent_id: str) -> AgentAvailability:
        release = self.get(agent_id)
        registered = set(self.tools.names())
        missing = tuple(name for name in release.tool_allowlist if name not in registered)
        runtime_unprobed = self.runtime_capabilities is None and bool(release.required_runtime_capabilities)
        model_unprobed = self.available_model_roles is None and bool(release.required_model_roles)
        missing_capabilities = (
            tuple(name for name in release.required_runtime_capabilities if name not in self.runtime_capabilities)
            if self.runtime_capabilities is not None else ()
        )
        missing_models = (
            tuple(name for name in release.required_model_roles if name not in self.available_model_roles)
            if self.available_model_roles is not None else ()
        )
        if release.status != "enabled":
            reason = "agent release is not enabled in this software build"
        elif missing:
            reason = "one or more required tools are not registered"
        elif runtime_unprobed:
            reason = "runtime capability probe has not completed"
        elif missing_capabilities:
            reason = "required runtime capabilities are unavailable"
        elif model_unprobed:
            reason = "approved model registry has not been probed"
        elif missing_models:
            reason = "one or more required model roles are not approved and available"
        else:
            reason = "registered tools and probed runtime/model requirements are available"
        available = (
            release.status == "enabled"
            and not missing
            and not runtime_unprobed
            and not missing_capabilities
            and not model_unprobed
            and not missing_models
        )
        return AgentAvailability(
            agent_id=agent_id,
            status=release.status,
            available=available,
            missing_tools=missing,
            missing_runtime_capabilities=missing_capabilities,
            missing_model_roles=missing_models,
            reason=reason,
        )

    def list(self) -> list[AgentAvailability]:
        return [self.availability(agent_id) for agent_id in sorted(self._releases)]

    def planner_tools(self, agent_id: str) -> list[Tool]:
        release = self.get(agent_id)
        availability = self.availability(agent_id)
        if not availability.available:
            raise ToolDenied(f"agent {agent_id!r} is unavailable: {availability.reason}")
        if not release.planner_exposed:
            return []
        return [
            self.tools.get(name)
            for name in release.tool_allowlist
            if self.tools.get(name).risk in ("read", "inference", "prepare")
        ]

    def dispatch(self, agent_id: str, tool_name: str, raw_args: dict, context):
        release = self.get(agent_id)
        availability = self.availability(agent_id)
        if not availability.available:
            raise ToolDenied(f"agent {agent_id!r} is unavailable: {availability.reason}")
        if tool_name not in release.tool_allowlist:
            raise ToolDenied(f"agent {agent_id!r} is not permitted to call {tool_name!r}")
        if release.planner_exposed and self.tools.get(tool_name).risk in ("human_only", "write"):
            raise ToolDenied(f"agent {agent_id!r} cannot call human-only/write tool {tool_name!r}")
        return self.tools.dispatch(tool_name, raw_args, context)


def default_agent_releases() -> tuple[AgentRelease, ...]:
    """Initial product catalog; future specialists remain visibly planned."""
    return (
        AgentRelease(
            agent_id="harness.supervisor",
            version="1.0.0",
            role="supervisor",
            status="planned",
            planner_exposed=False,
            description="Owns the durable run graph, stage dependencies, state transitions and cancellation.",
            required_runtime_capabilities=["stage-ledger", "fencing", "artifact-store"],
            max_steps=32,
            max_frames=3000,
        ),
        AgentRelease(
            agent_id="cvat.context",
            version="1.0.0",
            role="context",
            status="planned",
            description="Resolves authenticated CVAT host, organization, project, job, labels, frames and revision.",
            tool_allowlist=["cvat.preflight", "cvat.read_ontology", "cvat.read_frame"],
            required_runtime_capabilities=["cvat-sdk"],
            max_frames=3000,
        ),
        AgentRelease(
            agent_id="voice.intent",
            version="1.0.0",
            role="voice_intent",
            status="planned",
            description="Routes multilingual speech, confirms transcript and resolves commands using grammar or optional LLM.",
            tool_allowlist=["voice.transcribe", "intent.resolve", "voice.speak"],
            required_runtime_capabilities=["microphone-or-text"],
            required_model_roles=["speech-asr"],
            optional_model_roles=["planner-llm", "speech-tts"],
            requires_vlm=False,
            planner_exposed=False,
            max_steps=8,
            max_frames=1,
        ),
        AgentRelease(
            agent_id="vision.detector",
            version="1.0.0",
            role="detector",
            status="planned",
            description="Proposes candidate object classes and boxes; never claims final masks or tracks.",
            tool_allowlist=["vision.detect", "vision.detect_tiles"],
            required_runtime_capabilities=["vision.detector"],
            uses_gpu=True,
        ),
        AgentRelease(
            agent_id="vision.segmentation.sam3",
            version="1.0.0",
            role="segmentation",
            status="enabled",
            description="Creates prompted image masks and bounded SAM3.1 video mask proposals.",
            tool_allowlist=["sam.segment_image"],
            required_runtime_capabilities=["vision.sam3.image"],
            required_model_roles=["sam3-image"],
            uses_gpu=True,
            max_steps=8,
            max_frames=1,
        ),
        AgentRelease(
            agent_id="vision.temporal.sam3",
            version="1.0.0",
            role="temporal_tracking",
            status="enabled",
            description="Propagates masks through bounded video windows; SAM object IDs remain session-local.",
            tool_allowlist=["sam.track_window"],
            required_runtime_capabilities=["vision.sam3.video", "cuda"],
            required_model_roles=["sam3.1-video"],
            uses_gpu=True,
            max_steps=8,
            max_frames=128,
        ),
        AgentRelease(
            agent_id="vision.pixel_tracker",
            version="1.1.0",
            role="mask_propagation",
            max_frames=2,
            status="enabled",
            description="Prepares a one-frame mask proposal for review. Object identity and exit require independent evidence.",
            tool_allowlist=["track.optical_flow"],
            required_runtime_capabilities=["vision.optical-flow"],
            uses_gpu=False,
        ),
        AgentRelease(
            agent_id="vision.geometry",
            version="1.0.0",
            role="geometry",
            status="enabled",
            description="Validates canonical masks, produces exact Harness RLE, tight boxes and conservative topology-aware polygon proposals.",
            tool_allowlist=["geometry.prepare_mask"],
            required_runtime_capabilities=["geometry"],
            uses_gpu=False,
        ),
        AgentRelease(
            agent_id="vision.quality",
            version="1.0.0",
            role="quality",
            status="planned",
            description="Checks coverage, masks, shape validity, temporal consistency and uncertainty independently.",
            tool_allowlist=["qa.check_geometry", "qa.check_track", "qa.check_coverage"],
            required_runtime_capabilities=["quality-rules"],
            optional_model_roles=["verifier-vlm"],
            requires_vlm=False,
            uses_gpu=False,
        ),
        AgentRelease(
            agent_id="review.coordinator",
            version="1.0.0",
            role="review",
            status="planned",
            description="Packages proposal chunks and records human accept, edit, reject and occlusion decisions.",
            tool_allowlist=["review.get_chunk", "review.record_decision"],
            required_runtime_capabilities=["review-ledger"],
            planner_exposed=False,
        ),
        AgentRelease(
            agent_id="cvat.commit",
            version="1.0.0",
            role="commit_service",
            status="planned",
            description="Isolated service that commits only signed, revision-bound human approvals and verifies readback.",
            tool_allowlist=[],
            required_runtime_capabilities=["cvat-commit-gate", "mutation-ledger"],
            planner_exposed=False,
        ),
        AgentRelease(
            agent_id="memory.project",
            version="1.0.0",
            role="memory",
            status="planned",
            description="Retrieves and stages project-scoped exemplars, guidelines and approved corrections.",
            tool_allowlist=["memory.retrieve", "memory.stage_correction"],
            required_runtime_capabilities=["project-memory"],
            uses_gpu=False,
        ),
        AgentRelease(
            agent_id="worker.supervisor",
            version="1.0.0",
            role="worker_supervisor",
            status="planned",
            description="Admits CPU/GPU work using leases, capability labels, VRAM budgets and measured capacity.",
            tool_allowlist=[],
            required_runtime_capabilities=["resource-admission", "worker-registry"],
            planner_exposed=False,
            uses_gpu=False,
        ),
    )


def build_agent_catalog(
    tools: ToolRegistry,
    *,
    runtime_capabilities: frozenset[str] | None = None,
    available_model_roles: frozenset[str] | None = None,
) -> AgentCatalog:
    """Return the code-owned catalog; runtime capabilities/models are probed separately."""
    catalog = AgentCatalog(
        tools,
        runtime_capabilities=runtime_capabilities,
        available_model_roles=available_model_roles,
    )
    registered_tools = set(tools.names())
    for release in default_agent_releases():
        if release.status == "enabled" and not set(release.tool_allowlist).issubset(registered_tools):
            # A capability remains planned until its concrete backend tool is registered.
            release = release.model_copy(update={"status": "planned"})
        catalog.register(release)
    return catalog
