"""Sequence-level train/cal/test splits.

Hard rule: a scene_id appears in exactly one split. The builder verifies this
and raises on violation, so leakage is a test failure, not a silent bug.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path


@dataclass(frozen=True)
class SplitManifest:
    schema_version: str
    ratios: tuple[float, float, float]
    splits: dict[str, list[str]]  # split -> scene ids

    def to_json(self) -> str:
        return json.dumps(
            {
                "schema_version": self.schema_version,
                "ratios": list(self.ratios),
                "splits": self.splits,
            },
            indent=2,
            sort_keys=True,
        )

    def digest(self) -> str:
        return sha256(self.to_json().encode()).hexdigest()

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(self.to_json(), encoding="utf-8")

    @classmethod
    def load(cls, path: Path) -> "SplitManifest":
        data = json.loads(path.read_text(encoding="utf-8"))
        return cls(data["schema_version"], tuple(data["ratios"]), data["splits"])


def build_manifest(scene_ids: list[str], ratios: tuple[float, float, float] = (0.6, 0.2, 0.2)) -> SplitManifest:
    """Deterministic split by sorted scene id, never by frame."""
    if not scene_ids:
        raise ValueError("no scenes")
    if abs(sum(ratios) - 1.0) > 1e-9:
        raise ValueError("ratios must sum to 1")
    ordered = sorted(set(scene_ids))
    if len(ordered) != len(scene_ids):
        raise ValueError("duplicate scene ids")
    n = len(ordered)
    n_train = max(1, int(n * ratios[0]))
    n_cal = max(1, int(n * ratios[1])) if n >= 3 else 0
    splits = {
        "train": ordered[:n_train],
        "cal": ordered[n_train : n_train + n_cal],
        "test": ordered[n_train + n_cal :],
    }
    _assert_disjoint(splits)
    return SplitManifest("split-manifest.v1", ratios, splits)


def _assert_disjoint(splits: dict[str, list[str]]) -> None:
    seen: set[str] = set()
    for name, ids in splits.items():
        for scene_id in ids:
            if scene_id in seen:
                raise ValueError(f"leak: {scene_id} appears in more than one split")
            seen.add(scene_id)