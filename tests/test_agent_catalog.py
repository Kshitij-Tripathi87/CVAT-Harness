from __future__ import annotations

import pytest

from pydantic import Field

from sentinel.agent.catalog import AgentCatalog, AgentRelease, build_agent_catalog
from sentinel.agent.tools import Tool, ToolDenied, ToolInput, ToolOutput, ToolRegistry
from sentinel.core.schemas import ContextSnapshot


class Args(ToolInput):
    query: str = Field(min_length=1, max_length=20)


class Result(ToolOutput):
    value: str


def make_context():
    return ContextSnapshot(
        task_id=1,
        job_id=2,
        frame_idx=0,
        selection=[],
        ontology_revision="labels-v1",
        annotation_revision="a" * 64,
    )


def test_default_catalog_only_enables_agents_with_registered_internal_tools():
    registry = ToolRegistry()
    registry.register(
        Tool(
            name="sam.segment_image",
            description="segment a frame",
            input_schema=Args,
            output_schema=Result,
            risk="inference",
            handler=lambda args, _ctx: Result(value=args.query),
        )
    )
    catalog = build_agent_catalog(
        registry,
        runtime_capabilities=frozenset({"vision.sam3.image"}),
        available_model_roles=frozenset({"sam3-image"}),
    )

    image_agent = catalog.availability("vision.segmentation.sam3")
    video_agent = catalog.availability("vision.temporal.sam3")
    assert image_agent.available is True
    assert video_agent.available is False
    assert video_agent.status == "planned"
    assert video_agent.missing_tools == ("sam.track_window",)

    tools = catalog.planner_tools("vision.segmentation.sam3")
    assert [tool.name for tool in tools] == ["sam.segment_image"]
    assert catalog.dispatch(
        "vision.segmentation.sam3",
        "sam.segment_image",
        {"query": "vehicle"},
        make_context(),
    ).value == "vehicle"


def test_agent_catalog_rejects_tools_outside_per_agent_allowlist():
    registry = ToolRegistry()
    registry.register(
        Tool(
            name="vision.detect",
            description="detect",
            input_schema=Args,
            output_schema=Result,
            risk="inference",
            handler=lambda args, _ctx: Result(value=args.query),
        )
    )
    registry.register(
        Tool(
            name="vision.delete",
            description="dangerous test",
            input_schema=Args,
            output_schema=Result,
            risk="write",
            handler=lambda args, _ctx: Result(value=args.query),
        )
    )
    catalog = AgentCatalog(registry)
    catalog.register(
        AgentRelease(
            agent_id="vision.detector",
            version="1.0.0",
            role="detector",
            status="enabled",
            description="Restricted detector.",
            tool_allowlist=["vision.detect"],
        )
    )
    with pytest.raises(ToolDenied, match="not permitted"):
        catalog.dispatch(
            "vision.detector",
            "vision.delete",
            {"query": "all"},
            make_context(),
        )


def test_planner_exposed_agent_cannot_register_write_tool():
    registry = ToolRegistry()
    registry.register(
        Tool(
            name="cvat.write",
            description="write",
            input_schema=Args,
            output_schema=Result,
            risk="write",
            handler=lambda args, _ctx: Result(value=args.query),
        )
    )
    catalog = AgentCatalog(registry)
    with pytest.raises(ValueError, match="planner cannot receive"):
        catalog.register(
            AgentRelease(
                agent_id="annotation.agent",
                version="1.0.0",
                role="supervisor",
                status="enabled",
                description="Invalid write-enabled planner.",
                tool_allowlist=["cvat.write"],
                planner_exposed=True,
            )
        )


def test_commit_service_cannot_be_planner_exposed_even_without_tools():
    registry = ToolRegistry()
    catalog = AgentCatalog(registry)
    with pytest.raises(ValueError, match="must never be planner-exposed"):
        catalog.register(
            AgentRelease(
                agent_id="cvat.commit",
                version="1.0.0",
                role="commit_service",
                status="planned",
                description="Commit service",
                planner_exposed=True,
            )
        )


def test_catalog_profile_schema_accepts_namespaced_ids():
    release = AgentRelease(
        agent_id="vision.segmentation.sam3",
        version="1.2.3",
        role="segmentation",
        status="planned",
        description="A versioned segmentation specialist",
        tool_allowlist=["sam.segment_image", "sam.track_window"],
    )
    assert release.schema_version == "agent-release.v1"


def test_agent_availability_checks_runtime_and_approved_model_profiles():
    registry = ToolRegistry()
    registry.register(
        Tool(
            name="sam.segment_image",
            description="segment a frame",
            input_schema=Args,
            output_schema=Result,
            risk="inference",
            handler=lambda args, _ctx: Result(value=args.query),
        )
    )
    catalog = build_agent_catalog(
        registry,
        runtime_capabilities=frozenset(),
        available_model_roles=frozenset(),
    )
    availability = catalog.availability("vision.segmentation.sam3")
    assert availability.available is False
    assert availability.missing_runtime_capabilities == ("vision.sam3.image",)
    assert availability.missing_model_roles == ("sam3-image",)


def test_enabled_agent_is_not_available_until_runtime_and_model_profiles_are_probed():
    registry = ToolRegistry()
    registry.register(
        Tool(
            name="sam.segment_image",
            description="segment a frame",
            input_schema=Args,
            output_schema=Result,
            risk="inference",
            handler=lambda args, _ctx: Result(value=args.query),
        )
    )
    catalog = build_agent_catalog(registry)
    availability = catalog.availability("vision.segmentation.sam3")
    assert availability.available is False
    assert availability.reason == "runtime capability probe has not completed"


def test_geometry_and_pixel_tracker_agents_enable_without_vlm_or_gpu():
    registry = ToolRegistry()
    registry.register(
        Tool(
            name="geometry.prepare_mask",
            description="canonical mask geometry",
            input_schema=Args,
            output_schema=Result,
            risk="prepare",
            handler=lambda args, _ctx: Result(value=args.query),
        )
    )
    registry.register(
        Tool(
            name="track.optical_flow",
            description="CPU mask propagation",
            input_schema=Args,
            output_schema=Result,
            risk="inference",
            handler=lambda args, _ctx: Result(value=args.query),
        )
    )
    catalog = build_agent_catalog(
        registry,
        runtime_capabilities=frozenset({"geometry", "vision.optical-flow"}),
        available_model_roles=frozenset(),
    )
    geometry = catalog.availability("vision.geometry")
    pixel = catalog.availability("vision.pixel_tracker")
    assert geometry.available is True
    assert pixel.available is True
    assert "vision.geometry" in geometry.agent_id
    assert catalog.get("vision.pixel_tracker").requires_vlm is False
    assert catalog.get("vision.pixel_tracker").uses_gpu is False
