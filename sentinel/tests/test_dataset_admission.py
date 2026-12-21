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
    inventory_bytes = f"{sequence_id}\n".encode()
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




def per_asset_manifest(root, license_activities):
    from datetime import date
    from sentinel.datasets.contracts import AssetLicenseRecord, FrameAssetRecord

    image = root / "frame-000.png"
    image.write_bytes(b"fake-image-bytes")
    frame_asset = FrameAssetRecord(
        frame_idx=0, asset_id="img001", relative_path=image.name,
        sha256=hashlib.sha256(image.read_bytes()).hexdigest(), modality="rgb",
    )
    frames_file = root / "seq1.frames.jsonl"
    frames_file.write_text(frame_asset.model_dump_json() + "\n", encoding="utf-8")
    asset_license = AssetLicenseRecord(
        asset_id="img001",
        source_url="https://images.example.invalid/001.jpg",
        license_name="CC BY terms reviewed per asset",
        license_url="https://creativecommons.org/licenses/by/2.0/",
        attribution="Photographer name",
        status="approved",
        permitted_activities=list(license_activities),
        reviewed_by="reviewer",
        reviewed_on=date(2026, 12, 18),
    )
    license_file = root / "asset-licenses.jsonl"
    license_file.write_text(asset_license.model_dump_json() + "\n", encoding="utf-8")
    sequence_record = SequenceRecord(
        sequence_id="seq1", split_group="camera1", split="train",
        modalities=["rgb"], annotation_types=["bbox"], frame_count=1,
        frame_inventory=frames_file.name,
        frame_inventory_sha256=hashlib.sha256(frames_file.read_bytes()).hexdigest(),
    )
    manifest = DatasetManifest(
        dataset_id="image-data", release="v1",
        official_url="https://example.invalid/data",
        retrieved_on=date(2026, 12, 18),
        license=approved_license(*license_activities),
        sequences=[sequence_record],
        requires_per_asset_license=True,
        asset_license_inventory=license_file.name,
        asset_license_inventory_sha256=hashlib.sha256(license_file.read_bytes()).hexdigest(),
    )
    return manifest

def test_per_asset_license_inventory_is_checked_for_commercial_use(tmp_path):
    manifest = per_asset_manifest(
        tmp_path, ("training", "evaluation", "commercial_use")
    )
    result = verify_manifest_files(
        manifest, tmp_path, activity="training", commercial=True
    )
    assert result == {
        "files_verified": 3,
        "frames_declared": 1,
        "asset_licenses_verified": 1,
    }


def test_per_asset_license_blocks_unreviewed_or_noncommercial_asset(tmp_path):
    manifest = per_asset_manifest(tmp_path, ("training", "evaluation"))
    with pytest.raises(DatasetAdmissionError, match="commercial use"):
        verify_manifest_files(manifest, tmp_path, activity="training", commercial=True)


def test_per_asset_inventory_must_cover_every_raw_asset(tmp_path):
    manifest = per_asset_manifest(
        tmp_path, ("training", "evaluation", "commercial_use")
    )
    license_path = tmp_path / "asset-licenses.jsonl"
    license_path.write_text("", encoding="utf-8")
    manifest = manifest.model_copy(update={
        "asset_license_inventory_sha256": hashlib.sha256(license_path.read_bytes()).hexdigest()
    })
    with pytest.raises(DatasetAdmissionError, match="coverage mismatch"):
        verify_manifest_files(manifest, tmp_path, activity="training")
