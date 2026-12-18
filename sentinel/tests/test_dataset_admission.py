import hashlib
from datetime import date

import pytest

from sentinel.datasets.admission import (
    DatasetAdmissionError,
    require_activity,
    require_external_root,
    verify_manifest_files,
)
from sentinel.datasets.contracts import DatasetLicense, DatasetManifest, SequenceRecord
from sentinel.datasets.splits import apply_sequence_splits, assign_sequence_splits, validate_split_records


def approved_license(*activities):
    return DatasetLicense(
        status="approved",
        license_name="test-only reviewed terms",
        terms_url="https://example.invalid/terms",
        terms_sha256="a" * 64,
        permitted_activities=list(activities),
        reviewed_by="reviewer",
        reviewed_on=date(2026, 12, 18),
    )


def sequence(sequence_id, group, split, root, annotations=False):
    inventory_bytes = f"{sequence_id}\\n".encode()
    inventory_path = root / f"{sequence_id}.frames.txt"
    inventory_path.write_bytes(inventory_bytes)
    annotation_path = None
    annotation_digest = None
    if annotations:
        annotation_path = root / f"{sequence_id}.labels.json"
        annotation_path.write_text("{}", encoding="utf-8")
        annotation_digest = hashlib.sha256(annotation_path.read_bytes()).hexdigest()
    return SequenceRecord(
        sequence_id=sequence_id,
        split_group=group,
        split=split,
        modalities=["rgb"],
        annotation_types=["bbox", "track"],
        frame_count=1,
        frame_inventory=inventory_path.name,
        frame_inventory_sha256=hashlib.sha256(inventory_bytes).hexdigest(),
        annotations_file=annotation_path.name if annotation_path else None,
        annotations_sha256=annotation_digest,
    )


def test_license_gate_requires_explicit_commercial_permission():
    manifest = DatasetManifest(
        dataset_id="demo",
        release="v1",
        official_url="https://example.invalid/data",
        retrieved_on=date(2026, 12, 18),
        license=approved_license("training", "evaluation"),
        sequences=[SequenceRecord(
            sequence_id="seq1", split_group="camera1", split="train",
            modalities=["rgb"], annotation_types=["bbox"], frame_count=1,
            frame_inventory="seq1.txt", frame_inventory_sha256="b" * 64,
        )],
    )
    require_activity(manifest, "training")
    with pytest.raises(DatasetAdmissionError, match="commercial use"):
        require_activity(manifest, "training", commercial=True)


def test_unreviewed_license_is_blocked():
    manifest = DatasetManifest(
        dataset_id="demo",
        release="v1",
        official_url="https://example.invalid/data",
        retrieved_on=date(2026, 12, 18),
        license=DatasetLicense(license_name="unknown", terms_url="https://example.invalid/terms"),
        sequences=[SequenceRecord(
            sequence_id="seq1", split_group="camera1", split="train",
            modalities=["thermal"], annotation_types=["mask"], frame_count=1,
            frame_inventory="seq1.txt", frame_inventory_sha256="b" * 64,
        )],
    )
    with pytest.raises(DatasetAdmissionError, match="not approved"):
        require_activity(manifest, "evaluation")


def test_external_root_and_inventory_verification(tmp_path):
    repo = tmp_path / "checkout"
    repo.mkdir()
    data = tmp_path / "public-data"
    data.mkdir()
    record = sequence("seq1", "camera1", "train", data, annotations=True)
    manifest = DatasetManifest(
        dataset_id="demo", release="v1", official_url="https://example.invalid/data",
        retrieved_on=date(2026, 12, 18), license=approved_license("evaluation"),
        sequences=[record],
    )
    assert require_external_root(data, repo) == data.resolve()
    assert verify_manifest_files(manifest, data) == {"files_verified": 2, "frames_declared": 1, "asset_licenses_verified": 0}
    with pytest.raises(DatasetAdmissionError, match="outside"):
        require_external_root(repo / "data", repo)


def test_inventory_digest_mismatch_fails(tmp_path):
    record = sequence("seq1", "camera1", "train", tmp_path)
    (tmp_path / record.frame_inventory).write_text("tampered", encoding="utf-8")
    manifest = DatasetManifest(
        dataset_id="demo", release="v1", official_url="https://example.invalid/data",
        retrieved_on=date(2026, 12, 18), license=approved_license("evaluation"),
        sequences=[record],
    )
    with pytest.raises(DatasetAdmissionError, match="SHA-256 mismatch"):
        verify_manifest_files(manifest, tmp_path)


def test_deterministic_splits_keep_source_groups_together():
    rows = [
        {"sequence_id": f"seq{i}", "split_group": f"camera{i}"}
        for i in range(12)
    ]
    a = assign_sequence_splits(rows, seed="frozen-seed")
    b = assign_sequence_splits(rows, seed="frozen-seed")
    assert a == b
    assert set(a.values()) == {"train", "calibration", "test"}
    split_rows = apply_sequence_splits(rows, a)
    assert len(split_rows) == len(rows)
    assert all(row["split"] == a[row["split_group"]] for row in split_rows)


