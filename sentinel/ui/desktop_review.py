"""Windows desktop entry for an authenticated controller's persisted mutation review."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import time
from pathlib import Path

from sentinel.core.confirmation import ReviewError
from sentinel.core.writeback import MutationService


def _show_native(request: dict) -> dict:
    if os.name != "nt":
        raise ReviewError("the desktop review requires Windows")
    executable = Path(os.environ["LOCALAPPDATA"]) / "Programs/CVATHarnessInspection/Companion.exe"
    # Provision the approved build digest with the workstation configuration.
    expected = os.environ.get("CVAT_HARNESS_COMPANION_SHA256", "")
    if hashlib.sha256(executable.read_bytes()).hexdigest() != expected:
        raise ReviewError("desktop companion does not match the approved build")
    remaining = request["expires"] - time.time()
    if remaining <= 0:
        raise ReviewError("review expired")
    process = subprocess.run(
        [str(executable), "--review"], input=json.dumps(request, ensure_ascii=True),
        capture_output=True, text=True, encoding="ascii", timeout=remaining, check=False,
    )
    if process.returncode != 0:
        raise ReviewError("review cancelled or local speech unavailable")
    return json.loads(process.stdout)


def review_on_desktop(service: MutationService, review_id: str):
    """Display persisted scope and batch, obtain both inputs, then dispatch once."""
    row = service.journal.inspect(service.scope, service.session_id, service.principal, review_id)
    if row["state"] != "pending" or row["expires_at"] <= time.time():
        raise ReviewError("a fresh pending review is required")
    details = {
        "operation": row["operation"], "target": service.adapter.target.model_dump(),
        "actor": row["actor"], "revision": row["revision"], "batch": json.loads(row["payload"]),
    }
    request = {"digest": row["confirmation_digest"], "challenge": row["challenge"],
               "expires": row["expires_at"], "details": json.dumps(details, indent=2)}
    try:
        receipt = _show_native(request)
        if receipt["digest"] != request["digest"]:
            raise ReviewError("desktop returned a different review")
        service.confirm_verbal(review_id, request["digest"], receipt["transcript"])
        service.confirm_screen(review_id, request["digest"])
    except Exception:
        service.cancel_review(review_id)
        raise
    return service.commit(review_id) if row["operation"] == "create" else service.undo(review_id)
