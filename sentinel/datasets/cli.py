"""CLI for license-aware public dataset admission and sequence splitting.

Examples:
    python -m sentinel.datasets validate /data/flir/manifest.json --root /data/flir --repo-root .
    python -m sentinel.datasets split /data/flir/manifest.json /data/flir/manifest.split.json --repo-root . --seed flir-v1
"""

from __future__ import annotations

import argparse
import json
import os
import tempfile
from pathlib import Path

from sentinel.datasets.admission import (\n    DatasetAdmissionError,
    require_activity,
    require_external_root,
    verify_manifest_files,
)
from sentinel.datasets.contracts import DatasetManifest
from sentinel.datasets.splits import assign_sequence_splits, validate_split_records


def _read_manifest(path: Path) -> DatasetManifest:
    payload = json.loads(path.read_text(encoding="utf-8"))
    return DatasetManifest.model_validate(payload)


def _write_manifest(path: Path, manifest: DatasetManifest) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    encoded = json.dumps(manifest.model_dump(mode="json"), indent=2, sort_keys=True) + "\n"
    descriptor, temporary = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as destination:
            destination.write(encoded)
            destination.flush()
            os.fsync(destination.fileno())
        os.replace(temporary, path)
    except Exception:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
        raise


def validate_command(args: argparse.Namespace) -> int:
    repo = Path(args.repo_root).resolve(strict=True)
    root = require_external_root(args.root, repo)
    manifest = _read_manifest(Path(args.manifest))
    require_activity(manifest, args.activity, commercial=args.commercial)
    totals = verify_manifest_files(
        manifest, root, activity=args.activity, commercial=args.commercial
    )
    validate_split_records(manifest.sequences)
    print(json.dumps({
        "status": "admitted",
        "dataset_id": manifest.dataset_id,
        "release": manifest.release,
        "activity": args.activity,
        "commercial": args.commercial,
        **totals,
    }, sort_keys=True))
    return 0


def split_command(args: argparse.Namespace) -> int:
    repo = Path(args.repo_root).resolve(strict=True)
    output = require_external_root(args.output, repo)
    manifest = _read_manifest(Path(args.manifest))
    assignments = assign_sequence_splits(
        [item.model_dump(mode="json") for item in manifest.sequences],
        seed=args.seed,
        train=args.train,
        calibration=args.calibration,
        test=args.test,
    )
    sequences = []
    for item in manifest.sequences:
        data = item.model_dump(mode="json")
        data["split"] = assignments[item.split_group]
        sequences.append(data)
    revised = DatasetManifest.model_validate({
        **manifest.model_dump(mode="json"),
        "sequences": sequences,
    })
    _write_manifest(output, revised)
    print(json.dumps({
        "status": "split_manifest_written",
        "dataset_id": revised.dataset_id,
        "sequence_count": len(revised.sequences),
        "group_counts": {
            split: len({item.split_group for item in revised.sequences if item.split == split})
            for split in ("train", "calibration", "test")
        },
        "output": str(output),
    }, sort_keys=True))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m sentinel.datasets")
    subparsers = parser.add_subparsers(dest="command", required=True)

    validate = subparsers.add_parser("validate", help="check license, split and inventory evidence")
    validate.add_argument("manifest")
    validate.add_argument("--root", required=True, help="dataset root outside the Git checkout")
    validate.add_argument("--repo-root", default=".")
    validate.add_argument("--activity", choices=("training", "evaluation", "fine_tuning", "redistribution"), required=True)
    validate.add_argument("--commercial", action="store_true")
    validate.set_defaults(handler=validate_command)

    split = subparsers.add_parser("split", help="assign complete source groups to train/calibration/test")
    split.add_argument("manifest")
    split.add_argument("output")
    split.add_argument("--repo-root", default=".")
    split.add_argument("--seed", required=True)
    split.add_argument("--train", type=float, default=0.70)
    split.add_argument("--calibration", type=float, default=0.15)
    split.add_argument("--test", type=float, default=0.15)
    split.set_defaults(handler=split_command)
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    try:
        return args.handler(args)
    except (DatasetAdmissionError, OSError, ValueError, json.JSONDecodeError) as exc:
        parser.error(str(exc))
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
