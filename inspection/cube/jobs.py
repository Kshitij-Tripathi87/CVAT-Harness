"""Administrator-configured permitted inspection jobs.

The worker serves only jobs listed here; anything else is denied, exactly like
the old hard-coded single-job check. A job entry binds a CVAT task/job pair,
the command it authorizes, its half-open frame range and where its source
frames live.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class InspectionJob:
    task_id: int
    job_id: int
    label: str
    command: str
    frame_start: int
    frame_end: int
    data_dir: str

    @property
    def key(self) -> str:
        return f"{self.task_id}/{self.job_id}"

    def covers(self, index: int) -> bool:
        """Half-open frame range [frame_start, frame_end)."""
        return self.frame_start <= index < self.frame_end

    @classmethod
    def from_dict(cls, raw: dict) -> "InspectionJob":
        if not isinstance(raw, dict):
            raise ValueError("job entry must be an object")
        extra = set(raw) - {"task_id", "job_id", "label", "command",
                            "frame_start", "frame_end", "data_dir"}
        if extra:
            raise ValueError(f"unknown job keys: {sorted(extra)}")
        job = cls(
            task_id=int(raw["task_id"]), job_id=int(raw["job_id"]),
            label=str(raw["label"]), command=str(raw["command"]),
            frame_start=int(raw.get("frame_start", 0)),
            frame_end=int(raw["frame_end"]), data_dir=str(raw["data_dir"]),
        )
        if job.task_id <= 0 or job.job_id <= 0:
            raise ValueError("task and job ids must be positive")
        if not (0 <= job.frame_start < job.frame_end):
            raise ValueError(f"{job.key}: frame_end must exceed frame_start")
        if not job.label or not job.command:
            raise ValueError(f"{job.key}: label and command are required")
        return job


class JobRegistry:
    """An immutable, validated allowlist loaded from JSON."""

    def __init__(self, jobs: list[InspectionJob]):
        keys = [job.key for job in jobs]
        if len(keys) != len(set(keys)):
            raise ValueError("duplicate inspection job")
        self._by_key = {job.key: job for job in jobs}

    @classmethod
    def load(cls, path: str | Path) -> "JobRegistry":
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        if not isinstance(raw, list) or not raw:
            raise ValueError("jobs file must be a non-empty list")
        return cls([InspectionJob.from_dict(entry) for entry in raw])

    def get(self, task_id: int, job_id: int) -> InspectionJob | None:
        return self._by_key.get(f"{int(task_id)}/{int(job_id)}")

    def jobs(self) -> list[InspectionJob]:
        return list(self._by_key.values())

    def commands(self) -> set[str]:
        return {job.command for job in self._by_key.values()}