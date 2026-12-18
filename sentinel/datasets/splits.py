"""Deterministic split assignment that keeps complete source groups together."""

from __future__ import annotations

from hashlib import sha256
from math import floor
from typing import Iterable

from sentinel.datasets.contracts import SequenceRecord, Split


def assign_sequence_splits(
    sequences: Iterable[dict],
    *,
    seed: str,
    train: float = 0.70,
    calibration: float = 0.15,
    test: float = 0.15,
) -> dict[str, Split]:
    """Assign split_group IDs, not individual frames or adjacent clips.

    The result is stable for identical inputs and seed. It balances the number
    of source groups, not frame counts; inspect frame totals before freezing
    the split and keep all sequences from one camera/site/session together.
    """
    ratios = {"train": train, "calibration": calibration, "test": test}
    if any(value <= 0 for value in ratios.values()):
        raise ValueError("all split ratios must be positive")
    if abs(sum(ratios.values()) - 1.0) > 1e-9:
        raise ValueError("train, calibration and test ratios must sum to 1")

    groups = sorted({str(item["split_group"]) for item in sequences})
    if len(groups) < 3:
        raise ValueError("at least three independent split groups are required")

    ranked = sorted(
        groups,
        key=lambda group: sha256(f"{seed}\\0{group}".encode("utf-8")).hexdigest(),
    )
    total = len(ranked)
    exact = {name: ratios[name] * total for name in ratios}
    counts = {name: floor(value) for name, value in exact.items()}

    # Ensure all three evaluation partitions exist when there are enough groups.
    for name in ratios:
        if counts[name] == 0:
            counts[name] = 1

    while sum(counts.values()) > total:
        reducible = [name for name in ratios if counts[name] > 1]
        if not reducible:
            raise ValueError("not enough independent groups for the requested split ratios")
        name = max(reducible, key=lambda key: counts[key] - exact[key])
        counts[name] -= 1

    while sum(counts.values()) < total:
        name = max(ratios, key=lambda key: exact[key] - counts[key])
        counts[name] += 1

    result: dict[str, Split] = {}
    cursor = 0
    for name in ("train", "calibration", "test"):
        for group in ranked[cursor:cursor + counts[name]]:
            result[group] = name  # type: ignore[assignment]
        cursor += counts[name]
    return result


def apply_sequence_splits(
    sequences: Iterable[dict],
    assignments: dict[str, Split],
) -> list[dict]:
    """Return copied sequence records with one split per split_group."""
    copied = []
    for item in sequences:
        group = str(item["split_group"])
        if group not in assignments:
            raise ValueError(f"no split assigned for source group {group!r}")
        copied.append({**item, "split": assignments[group]})
    return copied


def validate_split_records(records: Iterable[SequenceRecord]) -> None:
    """Validate independent source-group partitioning and non-empty splits."""
    records = list(records)
    group_splits: dict[str, set[str]] = {}
    split_groups: dict[str, set[str]] = {name: set() for name in ("train", "calibration", "test")}
    for record in records:
        group_splits.setdefault(record.split_group, set()).add(record.split)
        split_groups[record.split].add(record.split_group)
    leakage = [group for group, names in group_splits.items() if len(names) != 1]
    if leakage:
        raise ValueError(f"source groups appear in multiple splits: {sorted(leakage)}")
    empty = [name for name, groups in split_groups.items() if not groups]
    if empty:
        raise ValueError(f"empty dataset splits: {empty}")
