"""Typed CPU optical-flow tools for the internal Harness ToolRegistry."""
from __future__ import annotations

from hashlib import sha256
from typing import Callable, Literal

import numpy as np
from pydantic import Field

from sentinel.agent.tools import Tool, ToolError, ToolInput, ToolOutput, ToolRegistry
from sentinel.core.schemas import ContextSnapshot
from sentinel.vision.optical_flow import Visibility, propagate_mask, visibility_hold


class OpticalFlowInput(ToolInput):
    previous_frame_idx: int = Field(ge=0)
    current_frame_idx: int = Field(ge=1)
    mask_artifact_ref: str = Field(min_length=1, max_length=512)
    previous_visibility: Visibility = "unreviewed"
    current_visibility: Visibility = "unreviewed"
    min_confidence: float = Field(default=0.55, ge=0.0, le=1.0)
    max_forward_backward_error: float = Field(default=2.5, gt=0.0, le=20.0)
    min_pixels: int = Field(default=8, ge=1, le=100_000)


class OpticalFlowOutput(ToolOutput):
    task_id: int = Field(gt=0)
    previous_frame_idx: int = Field(ge=0)
    current_frame_idx: int = Field(ge=1)
    propagated_mask_artifact_ref: str | None = None
    mask_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    bbox_xyxy: tuple[int, int, int, int] | None = None
    confidence: float = Field(ge=0.0, le=1.0)
    forward_backward_error: float | None
    review_required: Literal[True] = True
    identity_verified: Literal[False] = False
    exit_verified: Literal[False] = False
    abstained: bool
    reason: str


FrameLoader = Callable[[int, int], np.ndarray]
MaskLoader = Callable[[str, ContextSnapshot], np.ndarray]
ArtifactWriter = Callable[[np.ndarray, dict], str]


def register_optical_flow_tool(
    registry: ToolRegistry,
    *,
    frame_loader: FrameLoader,
    mask_loader: MaskLoader,
    mask_writer: ArtifactWriter,
) -> list[str]:
    def propagate(args: OpticalFlowInput, context: ContextSnapshot) -> OpticalFlowOutput:
        if not all((context.organization_id, context.project_id, context.run_id)):
            raise ToolError("optical flow requires authenticated organization/project/run context")
        if args.current_frame_idx != context.frame_idx:
            raise ToolError("current frame must match the active CVAT context")
        if args.current_frame_idx != args.previous_frame_idx + 1:
            raise ToolError("pixel-flow propagation accepts adjacent frames only")
        if args.previous_frame_idx < 0 or args.current_frame_idx <= args.previous_frame_idx:
            raise ToolError("invalid adjacent frame interval")
        hold = visibility_hold(args.previous_visibility, args.current_visibility)
        if hold:
            return OpticalFlowOutput(
                task_id=context.task_id, previous_frame_idx=args.previous_frame_idx,
                current_frame_idx=args.current_frame_idx, confidence=0.0,
                forward_backward_error=None, abstained=True, reason=hold,
            )
        try:
            previous = frame_loader(context.task_id, args.previous_frame_idx)
            current = frame_loader(context.task_id, args.current_frame_idx)
            mask = mask_loader(args.mask_artifact_ref, context)
            result = propagate_mask(
                previous,
                current,
                mask,
                min_confidence=args.min_confidence,
                max_fb_error=args.max_forward_backward_error,
                min_pixels=args.min_pixels,
            )
            ref = digest = None
            if not result.abstained:
                stored = np.ascontiguousarray(result.mask.astype(np.uint8))
                digest = sha256(stored.tobytes()).hexdigest()
                ref = mask_writer(
                    stored,
                    {
                        "organization_id": context.organization_id,
                        "project_id": context.project_id,
                        "run_id": context.run_id,
                        "task_id": context.task_id,
                        "frame_idx": context.frame_idx,
                        "provider": "farneback-forward-backward",
                        "sha256": digest,
                        "encoding": "binary-mask-u8",
                    },
                )
                if not isinstance(ref, str) or not ref:
                    raise ValueError("mask writer returned an invalid artifact reference")
            return OpticalFlowOutput(
                task_id=context.task_id,
                previous_frame_idx=args.previous_frame_idx,
                current_frame_idx=args.current_frame_idx,
                propagated_mask_artifact_ref=ref,
                mask_sha256=digest,
                bbox_xyxy=result.bbox_xyxy,
                confidence=result.confidence,
                forward_backward_error=result.forward_backward_error,
                abstained=result.abstained,
                reason=result.reason,
            )
        except ToolError:
            raise
        except Exception as exc:
            raise ToolError(f"optical-flow propagation failed ({type(exc).__name__})") from None

    registry.register(
        Tool(
            name="track.optical_flow",
            description=(
                "Propagate a previously approved/canonical binary mask one adjacent frame using "
                "CPU dense optical flow. Forward/backward inconsistency causes abstention; this "
                "tool does not create or change durable track identity."
            ),
            input_schema=OpticalFlowInput,
            output_schema=OpticalFlowOutput,
            risk="inference",
            handler=propagate,
            timeout_s=90.0,
            idempotent=True,
        )
    )
    return ["track.optical_flow"]
