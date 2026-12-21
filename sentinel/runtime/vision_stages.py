"""Built-in bounded vision stage handlers for the portable StageWorker."""
from __future__ import annotations

from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import numpy as np
from PIL import Image

from sentinel.runtime.contracts import ArtifactRef
from sentinel.runtime.worker import StageContext, StageWorker
from sentinel.vision.geometry_tools import convert_mask
from sentinel.vision.optical_flow import propagate_mask, visibility_hold
from sentinel.vision.sam3_backend import Sam3Backend


def _artifact_ref(value: Any) -> ArtifactRef:
    if not isinstance(value, dict):
        raise ValueError("artifact reference must be a JSON object")
    return ArtifactRef(
        uri=str(value["uri"]),
        sha256=str(value["sha256"]),
        size_bytes=int(value["size_bytes"]),
        media_type=str(value["media_type"]),
    )


def _load_rgb(ctx: StageContext, value: Any) -> np.ndarray:
    payload = ctx.get_artifact(_artifact_ref(value))
    with Image.open(BytesIO(payload)) as image:
        return np.asarray(image.convert("RGB"), dtype=np.uint8)


def _load_mask(ctx: StageContext, value: Any, width: int, height: int) -> np.ndarray:
    ref = _artifact_ref(value)
    raw = ctx.get_artifact(ref)
    if len(raw) != width * height:
        raise ValueError("binary mask artifact size does not match its declared dimensions")
    return np.frombuffer(raw, dtype=np.uint8).reshape((height, width)) > 0


def _store_mask(ctx: StageContext, mask: np.ndarray) -> dict[str, Any]:
    raw = np.ascontiguousarray(mask.astype(np.uint8)).tobytes()
    ref = ctx.put_artifact(raw, media_type="application/x-harness-mask-u8")
    return {
        "uri": ref.uri,
        "sha256": ref.sha256,
        "size_bytes": ref.size_bytes,
        "media_type": ref.media_type,
    }


def _validate_label(payload: dict[str, Any]) -> str | None:
    label = payload.get("label_name")
    if label is None:
        return None
    allowed = payload.get("approved_label_names")
    if not isinstance(allowed, list) or label not in allowed:
        raise ValueError("label is not in the frozen, authorized CVAT ontology snapshot")
    return str(label)


