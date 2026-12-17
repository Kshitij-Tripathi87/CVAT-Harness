"""Verify staged regular files without making network requests or loading weights."""
import os
import stat
from hashlib import file_digest
from pathlib import Path

from harness.contracts import Profile


def verify(profile: Profile, root: Path):
    if not profile.models:
        raise ValueError("no approved model pins")
    for name, expected in profile.models.items():
        fd = os.open(root / name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as source:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise ValueError("expected a regular model file")
            if file_digest(source, "sha256").hexdigest() != expected:
                raise ValueError("model digest mismatch")
    return {"verified_files": len(profile.models), "inference_executed": False}
