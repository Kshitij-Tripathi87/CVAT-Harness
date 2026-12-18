"""Authenticated CVAT SDK client construction.

The caller obtains the PAT from an OS credential store or an untracked local
secret source and owns the returned client's context-manager lifecycle.
This module never persists, prints or logs the token.
"""

from __future__ import annotations

from sentinel.core.schemas import CvatTarget


def connect_cvat_client(target: CvatTarget, access_token: str):
    """Create an authenticated SDK client for the selected CVAT host.

    Usage:
        with connect_cvat_client(target, token) as client:
            adapter = adapter_for(client, target)
            report = adapter.preflight()

    cvat_sdk.make_client performs the SDK/server compatibility handshake.
    Pin the SDK minor version to the hosted server version after the first
    authenticated preflight; do not suppress compatibility warnings as a
    substitute for testing.
    """
    if not isinstance(access_token, str) or not access_token.strip():
        raise ValueError("a CVAT Personal Access Token is required")
    from cvat_sdk import make_client

    return make_client(target.server_url, access_token=access_token.strip())
