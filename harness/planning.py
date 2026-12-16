"""Bounded planning only. No media decoding, inference, or mutation."""
import os
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

from harness.contracts import Profile, Request, digest


def load_profile():
    path = Path(os.getenv("PROFILE_PATH", "profiles/synthetic.example.json"))
    return Profile.model_validate_json(path.read_bytes())


def code_version():
    checksum = sha256()
    for package in ("harness", "gateway", "eval", "spikes"):
        for path in sorted(Path(package).rglob("*.py")):
            checksum.update(str(path).encode() + b"\0" + path.read_bytes() + b"\0")
    return {"version": os.getenv("APP_VERSION", "dev"), "code_sha256": checksum.hexdigest()}


def windows(profile: Profile, request: Request):
    """Half-open source ranges. Context may overlap. Owned frames never do."""
    size, overlap = profile.window, profile.overlap
    if request.media == "images":
        overlap = 0
    start = owned_start = 0
    while owned_start < request.frame_count:
        end = min(start + size, request.frame_count)
        yield {"start": start, "end": end, "owned_start": owned_start}
        owned_start, start = end, end - overlap


def plan(profile: Profile, request: Request):
    if request.modality not in profile.modalities:
        raise ValueError("unsupported modality")
    inputs = {
        "scope": [profile.organization, profile.project],
        "profile_sha256": digest(profile.model_dump()),
        "ontology": profile.ontology_revision,
        "memory": profile.memory_revision,
        "policy": profile.policy_revision,
        "models": profile.models,
        "request": request.model_dump(),
        **code_version(),
    }
    return {
        "schema_version": "manifest.v1",
        "id": str(uuid4()),
        "created": datetime.now(timezone.utc).isoformat(),
        "inputs": inputs,
        "input_sha256": digest(inputs),
        "window_count": sum(1 for _ in windows(profile, request)),
        "temporal": request.media == "sequence",
        "status": "planned",
        "source_verified": False,
        "inference_executed": False,
        "automatic_acceptance": False,
        "writeback": False,
        "blocks": ["source_unverified", "calibration_unqualified", "write_service_absent"],
    }
