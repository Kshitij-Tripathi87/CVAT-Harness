"""Fail-closed licensing and data-root checks for public datasets."""

from __future__ import annotations

import hashlib
from pathlib import Path

from sentinel.datasets.contracts import (
    Activity,
    AssetLicenseRecord,
    DatasetManifest,
    FrameAssetRecord,
)


class DatasetAdmissionError(RuntimeError):
    """Dataset cannot be used for the requested purpose under recorded terms."""


def require_activity(
    manifest: DatasetManifest,
    activity: Activity,
    *,
    commercial: bool = False,
) -> None:
    """Require human-reviewed terms explicitly permitting the requested use."""
    license_record = manifest.license
    if license_record.status != "approved":
        raise DatasetAdmissionError(
            f"{manifest.dataset_id}: license status is {license_record.status!r}, not approved"
        )
    if activity not in license_record.permitted_activities:
        raise DatasetAdmissionError(
            f"{manifest.dataset_id}: license does not record permission for {activity!r}"
        )
    if commercial and "commercial_use" not in license_record.permitted_activities:
        raise DatasetAdmissionError(
            f"{manifest.dataset_id}: commercial use is not approved by the recorded terms"
        )


def require_external_root(root: str | Path, repository_root: str | Path) -> Path:
    """Reject dataset roots inside the checkout, including symlink-resolved paths."""
    data_root = Path(root).expanduser().resolve(strict=False)
    checkout = Path(repository_root).expanduser().resolve(strict=True)
    if data_root == checkout or checkout in data_root.parents:
        raise DatasetAdmissionError("dataset root must be outside the Git checkout")
    return data_root


def _safe_relative(root: Path, relative_name: str) -> Path:
    candidate = (root / relative_name).resolve(strict=True)
    if candidate != root and root not in candidate.parents:
        raise DatasetAdmissionError(f"manifest path escapes dataset root: {relative_name}")
    if not candidate.is_file():
        raise DatasetAdmissionError(f"dataset inventory file is not a regular file: {relative_name}")
    return candidate


def sha256_file(path: str | Path) -> str:
    """Hash a file in bounded chunks; do not load large inventories into RAM."""
    digest = hashlib.sha256()
    with Path(path).open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_manifest_files(
    manifest: DatasetManifest,
    root: str | Path,
    *,
    activity: Activity | None = None,
    commercial: bool = False,
) -> dict[str, int]:
    """Verify sequence inventories and optional per-asset license evidence."""
    data_root = Path(root).expanduser().resolve(strict=True)
    checked = 0
    frames = 0
    expected_asset_ids: set[str] = set()
    for sequence in manifest.sequences:
        inventory = _safe_relative(data_root, sequence.frame_inventory)
        actual = sha256_file(inventory)
        if actual != sequence.frame_inventory_sha256:
            raise DatasetAdmissionError(
                f"{sequence.sequence_id}: frame inventory SHA-256 mismatch"
            )
        checked += 1
        frames += sequence.frame_count
        if manifest.requires_per_asset_license:
            observed_frames: set[int] = set()
            with inventory.open("r", encoding="utf-8") as source:
                for line_number, line in enumerate(source, start=1):
                    if not line.strip():
                        continue
                    try:
                        item = FrameAssetRecord.model_validate_json(line)
                    except ValueError as exc:
                        raise DatasetAdmissionError(
                            f"{sequence.sequence_id}: invalid frame inventory record at line {line_number}: {exc}"
                        ) from exc
                    if item.frame_idx >= sequence.frame_count:
                        raise DatasetAdmissionError(
                            f"{sequence.sequence_id}: frame index {item.frame_idx} is out of range"
                        )
                    if item.asset_id in expected_asset_ids:
                        raise DatasetAdmissionError(f"duplicate asset ID in frame inventories: {item.asset_id}")
                    expected_asset_ids.add(item.asset_id)
                    observed_frames.add(item.frame_idx)
                    asset_path = _safe_relative(data_root, item.relative_path)
                    if sha256_file(asset_path) != item.sha256:
                        raise DatasetAdmissionError(
                            f"{sequence.sequence_id}: source asset SHA-256 mismatch for {item.asset_id}"
                        )
                    checked += 1
            if observed_frames != set(range(sequence.frame_count)):
                raise DatasetAdmissionError(
                    f"{sequence.sequence_id}: frame inventory coverage mismatch "
                    f"(expected {sequence.frame_count} frames, found {len(observed_frames)})"
                )
        if sequence.annotations_file is not None:
            annotations = _safe_relative(data_root, sequence.annotations_file)
            if sha256_file(annotations) != sequence.annotations_sha256:
                raise DatasetAdmissionError(
                    f"{sequence.sequence_id}: annotation SHA-256 mismatch"
                )
            checked += 1

    assets_checked = 0
    if manifest.asset_license_inventory is not None:
        asset_file = _safe_relative(data_root, manifest.asset_license_inventory)
        if sha256_file(asset_file) != manifest.asset_license_inventory_sha256:
            raise DatasetAdmissionError("per-asset license inventory SHA-256 mismatch")
        seen: set[str] = set()
        with asset_file.open("r", encoding="utf-8") as source:
            for line_number, line in enumerate(source, start=1):
                if not line.strip():
                    continue
                try:
                    record = AssetLicenseRecord.model_validate_json(line)
                except ValueError as exc:
                    raise DatasetAdmissionError(
                        f"invalid per-asset license record at line {line_number}: {exc}"
                    ) from exc
                if record.asset_id in seen:
                    raise DatasetAdmissionError(f"duplicate per-asset license ID: {record.asset_id}")
                seen.add(record.asset_id)
                if record.status != "approved":
                    raise DatasetAdmissionError(
                        f"asset {record.asset_id}: license status is {record.status!r}, not approved"
                    )
                if activity is not None and activity not in record.permitted_activities:
                    raise DatasetAdmissionError(
                        f"asset {record.asset_id}: does not permit {activity!r}"
                    )
                if commercial and "commercial_use" not in record.permitted_activities:
                    raise DatasetAdmissionError(
                        f"asset {record.asset_id}: commercial use is not approved"
                    )
                assets_checked += 1
        if manifest.requires_per_asset_license and seen != expected_asset_ids:
            missing = sorted(expected_asset_ids - seen)
            extra = sorted(seen - expected_asset_ids)
            raise DatasetAdmissionError(
                f"per-asset license coverage mismatch: missing={missing[:10]}, extra={extra[:10]}"
            )
        checked += 1

    return {
        "files_verified": checked,
        "frames_declared": frames,
        "asset_licenses_verified": assets_checked,
    }
