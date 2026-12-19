"""Review routing, human locks and the frame-delta breaker.

There is no auto-commit in v1: every band routes to human review. Bands
order the review queue, they are not calibrated probabilities.
"""

from __future__ import annotations

from typing import Any

from sentinel.core.schemas import Proposal

LOCKED_SOURCES = {"human_verified", "manual", "gold_locked"}


def score_and_route(p: Proposal, scenario_cfg: dict[str, Any], defaults: dict[str, Any]) -> Proposal:
    w = scenario_cfg["triage_weights"]
    occ_pen = scenario_cfg["occlusion_penalty"] * p.occlusion_prob
    raw = (
        w["det"] * p.det_conf
        + w["sam_iou"] * p.sam_iou
        + w["temporal"] * p.temporal_iou
        + w["geom"] * p.geom_score
        - occ_pen
    )
    score = max(0.0, min(1.0, round(raw, 4)))
    flags = list(p.flags)
    if p.retries >= defaults["max_retries_per_object"] and score < defaults["review_high_score"]:
        band = "REVIEW_LOW"
        flags.append("max_retries_exhausted")
    elif score >= defaults["review_high_score"]:
        band = "REVIEW_HIGH"
    elif score >= defaults["review_mid_score"]:
        band = "REVIEW_MID"
    else:
        band = "REVIEW_LOW"
    return p.model_copy(update={"composite_score": score, "route": band, "flags": flags})


def should_trip_delta_breaker(
    prev_count: int, curr_count: int, is_scene_cut: bool, max_delta_pct: float = 0.40
) -> tuple[bool, str]:
    """Count jumps are review triggers, never automatic deletion.

    A scene cut resets the comparison; legitimate enters/exits are still
    surfaced to the operator instead of being silently accepted.
    """
    if is_scene_cut or prev_count == 0:
        return False, "ok"
    delta = abs(curr_count - prev_count) / max(1, prev_count)
    if delta > max_delta_pct:
        return True, f"count_jump_{prev_count}_to_{curr_count}_{delta:.0%}"
    return False, "ok"


def is_shape_protected(cvat_shape_attrs: dict[str, Any], allow_overwrite_human: bool = False) -> bool:
    if allow_overwrite_human:
        return False
    source = str(cvat_shape_attrs.get("source", "")).lower()
    return source in LOCKED_SOURCES or bool(cvat_shape_attrs.get("verified", False))