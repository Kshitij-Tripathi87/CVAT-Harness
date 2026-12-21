"""Internal typed SAM tools for the Harness agent runtime.

These are ordinary backend Python callables registered with ToolRegistry.
No MCP server, network tool protocol, or model-generated executable code is involved.
"""
from __future__ import annotations

from hashlib import sha256
from pathlib import Path
from typing import Callable

import numpy as np
from pydantic import Field

from sentinel.agent.tools import Tool, ToolError, ToolInput, ToolOutput, ToolRegistry
from sentinel.core.schemas import ContextSnapshot, Digest
from sentinel.vision.sam3_backend import Sam3Backend


class Sam3SegmentImageInput(ToolInput):
    text_prompt: str | None = Field(default=None, min_length=1, max_length=256)
    label_name: str | None = Field(default=None, min_length=1, max_length=64)
    box_prompt_xyxy: tuple[int, int, int, int] | None = None
    confidence_threshold: float = Field(default=0.5, ge=0.0, le=1.0)


class Sam3CandidateRef(ToolOutput):
    object_index: int = Field(ge=0)
    bbox_xyxy: tuple[int, int, int, int]
    score: float = Field(ge=0.0, le=1.0)
    mask_artifact_ref: str = Field(min_length=1, max_length=512)
    mask_sha256: Digest
    label_name: str | None = None


class Sam3SegmentImageOutput(ToolOutput):
    task_id: int = Field(gt=0)
    frame_idx: int = Field(ge=0)
    candidates: list[Sam3CandidateRef] = Field(max_length=200)
    provider: str = "sam3-image"


class Sam3TrackWindowInput(ToolInput):
    frame_start: int = Field(ge=0)
    frame_end: int = Field(gt=0)  # half-open
    text_prompt: str | None = Field(default=None, min_length=1, max_length=256)
    label_name: str | None = Field(default=None, min_length=1, max_length=64)
    prompt_box_xyxy: tuple[int, int, int, int] | None = None
    confidence_threshold: float = Field(default=0.5, ge=0.0, le=1.0)


class Sam3TrackedObjectRef(ToolOutput):
    sam_object_id: int
    bbox_xyxy: tuple[int, int, int, int]
    score: float = Field(ge=0.0, le=1.0)
    mask_artifact_ref: str = Field(min_length=1, max_length=512)
    mask_sha256: Digest
    label_name: str | None = None


class Sam3TrackedFrameOutput(ToolOutput):
    frame_idx: int = Field(ge=0)
    objects: list[Sam3TrackedObjectRef] = Field(max_length=128)


class Sam3TrackWindowOutput(ToolOutput):
    task_id: int = Field(gt=0)
    frame_start: int = Field(ge=0)
    frame_end: int = Field(gt=0)
    frames: list[Sam3TrackedFrameOutput] = Field(max_length=512)
    provider: str = "sam3.1-video"


FrameLoader = Callable[[int, int], np.ndarray]
MaskArtifactWriter = Callable[[np.ndarray, dict], str]
LabelResolver = Callable[[ContextSnapshot], set[str]]
WindowResolver = Callable[[ContextSnapshot, int, int], str | Path]


def _store_mask(
    mask: np.ndarray,
    *,
    writer: MaskArtifactWriter,
    metadata: dict,
) -> tuple[str, str]:
    raw = np.ascontiguousarray(mask.astype(np.uint8))
    digest = sha256(raw.tobytes()).hexdigest()
    ref = writer(raw, {**metadata, "sha256": digest, "encoding": "binary-mask-u8"})
    if not isinstance(ref, str) or not ref or len(ref) > 512:
        raise ToolError("mask artifact writer returned an invalid artifact reference")
    return ref, digest


def _artifact_scope(context: ContextSnapshot) -> dict[str, str]:
    values = {
        "organization_id": context.organization_id,
        "project_id": context.project_id,
        "run_id": context.run_id,
    }
    if any(not value for value in values.values()):
        raise ToolError("vision artifacts require authenticated organization, project and run context")
    return {key: str(value) for key, value in values.items()}


def _validate_label(
    label_name: str | None,
    context: ContextSnapshot,
    label_resolver: LabelResolver | None,
) -> str | None:
    if label_name is None:
        return None
    if label_resolver is None:
        raise ToolError("a project ontology resolver is required before assigning a CVAT label")
    try:
        allowed = label_resolver(context)
    except Exception as exc:
        raise ToolError(f"project ontology could not be checked ({type(exc).__name__})") from None
    if label_name not in allowed:
        raise ToolError(f"label {label_name!r} is not in the active CVAT project ontology")
    return label_name


