import json
from datetime import date

from sentinel.datasets.cli import main
from sentinel.datasets.contracts import DatasetLicense, DatasetManifest, SequenceRecord


def make_manifest(root):
    sequences = []
    for index, group in enumerate(("camera-a", "camera-b", "camera-c")):
        name = f"seq{index}"
        frame_inventory = root / f"{name}.frames.txt"
        frame_inventory.write_text(f"{name}\n", encoding="utf-8")
        import hashlib
        digest = hashlib.sha256(frame_inventory.read_bytes()).hexdigest()
        sequences.append(SequenceRecord(
            sequence_id=name, split_group=group,
            split=("train", "calibration", "test")[index],
            modalities=["rgb"], annotation_types=["bbox"],
            frame_count=1, frame_inventory=frame_inventory.name,
            frame_inventory_sha256=digest,
        ))
    license_record = DatasetLicense(
        status="approved", license_name="approved fixture",
        terms_url="https://example.invalid/terms", terms_sha256="a" * 64,
        permitted_activities=["training", "evaluation", "commercial_use"],
        reviewed_by="qa", reviewed_on=date(2026, 12, 18),
    )
    return DatasetManifest(
        dataset_id="fixture", release="v1",
        official_url="https://example.invalid/data",
        retrieved_on=date(2026, 12, 18),
        license=license_record, sequences=sequences,
    )


def test_cli_validate_reports_admission(tmp_path, capsys, monkeypatch):
    repo = tmp_path / "checkout"
    repo.mkdir()
    root = tmp_path / "dataset"
    root.mkdir()
    manifest = make_manifest(root)
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(manifest.model_dump(mode="json")), encoding="utf-8")
    monkeypatch.chdir(repo)
    monkeypatch.setattr("sys.argv", [
        "sentinel.datasets", "validate", str(path),
        "--root", str(root), "--repo-root", str(repo),
        "--activity", "evaluation", "--commercial",
    ])
    assert main() == 0
    assert '"status": "admitted"' in capsys.readouterr().out


def test_cli_split_writes_deterministic_external_manifest(tmp_path, capsys, monkeypatch):
    repo = tmp_path / "checkout"
    repo.mkdir()
    root = tmp_path / "dataset"
    root.mkdir()
    manifest = make_manifest(root)
    path = tmp_path / "input.json"
    path.write_text(json.dumps(manifest.model_dump(mode="json")), encoding="utf-8")
    output = tmp_path / "split.json"
    monkeypatch.setattr("sys.argv", [
        "sentinel.datasets", "split", str(path), str(output),
        "--repo-root", str(repo), "--seed", "frozen",
    ])
    assert main() == 0
    result = DatasetManifest.model_validate_json(output.read_text(encoding="utf-8"))
    assert {item.split for item in result.sequences} == {"train", "calibration", "test"}
    assert '"status": "split_manifest_written"' in capsys.readouterr().out
