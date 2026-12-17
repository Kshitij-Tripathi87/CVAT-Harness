"""Create a plan request from an explicitly ordered, mounted sequence of files."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import stat

from harness.contracts import Contract, Name, Request
from harness.planning import load_profile
from pydantic import Field

MAX_FRAME_BYTES = 256 * 1024**2
MAX_TOTAL_BYTES = 512 * 1024**3


class Source(Contract):
    organization: Name
    project: Name
    files: list[str] = Field(min_length=1, max_length=100_000)


def fingerprint(root, profile, media, modality):
    if modality not in profile.modalities:
        raise ValueError("unsupported modality")
    # Restrict all paths to immediate regular children of one operator-controlled mount.
    directory = root / profile.data_directory
    if directory.is_symlink():
        raise ValueError("unexpected symlink")
    with os.fdopen(os.open(directory / "source.json", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK),
                   "rb") as fh:
        if not stat.S_ISREG(os.fstat(fh.fileno()).st_mode):
            raise ValueError("source manifest must be regular")
        blob = fh.read(8 * 1024**2 + 1)
        if len(blob) > 8 * 1024**2:
            raise ValueError("manifest too large")
    source = Source.model_validate_json(blob)
    if (source.organization, source.project) != (profile.organization, profile.project):
        raise ValueError("source outside project")
    if len(set(source.files)) != len(source.files):
        raise ValueError("duplicate file")
    checksum = sha256(b"ordered-frame-digests-v1\0")
    total = 0
    for name in source.files:
        if not name or name in (".", "..", "source.json") or "/" in name or "\\" in name:
            raise ValueError("invalid file name")
        fd = os.open(directory / name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as frame:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= MAX_FRAME_BYTES:
                raise ValueError("invalid frame")
            total += info.st_size
            if total > MAX_TOTAL_BYTES:
                raise ValueError("source exceeds budget")
            digest = sha256()
            remaining = info.st_size
            while remaining:
                chunk = frame.read(min(remaining, 1024**2))
                if not chunk:
                    raise ValueError("frame truncated")
                digest.update(chunk)
                remaining -= len(chunk)
            after = os.fstat(fd)
            if (info.st_size, info.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
                raise ValueError("frame changed")
            checksum.update(digest.digest())
    return Request(schema_version="plan.v1", mode="shadow", source_sha256=checksum.hexdigest(),
                   media=media, modality=modality, frame_count=len(source.files))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--media", choices=["images", "sequence"], required=True)
    parser.add_argument("--modality", choices=["rgb", "grayscale", "thermal"], required=True)
    args = parser.parse_args()
    try:
        print(fingerprint(Path("/data"), load_profile(), args.media, args.modality).model_dump_json())
    except (ValueError, OSError):
        print(json.dumps({"status": "blocked", "reason": "invalid_or_unavailable_source"}))
        raise SystemExit(2)