def register_cpu_vision_stages(worker: StageWorker) -> list[str]:
    """Register geometry and pixel-flow stages; both run without VLM or GPU."""

    def geometry_stage(ctx: StageContext) -> dict[str, Any]:
        p = ctx.lease.payload
        width, height = int(p["width"]), int(p["height"])
        mask = _load_mask(ctx, p["mask_artifact"], width, height)
        result = convert_mask(
            mask,
            epsilon_ratio=float(p.get("epsilon_ratio", 0.002)),
            minimum_polygon_iou=float(p.get("minimum_polygon_iou", 0.995)),
        )
        rle_bytes = json.dumps(
            result["rle"], sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode("utf-8")
        rle_ref = ctx.put_artifact(rle_bytes, media_type="application/vnd.cvat-harness.mask-rle+json")
        return {
            "frame_idx": int(p["frame_idx"]),
            "bbox_xyxy": list(result["bbox_xyxy"]),
            "area_pixels": result["area_pixels"],
            "rle_artifact": {
                "uri": rle_ref.uri,
                "sha256": rle_ref.sha256,
                "size_bytes": rle_ref.size_bytes,
                "media_type": rle_ref.media_type,
            },
            "polygon_components": result["polygon_components"],
            "polygon_export_allowed": result["polygon_export_allowed"],
            "polygon_raster_iou": result["polygon_raster_iou"],
            "holes_present": result["holes_present"],
            "components_count": result["components_count"],
            "warnings": result["warnings"],
        }

    worker.register("geometry.prepare_mask", geometry_stage)

    def flow_stage(ctx: StageContext) -> dict[str, Any]:
        p = ctx.lease.payload
        previous_idx = int(p["previous_frame_idx"])
        current_idx = int(p["current_frame_idx"])
        if current_idx != previous_idx + 1:
            raise ValueError("optical-flow stage accepts adjacent frames only")
        output = {
            "previous_frame_idx": previous_idx, "current_frame_idx": current_idx,
            "review_required": True, "identity_verified": False, "exit_verified": False,
            "bbox_xyxy": None, "mask_artifact": None,
        }
        hold = visibility_hold(
            p.get("previous_visibility", "unreviewed"), p.get("current_visibility", "unreviewed")
        )
        if hold:
            return {**output, "confidence": 0.0, "forward_backward_error": None,
                    "abstained": True, "reason": hold}
        previous = _load_rgb(ctx, p["previous_frame_artifact"])
        current = _load_rgb(ctx, p["current_frame_artifact"])
        mask = _load_mask(ctx, p["mask_artifact"], previous.shape[1], previous.shape[0])
        result = propagate_mask(
            previous,
            current,
            mask,
            min_confidence=float(p.get("min_confidence", 0.55)),
            max_fb_error=float(p.get("max_forward_backward_error", 2.5)),
            min_pixels=int(p.get("min_pixels", 8)),
        )
        output.update({
            "confidence": result.confidence,
            "forward_backward_error": result.forward_backward_error,
            "abstained": result.abstained,
            "reason": result.reason,
            "bbox_xyxy": list(result.bbox_xyxy) if result.bbox_xyxy else None,
        })
        if not result.abstained:
            output["mask_artifact"] = _store_mask(ctx, result.mask)
        return output

    worker.register("track.optical_flow", flow_stage)
    return ["geometry.prepare_mask", "track.optical_flow"]


def register_sam3_image_stage(worker: StageWorker, backend: Sam3Backend) -> str:
    """Register a prompted SAM3 image stage; outputs are artifact refs only."""

    def handler(ctx: StageContext) -> dict[str, Any]:
        p = ctx.lease.payload
        label = _validate_label(p)
        rgb = _load_rgb(ctx, p["frame_artifact"])
        box = p.get("box_prompt_xyxy")
        candidates = backend.segment_image(
            rgb,
            text_prompt=p.get("text_prompt"),
            box_prompt_xyxy=tuple(int(v) for v in box) if box is not None else None,
            confidence_threshold=float(p.get("confidence_threshold", 0.5)),
        )
        output = []
        for candidate in candidates:
            output.append({
                "sam_object_index": candidate.object_index,
                "label_name": label,
                "score": candidate.score,
                "bbox_xyxy": list(candidate.bbox_xyxy),
                "mask_artifact": _store_mask(ctx, candidate.mask),
            })
        return {
            "task_id": ctx.lease.payload.get("task_id"),
            "frame_idx": int(p["frame_idx"]),
            "model_id": backend.config.image_checkpoint.model_id,
            "model_version": backend.config.image_checkpoint.version,
            "candidates": output,
        }

    worker.register("sam3.segment_image", handler)
    return "sam3.segment_image"


def register_sam3_video_stage(worker: StageWorker, backend: Sam3Backend) -> str:
    """Register SAM3.1 video propagation over an artifact-backed bounded frame window."""

    def handler(ctx: StageContext) -> dict[str, Any]:
        p = ctx.lease.payload
        label = _validate_label(p)
        frame_start = int(p["frame_start"])
        frames = p.get("frames")
        if not isinstance(frames, list) or not frames:
            raise ValueError("SAM video stage requires an ordered frame artifact list")
        frame_count = len(frames)
        if frame_count > backend.config.max_frames_per_window:
            raise ValueError("SAM video stage exceeds the configured frame-window budget")
        frame_end = frame_start + frame_count
        prompt_frame = int(p.get("prompt_frame_index", 0))
        with TemporaryDirectory(prefix="cvat-harness-sam-window-") as temporary:
            directory = Path(temporary)
            for local_idx, artifact in enumerate(frames):
                payload = ctx.get_artifact(_artifact_ref(artifact))
                with Image.open(BytesIO(payload)) as image:
                    image.convert("RGB").save(directory / f"{local_idx:06d}.jpg", quality=95)
            box = p.get("prompt_box_xyxy")
            propagated = backend.track_window(
                directory,
                frame_count=frame_count,
                text_prompt=p.get("text_prompt"),
                prompt_box_xyxy=tuple(int(v) for v in box) if box is not None else None,
                prompt_frame_index=prompt_frame,
                max_frames=frame_count,
            )
            frame_outputs = []
            for item in propagated:
                objects = []
                for obj in item.objects:
                    objects.append({
                        "sam_object_id": obj.sam_object_id,
                        "label_name": label,
                        "score": obj.score,
                        "bbox_xyxy": list(obj.bbox_xyxy),
                        "mask_artifact": _store_mask(ctx, obj.mask),
                    })
                frame_outputs.append({
                    "frame_idx": frame_start + item.frame_index,
                    "objects": objects,
                })
        return {
            "task_id": p.get("task_id"),
            "frame_start": frame_start,
            "frame_end": frame_end,
            "model_id": backend.config.video_checkpoint.model_id,
            "model_version": backend.config.video_checkpoint.version,
            "frames": frame_outputs,
        }

    worker.register("sam3.track_window", handler)
    return "sam3.track_window"