def test_adjacent_sequences_from_same_camera_cannot_leak():
    rows = [
        {"sequence_id": "clip-a", "split_group": "camera-a"},
        {"sequence_id": "clip-b", "split_group": "camera-a"},
        {"sequence_id": "clip-c", "split_group": "camera-b"},
        {"sequence_id": "clip-d", "split_group": "camera-c"},
    ]
    assignment = assign_sequence_splits(rows, seed="split-v1")
    assert assignment["camera-a"] in {"train", "calibration", "test"}
    assert len(assignment) == 3


def test_manifest_rejects_group_leakage(tmp_path):
    a = sequence("seq1", "same-camera", "train", tmp_path)
    b = sequence("seq2", "same-camera", "test", tmp_path)
    with pytest.raises(ValueError, match="leakage"):
        DatasetManifest(
            dataset_id="demo", release="v1", official_url="https://example.invalid/data",
            retrieved_on=date(2026, 12, 18), license=approved_license("evaluation"),
            sequences=[a, b],
        )


def test_split_validation_requires_all_partitions(tmp_path):
    records = [
        sequence("seq1", "g1", "train", tmp_path),
        sequence("seq2", "g2", "calibration", tmp_path),
        sequence("seq3", "g3", "test", tmp_path),
    ]
    validate_split_records(records)
    with pytest.raises(ValueError, match="empty dataset splits"):
        validate_split_records(records[:2])


def test_per_asset_license_inventory_is_checked_for_commercial_use(tmp_path):
    from datetime import date
    from sentinel.datasets.contracts import AssetLicenseRecord

    record = sequence("seq1", "camera1", "train", tmp_path)
    asset = AssetLicenseRecord(
        asset_id="img001",
        source_url="https://images.example.invalid/001.jpg",
        license_name="CC BY 2.0",
        license_url="https://creativecommons.org/licenses/by/2.0/",
        attribution="Photographer name",
        status="approved",
        permitted_activities=["training", "evaluation", "commercial_use"],
        reviewed_by="reviewer",
        reviewed_on=date(2026, 12, 18),
    )
    inventory = tmp_path / "asset-licenses.jsonl"
    inventory.write_text(asset.model_dump_json() + "\n", encoding="utf-8")
    manifest = DatasetManifest(
        dataset_id="image-data", release="v1",
        official_url="https://example.invalid/data",
        retrieved_on=date(2026, 12, 18),
        license=approved_license("training", "evaluation", "commercial_use"),
        sequences=[record],
        requires_per_asset_license=True,
        asset_license_inventory=inventory.name,
        asset_license_inventory_sha256=hashlib.sha256(inventory.read_bytes()).hexdigest(),
    )
    result = verify_manifest_files(
        manifest, tmp_path, activity="training", commercial=True
    )
    assert result["asset_licenses_verified"] == 1


def test_per_asset_license_blocks_unreviewed_or_noncommercial_asset(tmp_path):
    from datetime import date
    from sentinel.datasets.contracts import AssetLicenseRecord

    record = sequence("seq1", "camera1", "train", tmp_path)
    asset = AssetLicenseRecord(
        asset_id="img001",
        source_url="https://images.example.invalid/001.jpg",
        license_name="CC BY-NC",
        license_url="https://creativecommons.org/licenses/by-nc/4.0/",
        attribution="Photographer name",
        status="approved",
        permitted_activities=["training", "evaluation"],
        reviewed_by="reviewer",
        reviewed_on=date(2026, 12, 18),
    )
    inventory = tmp_path / "asset-licenses.jsonl"
    inventory.write_text(asset.model_dump_json() + "\n", encoding="utf-8")
    manifest = DatasetManifest(
        dataset_id="image-data", release="v1",
        official_url="https://example.invalid/data",
        retrieved_on=date(2026, 12, 18),
        license=approved_license("training", "evaluation", "commercial_use"),
        sequences=[record],
        requires_per_asset_license=True,
        asset_license_inventory=inventory.name,
        asset_license_inventory_sha256=hashlib.sha256(inventory.read_bytes()).hexdigest(),
    )
    with pytest.raises(DatasetAdmissionError, match="commercial use"):
        verify_manifest_files(manifest, tmp_path, activity="training", commercial=True)


def test_per_asset_license_inventory_required_when_declared():
    from datetime import date

    record = SequenceRecord(
        sequence_id="seq1", split_group="camera1", split="train",
        modalities=["rgb"], annotation_types=["bbox"], frame_count=1,
        frame_inventory="seq1.txt", frame_inventory_sha256="b" * 64,
    )
    with pytest.raises(ValueError, match="requires a per-asset"):
        DatasetManifest(
            dataset_id="image-data", release="v1",
            official_url="https://example.invalid/data",
            retrieved_on=date(2026, 12, 18),
            license=approved_license("training", "evaluation"),
            sequences=[record],
            requires_per_asset_license=True,
        )
