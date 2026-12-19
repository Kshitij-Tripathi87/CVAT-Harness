"""Deterministic first, VLM fallback second: natural language -> task fields.

The grammar can only express what the schema can represent. The VLM fallback
proposes a structured interpretation, but the harness validates it and shows
it for confirmation; nothing free-form is executable. The compiler can never
select a path, endpoint or credential.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from pydantic import BaseModel, Field

from sentinel.core.schemas import ScenarioName


class CompiledTask(BaseModel):
    """The only fields a command may set."""

    target_labels: list[str] = Field(min_length=1)
    scenario: ScenarioName = "clear_eo"
    frame_start: int = Field(default=0, ge=0)
    frame_end: int = Field(default=0, ge=0)
    mode: str = "SUPERVISED"


SCENARIO_WORDS = {
    "clear": "clear_eo",
    "fog": "foggy_degraded",
    "foggy": "foggy_degraded",
    "thermal": "infrared_thermal",
    "infrared": "infrared_thermal",
    "ir": "infrared_thermal",
    "snow": "seasonal_shift",
    "seasonal": "seasonal_shift",
}
RANGE = re.compile(r"frames?\s+(\d+)\s*(?:-|to|through)\s*(\d+)", re.I)
LABELS = re.compile(r"labels?\s+([a-z0-9_,\s]+)", re.I)
KNOWN = {"person", "vehicle_wheeled", "vehicle_tracked", "aircraft", "uav", "vessel", "equipment_static"}


@dataclass
class CompileResult:
    task: CompiledTask
    source: str  # "grammar" | "vlm" | "confirm"
    question: str | None = None


def compile_command(text: str, vlm=None) -> CompileResult:
    lowered = text.lower()
    start = end = 0
    r = RANGE.search(lowered)
    if r:
        start, end = int(r.group(1)), int(r.group(2)) + 1  # user range is inclusive -> half-open
    scenario = next((v for k, v in SCENARIO_WORDS.items() if re.search(rf"\b{k}\b", lowered)), "clear_eo")
    mode = "AUTONOMOUS_PREPARE" if ("autonomous" in lowered or "prepare" in lowered) else "SUPERVISED"

    m = LABELS.search(lowered)
    if m:
        words = [w.strip() for w in re.split(r"[,\s]+(?:and\s+)?", m.group(1)) if w.strip()]
        labels = [w for w in words if w in KNOWN]
    else:
        labels = [k for k in sorted(KNOWN) if re.search(rf"\b{k}\b", lowered)]

    if labels:
        return CompileResult(
            CompiledTask(target_labels=labels, scenario=scenario, frame_start=start, frame_end=end, mode=mode),
            "grammar",
        )
    if vlm is not None:
        try:
            proposed = vlm.complete_json(
                "You compile an annotation command into strict JSON. Never invent paths or commands.",
                f"Allowed labels {sorted(KNOWN)}. Command: {text!r}",
                CompiledTask,
            )
            return CompileResult(proposed, "confirm", "VLM interpretation: confirm before running")
        except Exception:
            pass
    return CompileResult(
        CompiledTask(target_labels=["person"], scenario=scenario),
        "confirm",
        "I could not find a label; which object should I annotate?",
    )