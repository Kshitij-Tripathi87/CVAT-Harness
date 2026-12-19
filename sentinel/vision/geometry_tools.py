"""Typed geometry tools for canonical masks, RLE and conservative polygons.

The binary mask/RLE is canonical. Polygon output is an export candidate only;
it is withheld when holes or simplification error make the conversion lossy.
"""
from __future__ import annotations

from hashlib import sha256
import json
from typing import Callable

import cv2
import numpy as np
from pydantic import Field

from sentinel.agent.tools import Tool, ToolError, ToolInput, ToolOutput, ToolRegistry
from sentinel.core.schemas import ContextSnapshot


class GeometryConvertInput(ToolInput):
    mask_artifact_ref: str = Field(min_length=1, max_length=512)
    width: int = Field(gt=0, le=16384)
    height: int = Field(gt=0, le=16384)
    epsilon_ratio: float = Field(default=0.002, ge=0.0, le=0.02)
    minimum_polygon_iou: float = Field(default=0.995, ge=0.90, le=1.0)


class GeometryConvertOutput(ToolOutput):
    bbox_xyxy: tuple[int, int, int, int]
    area_pixels: int = Field(gt=0)
    rle_artifact_ref: str = Field(min_length=1, max_length=512)
    rle_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    polygon_components: list[list[int]] = Field(default_factory=list, max_length=256)
    polygon_export_allowed: bool
    polygon_raster_iou: float = Field(ge=0.0, le=1.0)
    holes_present: bool
    components_count: int = Field(ge=1, le=256)
    warnings: list[str] = Field(default_factory=list, max_length=32)


MaskLoader = Callable[[str, ContextSnapshot], np.ndarray]
ArtifactWriter = Callable[[bytes, dict], str]


def encode_mask_rle(mask: np.ndarray) -> dict:
    """Return explicit uncompressed column-major run lengths (Harness RLE v1)."""
    binary = np.asarray(mask, dtype=bool)
    if binary.ndim != 2 or not binary.any():
        raise ValueError("RLE requires a non-empty 2D binary mask")
    flat = binary.reshape(-1, order="F").astype(np.uint8, copy=False)
    changes = np.flatnonzero(np.diff(flat.astype(np.int8))) + 1
    boundaries = np.concatenate(([0], changes, [flat.size]))
    counts = np.diff(boundaries).astype(np.int64).tolist()
    if flat[0]:
        counts.insert(0, 0)
    return {
        "schema_version": "mask-rle-u8.v1",
        "height": int(binary.shape[0]),
        "width": int(binary.shape[1]),
        "order": "column-major",
        "counts": counts,
    }


def decode_mask_rle(payload: dict) -> np.ndarray:
    if payload.get("schema_version") != "mask-rle-u8.v1":
        raise ValueError("unsupported internal RLE schema")
    h, w = payload.get("height"), payload.get("width")
    counts = payload.get("counts")
    if type(h) is not int or type(w) is not int or h <= 0 or w <= 0 or h * w > 100_000_000:
        raise ValueError("invalid RLE dimensions")
    if payload.get("order") != "column-major" or not isinstance(counts, list) or not counts:
        raise ValueError("invalid RLE encoding")
    if any(type(v) is not int or v < 0 for v in counts) or sum(counts) != h * w:
        raise ValueError("RLE counts are invalid or do not cover the frame")
    flat = np.zeros(h * w, dtype=bool)
    offset = 0
    bit = False
    for count in counts:
        if bit and count:
            flat[offset:offset + count] = True
        offset += count
        bit = not bit
    mask = flat.reshape((h, w), order="F")
    if not mask.any():
        raise ValueError("RLE represents an empty mask")
    return mask


def _polygon_components(mask: np.ndarray, epsilon_ratio: float) -> tuple[list[list[int]], bool]:
    binary = np.asarray(mask, dtype=np.uint8)
    contours, hierarchy = cv2.findContours(binary, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_NONE)
    if not contours or hierarchy is None:
        raise ValueError("mask has no polygon contours")
    hierarchy = hierarchy[0]
    holes = any(int(row[3]) >= 0 for row in hierarchy)
    external = [i for i, row in enumerate(hierarchy) if int(row[3]) < 0]
    if len(external) > 256:
        raise ValueError("mask has too many disconnected components for polygon export")
    polygons: list[list[int]] = []
    for index in external:
        contour = contours[index]
        perimeter = cv2.arcLength(contour, True)
        epsilon = max(float(epsilon_ratio) * perimeter, 0.25)
        simplified = cv2.approxPolyDP(contour, epsilon, True).reshape(-1, 2)
        if len(simplified) < 3:
            raise ValueError("polygon simplification produced a degenerate component")
        points = [int(v) for point in simplified for v in point.tolist()]
        if (
            len(points) < 6
            or len(points) % 2
            or any(x < 0 or x >= mask.shape[1] or y < 0 or y >= mask.shape[0]
                   for x, y in zip(points[0::2], points[1::2], strict=True))
        ):
            raise ValueError("polygon contains invalid or out-of-frame coordinates")
        polygons.append(points)
    return polygons, holes