def register_sam3_tools(
    registry: ToolRegistry,
    backend: Sam3Backend,
    *,
    frame_loader: FrameLoader,
    mask_writer: MaskArtifactWriter,
    label_resolver: LabelResolver | None = None,
    window_resolver: WindowResolver | None = None,
) -> list[str]:
    """Register SAM tools into the existing internal ToolRegistry.

    frame_loader must return the authorized original RGB frame.
    window_resolver must materialize only the authorized [start, end) window,
    with naturally sorted, zero-padded frame image names.
    mask_writer must persist masks under the current tenant/project/run namespace.
    """

    def segment_image(args: Sam3SegmentImageInput, context: ContextSnapshot) -> Sam3SegmentImageOutput:
        label = _validate_label(args.label_name, context, label_resolver)
        scope = _artifact_scope(context)
        try:
            rgb = frame_loader(context.task_id, context.frame_idx)
            candidates = backend.segment_image(
                rgb,
                text_prompt=args.text_prompt,
                box_prompt_xyxy=args.box_prompt_xyxy,
                confidence_threshold=args.confidence_threshold,
            )
            output = []
            for candidate in candidates:
                ref, digest = _store_mask(
                    candidate.mask,
                    writer=mask_writer,
                    metadata={
                        **scope,
                        "task_id": context.task_id,
                        "frame_idx": context.frame_idx,
                        "provider": "sam3-image",
                        "object_index": candidate.object_index,
                        "label_name": label,
                    },
                )
                output.append(
                    Sam3CandidateRef(
                        object_index=candidate.object_index,
                        bbox_xyxy=candidate.bbox_xyxy,
                        score=candidate.score,
                        mask_artifact_ref=ref,
                        mask_sha256=digest,
                        label_name=label,
                    )
                )
            return Sam3SegmentImageOutput(
                task_id=context.task_id,
                frame_idx=context.frame_idx,
                candidates=output,
            )
        except ToolError:
            raise
        except Exception as exc:
            raise ToolError(f"SAM image inference was not completed ({type(exc).__name__})") from None

    registry.register(
        Tool(
            name="sam.segment_image",
            description=(
                "Create reviewable mask candidates on the current authorized CVAT frame "
                "using a text concept or selected positive box. Returns artifact references, "
                "not raw pixel arrays or CVAT writes."
            ),
            input_schema=Sam3SegmentImageInput,
            output_schema=Sam3SegmentImageOutput,
            risk="inference",
            handler=segment_image,
            timeout_s=180.0,
            idempotent=True,
        )
    )
    names = ["sam.segment_image"]

    if window_resolver is not None:
        def track_window(args: Sam3TrackWindowInput, context: ContextSnapshot) -> Sam3TrackWindowOutput:
            label = _validate_label(args.label_name, context, label_resolver)
            scope = _artifact_scope(context)
            if args.frame_end <= args.frame_start:
                raise ToolError("video window must use a non-empty half-open frame range")
            if not args.frame_start <= context.frame_idx < args.frame_end:
                raise ToolError("the active CVAT frame must lie inside the requested tracking window")
            count = args.frame_end - args.frame_start
            if count > backend.config.max_frames_per_window:
                raise ToolError(
                    f"window has {count} frames; the admitted SAM window limit is "
                    f"{backend.config.max_frames_per_window}"
                )
            prompt_frame = context.frame_idx - args.frame_start
            try:
                directory = window_resolver(context, args.frame_start, args.frame_end)
                frames = backend.track_window(
                    directory,
                    frame_count=count,
                    text_prompt=args.text_prompt,
                    prompt_box_xyxy=args.prompt_box_xyxy,
                    prompt_frame_index=prompt_frame,
                )
                result_frames = []
                total_objects = 0
                for frame in frames:
                    objects = []
                    global_frame = args.frame_start + frame.frame_index
                    for obj in frame.objects:
                        total_objects += 1
                        if total_objects > 4096:
                            raise ToolError("SAM window exceeded the output object budget")
                        ref, digest = _store_mask(
                            obj.mask,
                            writer=mask_writer,
                            metadata={
                                **scope,
                                "task_id": context.task_id,
                                "frame_idx": global_frame,
                                "provider": "sam3.1-video",
                                "sam_object_id": obj.sam_object_id,
                                "label_name": label,
                            },
                        )
                        objects.append(
                            Sam3TrackedObjectRef(
                                sam_object_id=obj.sam_object_id,
                                bbox_xyxy=obj.bbox_xyxy,
                                score=obj.score,
                                mask_artifact_ref=ref,
                                mask_sha256=digest,
                                label_name=label,
                            )
                        )
                    result_frames.append(
                        Sam3TrackedFrameOutput(frame_idx=global_frame, objects=objects)
                    )
                if not result_frames:
                    raise ToolError("SAM returned no frame outputs for the selected window")
                return Sam3TrackWindowOutput(
                    task_id=context.task_id,
                    frame_start=args.frame_start,
                    frame_end=args.frame_end,
                    frames=result_frames,
                )
            except ToolError:
                raise
            except ToolError:
                raise
            except Exception as exc:
                raise ToolError(f"SAM video propagation was not completed ({type(exc).__name__})") from None

        registry.register(
            Tool(
                name="sam.track_window",
                description=(
                    "Propagate a text or visual box prompt through one authorized bounded "
                    "CVAT frame window. SAM object IDs are window-local; the Harness tracker "
                    "must map them to durable run-level identities."
                ),
                input_schema=Sam3TrackWindowInput,
                output_schema=Sam3TrackWindowOutput,
                risk="inference",
                handler=track_window,
                timeout_s=900.0,
                idempotent=True,
            )
        )
        names.append("sam.track_window")
    return names
