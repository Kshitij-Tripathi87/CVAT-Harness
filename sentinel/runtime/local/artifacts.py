"""Content-addressed local artifact store for single-host/on-prem development."""
from __future__ import annotations

from hashlib import sha256
import os
from pathlib import Path
import re
import uuid

from sentinel.runtime.contracts import ArtifactRef


class LocalArtifactStore:
    """Local installation adapter; multi-tenant production uses S3/MinIO with IAM/ACLs."""

    def __init__(self, root: str | Path, *, namespace: str = "local"):
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", namespace):
            raise ValueError("artifact namespace must be a safe 1–64 character slug")
        self.root = Path(root).expanduser().resolve()
        self.namespace = namespace
        self.namespace_root = (self.root / namespace).resolve()
        self.namespace_root.mkdir(parents=True, exist_ok=True)
        if not self.namespace_root.is_relative_to(self.root):
            raise ValueError("artifact namespace escapes the configured root")

    def put(self, payload: bytes, *, media_type: str) -> ArtifactRef:
        if not isinstance(payload, bytes):
            raise TypeError("artifact payload must be bytes")
        if not media_type or len(media_type) > 128:
            raise ValueError("artifact media_type is required")
        digest = sha256(payload).hexdigest()
        folder = self.namespace_root / digest[:2]
        folder.mkdir(parents=True, exist_ok=True)
        if folder.is_symlink() or not folder.resolve().is_relative_to(self.namespace_root):
            raise PermissionError("artifact shard escapes the configured namespace")
        target = folder / digest
        if target.is_symlink():
            raise PermissionError("artifact target may not be a symlink")
        if target.exists():
            if sha256(target.read_bytes()).hexdigest() != digest:
                raise IOError("existing content-addressed artifact failed integrity check")
        else:
            temporary = folder / (digest + "." + uuid.uuid4().hex + ".tmp")
            try:
                with temporary.open("xb") as stream:
                    stream.write(payload)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temporary, target)
            finally:
                try:
                    temporary.unlink(missing_ok=True)
                except OSError:
                    pass
        return ArtifactRef(
            uri=f"local-artifact://{self.namespace}/{digest}",
            sha256=digest,
            size_bytes=len(payload),
            media_type=media_type,
        )

    def get(self, ref: ArtifactRef) -> bytes:
        prefix = f"local-artifact://{self.namespace}/"
        if not ref.uri.startswith(prefix):
            raise PermissionError("artifact reference belongs to a different local namespace")
        digest = ref.uri.removeprefix(prefix)
        if not re.fullmatch(r"[0-9a-f]{64}", digest) or digest != ref.sha256:
            raise ValueError("artifact reference digest is malformed")
        path = self.namespace_root / digest[:2] / digest
        if (
            path.is_symlink()
            or not path.is_file()
            or not path.resolve().is_relative_to(self.namespace_root)
        ):
            raise FileNotFoundError("artifact is not present in the local store")
        payload = path.read_bytes()
        if sha256(payload).hexdigest() != digest or len(payload) != ref.size_bytes:
            raise IOError("artifact integrity or size check failed")
        return payload