def convert_mask(
    mask: np.ndarray,
    *,
    epsilon_ratio: float = 0.002,
    minimum_polygon_iou: float = 0.995,
) -> dict:
    binary = np.asarray(mask, dtype=bool)
    if binary.ndim != 2 or binary.size == 0:
        raise ValueError("mask must be a non-empty 2D array")
    if binary.shape[0] * binary.shape[1] > 100_000_000:
        raise ValueError("mask exceeds the geometry pixel budget")
    area_pixels = int(binary.sum())
    if area_pixels <= 0:
        raise ValueError("mask is empty")
    if area_pixels >= int(binary.size * 0.999):
        raise ValueError("mask covers effectively the entire frame")
    ys, xs = np.where(binary)
    bbox = (int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1)
    if not (0 <= bbox[0] < bbox[2] <= binary.shape[1]
            and 0 <= bbox[1] < bbox[3] <= binary.shape[0]):
        raise ValueError("mask produced an invalid half-open bounding box")
    polygons, holes = _polygon_components(binary, epsilon_ratio)
    raster = np.zeros(binary.shape, dtype=np.uint8)
    for points in polygons:
        pts = np.asarray(points, dtype=np.int32).reshape(-1, 1, 2)
        cv2.fillPoly(raster, [pts], 1)
    raster_mask = raster > 0
    intersection = int(np.logical_and(binary, raster_mask).sum())
    union = int(np.logical_or(binary, raster_mask).sum())
    iou = intersection / union if union else 0.0
    allowed = (not holes) and iou >= minimum_polygon_iou and bool(polygons)
    return {
        "bbox_xyxy": bbox,
        "area_pixels": area_pixels,
        "rle": encode_mask_rle(binary),
        "polygon_components": polygons if allowed else [],
        "polygon_export_allowed": allowed,
        "polygon_raster_iou": float(iou),
        "holes_present": holes,
        "components_count": len(polygons),
        "warnings": (
            ["mask_has_holes_use_rle"]
            if holes else
            ["polygon_simplification_loss_use_rle"] if not allowed else []
        ),
    }


def register_geometry_tools(
    registry: ToolRegistry,
    *,
    mask_loader: MaskLoader,
    artifact_writer: ArtifactWriter,
) -> list[str]:
    """Register canonical mask validation and conservative polygon preparation."""

    def convert(args: GeometryConvertInput, context: ContextSnapshot) -> GeometryConvertOutput:
        if not all((context.organization_id, context.project_id, context.run_id)):
            raise ToolError("geometry requires authenticated organization/project/run context")
        try:
            mask = mask_loader(args.mask_artifact_ref, context)
            if mask.shape != (args.height, args.width):
                raise ValueError("mask dimensions do not match the original CVAT frame")
            result = convert_mask(
                mask,
                epsilon_ratio=args.epsilon_ratio,
                minimum_polygon_iou=args.minimum_polygon_iou,
            )
            rle_bytes = json.dumps(
                result["rle"], sort_keys=True, separators=(",", ":"), allow_nan=False
            ).encode("utf-8")
            digest = sha256(rle_bytes).hexdigest()
            ref = artifact_writer(
                rle_bytes,
                {
                    "organization_id": context.organization_id,
                    "project_id": context.project_id,
                    "run_id": context.run_id,
                    "task_id": context.task_id,
                    "frame_idx": context.frame_idx,
                    "encoding": "mask-rle-u8.v1",
                    "sha256": digest,
                },
            )
            return GeometryConvertOutput(
                bbox_xyxy=result["bbox_xyxy"],
                area_pixels=result["area_pixels"],
                rle_artifact_ref=ref,
                rle_sha256=digest,
                polygon_components=result["polygon_components"],
                polygon_export_allowed=result["polygon_export_allowed"],
                polygon_raster_iou=result["polygon_raster_iou"],
                holes_present=result["holes_present"],
                components_count=result["components_count"],
                warnings=result["warnings"],
            )
        except ToolError:
            raise
        except Exception as exc:
            raise ToolError(f"mask geometry preparation failed ({type(exc).__name__})") from None

    registry.register(
        Tool(
            name="geometry.prepare_mask",
            description=(
                "Validate a segmenter binary mask, preserve it as canonical column-major "
                "RLE, calculate a half-open raw-frame box, and provide all safe polygon components. "
                "If holes or unacceptable simplification loss exist, polygon export is withheld."
            ),
            input_schema=GeometryConvertInput,
            output_schema=GeometryConvertOutput,
            risk="prepare",
            handler=convert,
            timeout_s=60.0,
            idempotent=True,
        )
    )
    return ["geometry.prepare_mask"]
