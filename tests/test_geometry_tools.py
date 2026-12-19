from __future__ import annotations

import json

import cv2
import numpy as np
import pytest

from sentinel.agent.tools import ToolRegistry
from sentinel.core.schemas import ContextSnapshot
from sentinel.vision.geometry_tools import (
    convert_mask,
    decode_mask_rle,
    encode_mask_rle,
    register_geometry_tools,
)


def context():
    return ContextSnapshot(
        organization_id="org-1",
        project_id="project-1",
        run_id="run-1",
        task_id=10,
        job_id=20,
        frame_idx=0,
        selection=[],
        ontology_revision="labels-v1",
        annotation_revision="a" * 64,
    )


def test_internal_rle_roundtrip_preserves_disconnected_components():
    mask = np.zeros((12, 16), dtype=bool)
    mask[2:6, 2:6] = True
    mask[7:10, 11:15] = True

    encoded = encode_mask_rle(mask)
    decoded = decode_mask_rle(encoded)
    np.testing.assert_array_equal(decoded, mask)
    assert encoded["order"] == "column-major"
    assert encoded["schema_version"] == "mask-rle-u8.v1"


def test_geometry_keeps_all_disconnected_polygon_components():
    mask = np.zeros((20, 30), dtype=bool)
    mask[2:8, 3:9] = True
    mask[11:18, 19:27] = True

    result = convert_mask(mask, epsilon_ratio=0.0, minimum_polygon_iou=0.98)
    assert result["bbox_xyxy"] == (3, 2, 27, 18)
    assert result["area_pixels"] == int(mask.sum())
    assert result["components_count"] == 2
    assert len(result["polygon_components"]) == 2
    assert result["polygon_export_allowed"] is True
    assert result["polygon_raster_iou"] >= 0.98
    np.testing.assert_array_equal(decode_mask_rle(result["rle"]), mask)


def test_geometry_with_holes_forces_canonical_rle_and_withholds_polygons():
    mask = np.zeros((24, 24), dtype=bool)
    mask[3:21, 3:21] = True
    mask[8:16, 8:16] = False

    result = convert_mask(mask, epsilon_ratio=0.0)
    assert result["holes_present"] is True
    assert result["polygon_export_allowed"] is False
    assert result["polygon_components"] == []
    assert result["warnings"] == ["mask_has_holes_use_rle"]
    np.testing.assert_array_equal(decode_mask_rle(result["rle"]), mask)


def test_geometry_tool_stores_scoped_rle_artifact_and_returns_all_parts():
    mask = np.zeros((16, 20), dtype=bool)
    mask[2:6, 2:6] = True
    mask[9:14, 12:18] = True
    saved = []
    registry = ToolRegistry()

    def writer(payload, metadata):
        saved.append((payload, metadata))
        return "artifact://geometry/rle/1"

    register_geometry_tools(
        registry,
        mask_loader=lambda ref, _ctx: mask.copy(),
        artifact_writer=writer,
    )
    result = registry.dispatch(
        "geometry.prepare_mask",
        {
            "mask_artifact_ref": "artifact://mask/input",
            "width": 20,
            "height": 16,
            "epsilon_ratio": 0.0,
            "minimum_polygon_iou": 0.98,
        },
        context(),
    )
    assert result.rle_artifact_ref == "artifact://geometry/rle/1"
    assert len(result.rle_sha256) == 64
    assert len(result.polygon_components) == 2
    assert saved[0][1]["organization_id"] == "org-1"
    assert saved[0][1]["project_id"] == "project-1"
    assert saved[0][1]["run_id"] == "run-1"
    payload = json.loads(saved[0][0])
    np.testing.assert_array_equal(decode_mask_rle(payload), mask)


def test_geometry_tool_rejects_frame_size_mismatch():
    registry = ToolRegistry()
    register_geometry_tools(
        registry,
        mask_loader=lambda *_: np.ones((8, 8), dtype=bool),
        artifact_writer=lambda *_: "artifact://rle/1",
    )
    with pytest.raises(Exception, match="mask geometry preparation failed"):
        registry.dispatch(
            "geometry.prepare_mask",
            {"mask_artifact_ref": "artifact://mask/1", "width": 16, "height": 16},
            context(),
        )
