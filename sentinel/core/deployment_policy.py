"""Fail-closed payload admission for optional development cloud providers.

Approval is supplied by an administrator as an exact SHA-256 inventory of
authorized non-sensitive bytes. An API header or model output is never approval.
No network-level or data-classification guarantee is inferred from this gate.
"""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json
import os
import re


@dataclass(frozen=True)
class DataEgressPolicy:
    profile: str = "production_onprem"
    approved: tuple[tuple[str, str], ...] = ()

    def __post_init__(self):
        if self.profile not in ("production_onprem", "development_cloud", "disconnected_desktop"):
            raise ValueError("unknown deployment profile")
        if any(kind not in ("text", "audio", "image") or not re.fullmatch("[a-f0-9]{64}", digest)
               for kind, digest in self.approved):
            raise ValueError("invalid approved non-sensitive digest inventory")

    @classmethod
    def from_env(cls, env=None):
        env = os.environ if env is None else env
        manifest = json.loads(env.get("HARNESS_APPROVED_CLOUD_PAYLOADS", "{}"))
        if not isinstance(manifest, dict) or any(not isinstance(v, list) for v in manifest.values()):
            raise ValueError("invalid approved payload inventory")
        return cls(env.get("HARNESS_DEPLOYMENT_PROFILE", "production_onprem"),
                   tuple((kind, digest) for kind, values in manifest.items() for digest in values))

    def allows_external(self, kind: str, payload: bytes) -> bool:
        return (self.profile == "development_cloud" and type(payload) is bytes
                and (kind, sha256(payload).hexdigest()) in self.approved)
