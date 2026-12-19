"""Tenant/project/run-scoped S3 artifact store with KMS and digest verification."""
from __future__ import annotations

from hashlib import sha256
from pathlib import PurePosixPath
import re
from typing import Mapping

from sentinel.runtime.contracts import ArtifactRef


class S3ArtifactStore:
    """S3 adapter. A scoped artifact key is immutable and content-addressed.

    The caller supplies the AWS SDK client (normally boto3) so the core package
    has no ambient AWS credentials or region assumptions.
    """

    def __init__(
        self,
        bucket: str,
        *,
        kms_key_id: str,
        s3_client,
        prefix: str = "cvat-harness/artifacts",
    ):
        if not re.fullmatch(r"[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]", bucket):
            raise ValueError("an explicit valid S3 bucket name is required")
        if not kms_key_id or len(kms_key_id) > 256:
            raise ValueError("a customer-managed KMS key is required for artifact encryption")
        clean_prefix = prefix.strip("/")
        if not clean_prefix or any(part in ("", ".", "..") for part in clean_prefix.split("/")):
            raise ValueError("S3 artifact prefix is invalid")
        self.bucket = bucket
        self.kms_key_id = kms_key_id
        self.s3 = s3_client
        self.prefix = clean_prefix

    @staticmethod
    def _scope(scope: Mapping[str, str] | None) -> tuple[str, str, str]:
        required = ("organization_id", "project_id", "run_id")
        if scope is None or set(scope) != set(required):
            raise ValueError("S3 artifacts require organization_id, project_id and run_id scope")
        values = tuple(scope[key] for key in required)
        if any(not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", value) for value in values):
            raise ValueError("S3 artifact scope contains an invalid identifier")
        return values  # type: ignore[return-value]

    def _key(self, scope: Mapping[str, str], digest: str) -> str:
        org, project, run = self._scope(scope)
        return str(PurePosixPath(self.prefix) / org / project / run / digest[:2] / digest)

    def put(
        self,
        payload: bytes,
        *,
        media_type: str,
        scope: Mapping[str, str] | None = None,
    ) -> ArtifactRef:
        if not isinstance(payload, bytes):
            raise TypeError("artifact payload must be bytes")
        if not media_type or len(media_type) > 128:
            raise ValueError("artifact media_type is required")
        if len(payload) > 2_000_000_000:
            raise ValueError("artifact exceeds the 2 GB runtime limit")
        digest = sha256(payload).hexdigest()
        key = self._key(scope or {}, digest)
        self.s3.put_object(
            Bucket=self.bucket,
            Key=key,
            Body=payload,
            ContentType=media_type,
            ServerSideEncryption="aws:kms",
            SSEKMSKeyId=self.kms_key_id,
            Metadata={
                "sha256": digest,
                "organization-id": str(scope["organization_id"]),
                "project-id": str(scope["project_id"]),
                "run-id": str(scope["run_id"]),
            },
        )
        return ArtifactRef(
            uri=f"s3://{self.bucket}/{key}",
            sha256=digest,
            size_bytes=len(payload),
            media_type=media_type,
        )

    def get(self, ref: ArtifactRef, *, scope: Mapping[str, str] | None = None) -> bytes:
        prefix = f"s3://{self.bucket}/"
        if not ref.uri.startswith(prefix):
            raise PermissionError("artifact reference belongs to a different S3 bucket")
        key = ref.uri.removeprefix(prefix)
        segments = key.split("/")
        if (
            len(segments) < 6
            or segments[:len(self.prefix.split("/"))] != self.prefix.split("/")
            or any(part in ("", ".", "..") for part in segments)
            or not re.fullmatch(r"[0-9a-f]{64}", segments[-1])
        ):
            raise ValueError("S3 artifact reference has an invalid key")
        if segments[-1] != ref.sha256:
            raise ValueError("S3 artifact reference digest does not match its URI")
        if scope is None:
            raise PermissionError("S3 artifact reads require the authenticated run scope")
        scope_parts = self._scope(scope)
        expected_prefix = self.prefix.split("/") + list(scope_parts)
        if segments[:len(expected_prefix)] != expected_prefix:
            raise PermissionError("S3 artifact reference is outside the requested tenant/project/run scope")
        response = self.s3.get_object(Bucket=self.bucket, Key=key)
        payload = response["Body"].read()
        if len(payload) != ref.size_bytes or sha256(payload).hexdigest() != ref.sha256:
            raise IOError("S3 artifact size or digest verification failed")
        metadata = response.get("Metadata") or {}
        if metadata.get("sha256") != ref.sha256:
            raise IOError("S3 artifact metadata digest verification failed")
        if (
            metadata.get("organization-id") != scope_parts[0]
            or metadata.get("project-id") != scope_parts[1]
            or metadata.get("run-id") != scope_parts[2]
        ):
            raise PermissionError("S3 artifact metadata scope does not match the requested run")
        if response.get("ServerSideEncryption") not in ("aws:kms", "aws:kms:dsse"):
            raise IOError("S3 artifact is not encrypted with KMS")
        if response.get("SSEKMSKeyId") != self.kms_key_id:
            raise IOError("S3 artifact was not encrypted with the configured KMS key")
        return payload
