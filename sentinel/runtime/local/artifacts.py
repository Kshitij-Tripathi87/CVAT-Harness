"""Content-addressed local artifact store for single-host/on-prem development."""
from __future__ import annotations

from hashlib import sha256
import os
from pathlib import Path
import re
from collections.abc import Mapping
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

    @staticmethod
    def _scope_prefix(scope: Mapping[str, str] | None) -> tuple[str, ...]:
        if scope is None:
            return ()
        required = ("organization_id", "project_id", "run_id")
        if set(scope) != set(required):
            raise ValueError("artifact scope must contain organization_id, project_id and run_id only")
        values = tuple(scope[key] for key in required)
        if any(not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", value) for value in values):
            raise ValueError("artifact scope contains an invalid identifier")
        return values

    def put(self, payload: bytes, *, media_type: str, scope: Mapping[str, str] | None = None) -> ArtifactRef:
        if not isinstance(payload, bytes):
            raise TypeError("artifact payload must be bytes")
        if not media_type or len(media_type) > 128:
            raise ValueError("artifact media_type is required")
        digest = sha256(payload).hexdigest()
        scope_prefix = self._scope_prefix(scope)
        scoped_root = self.namespace_root.joinpath(*scope_prefix) if scope_prefix else self.namespace_root
        scoped_root.mkdir(parents=True, exist_ok=True)
        if not scoped_root.resolve().is_relative_to(self.namespace_root):
            raise PermissionError("artifact scope escapes the configured namespace")
        folder = scoped_root / digest[:2]
        folder.mkdir(parents=True, exist_ok=True)
        if folder.is_symlink() or not folder.resolve().is_relative_to(scoped_root):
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
        scoped_uri = "/".join((*scope_prefix, digest)) if scope_prefix else digest
        return ArtifactRef(
            uri=f"local-artifact://{self.namespace}/{scoped_uri}",
            sha256=digest,
            size_bytes=len(payload),
            media_type=media_type,
        )

    def get(self, ref: ArtifactRef, *, scope: Mapping[str, str] | None = None) -> bytes:
        prefix = f"local-artifact://{self.namespace}/"
        if not ref.uri.startswith(prefix):
            raise PermissionError("artifact reference belongs to a different local namespace")
        components = ref.uri.removeprefix(prefix).split("/")
        digest = components[-1]
        if not re.fullmatch(r"[0-9a-f]{64}", digest) or digest != ref.sha256:
            raise ValueError("artifact reference digest is malformed")
        if len(components) not in (1, 4):
            raise ValueError("artifact reference contains an invalid scope path")
        if any(not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", item) for item in components[:-1]):
            raise ValueError("artifact reference contains an invalid tenant scope")
        requested_scope = self._scope_prefix(scope)
        if len(components) == 4 and requested_scope != tuple(components[:-1]):
            raise PermissionError("artifact reference is outside the requested tenant/project/run scope")
        if len(components) == 1 and requested_scope:
            raise PermissionError("unscoped artifacts cannot satisfy a scoped artifact read")
        scoped_root = self.namespace_root.joinpath(*components[:-1]) if len(components) == 4 else self.namespace_root
        path = scoped_root / digest[:2] / digest
        if (
            path.is_symlink()
            or not path.is_file()
            or not path.resolve().is_relative_to(scoped_root)
        ):
            raise FileNotFoundError("artifact is not present in the local store")
        payload = path.read_bytes()
        if sha256(payload).hexdigest() != digest or len(payload) != ref.size_bytes:
            raise IOError("artifact integrity or size check failed")
        return payload
