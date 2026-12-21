"""Autonomy ladder, permission envelope and the commit gate.

The autonomy ceiling is Level 1 for every deployment: prepare only.
The actual mutation authority lives exclusively in the durable dual-review journal.
"""

from __future__ import annotations

from dataclasses import dataclass, field

LEVELS = {
    0: "SHADOW",       # propose only, never stage writes
    1: "REVIEW",       # prepare changes, human approves each commit  (local ceiling)
    2: "SCOPED_AUTO",  # disposable/sandbox task only
    3: "ENVELOPE_AUTO",# real task within a signed envelope
}


@dataclass
class Envelope:
    max_level: int = 1
    grant_id: str | None = None
    allowed_labels: frozenset[str] = frozenset()
    max_objects: int = 0
    task_ids: frozenset[int] = frozenset()

    def allows(self, level: int, task_id: int, label: str, objects_so_far: int) -> bool:
        if level < 0 or level > min(self.max_level, 1):
            return False
        if level >= 2 and (task_id not in self.task_ids or self.grant_id is None):
            return False
        if self.allowed_labels and label not in self.allowed_labels:
            return False
        return objects_so_far < self.max_objects if self.max_objects else True


@dataclass
class CommitGate:
    """Legacy scaffold; never grants mutation authority."""

    approved_batches: set[str] = field(default_factory=set)

    def request(self, batch_id: str) -> None:
        if batch_id in self.approved_batches:
            raise ValueError(f"batch {batch_id} already approved")

    def approve(self, batch_id: str) -> None:
        raise ValueError("legacy approval disabled; use durable dual confirmation")

    def check(self, batch_id: str) -> bool:
        return False


@dataclass
class Budgets:
    frames_per_run: int = 3000
    objects_per_run: int = 20000
    wall_seconds: float = 7200.0
    vlm_calls: int = 200
    _used: dict = field(default_factory=lambda: {"frames": 0, "objects": 0, "wall": 0.0, "vlm": 0})

    _LIMITS = {"frames": "frames_per_run", "objects": "objects_per_run",
               "wall": "wall_seconds", "vlm": "vlm_calls"}

    def spend(self, **amounts: float) -> None:
        """Consume budget atomically: all or nothing, never past a limit."""
        for key, amount in amounts.items():
            if key not in self._used:
                raise ValueError(f"unknown budget {key}")
            if amount < 0:
                raise ValueError("cannot spend a negative amount")
        if self.exhausted():
            raise RuntimeError(f"budget exhausted: {self._used}")
        projected = {k: self._used[k] + amounts.get(k, 0) for k in self._used}
        for key, total in projected.items():
            if total > getattr(self, self._LIMITS[key]):
                raise RuntimeError(f"budget exhausted: {key} {total} > {getattr(self, self._LIMITS[key])}")
        self._used = projected

    def exhausted(self) -> bool:
        """True once a budget is reached: spending another unit would exceed it."""
        u = self._used
        return (
            u["frames"] >= self.frames_per_run
            or u["objects"] >= self.objects_per_run
            or u["wall"] >= self.wall_seconds
            or u["vlm"] >= self.vlm_calls
        )

    def used(self) -> dict:
        return dict(self._used)


class KillSwitch:
    """One flag, three triggers (HUD, voice, double-Esc). Idempotent."""

    def __init__(self) -> None:
        self._tripped = False
        self._reason = ""

    def trip(self, reason: str) -> None:
        if not self._tripped:
            self._tripped = True
            self._reason = reason

    @property
    def tripped(self) -> bool:
        return self._tripped

    @property
    def reason(self) -> str:
        return self._reason

    def require_clear(self) -> None:
        if self._tripped:
            raise RuntimeError(f"kill switch tripped: {self._reason}")