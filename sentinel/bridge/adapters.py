"""Edition adapters over the official cvat-sdk surface.

Core annotation operations use the shared CVAT task API. Edition-specific
capabilities are isolated here; organization-scoped tasks must always carry an
explicit organization_id so a hosted account cannot accidentally resolve a
same-numbered task in another workspace.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from sentinel.core.schemas import CvatTarget


class CapabilityUnavailable(RuntimeError):
    """Raised instead of silently degrading when the edition lacks a feature."""


class RevisionConflict(RuntimeError):
    """A conditional backend positively rejected the mutation before applying it."""


@dataclass(frozen=True)
class CapabilityReport:
    edition: str
    version: str
    organizations: bool
    sso: bool
    quality_control: bool
    cloud_storage: bool
    writable: bool


class CvatAdapter(Protocol):
    edition: str

    def preflight(self) -> CapabilityReport: ...
    def task_labels(self) -> dict[int, str]: ...
    def frame_count(self) -> int: ...
    def read_frame(self, index: int) -> bytes: ...
    def read_annotations(self) -> dict: ...
    def write_shapes_if_revision(self, shapes: list[dict], revision: str) -> list[int]: ...
    def delete_shapes_if_revision(self, shape_ids: list[int], revision: str) -> None: ...


class _BaseAdapter:
    edition = "community"
    _caps = {"organizations": False, "sso": False, "quality_control": False, "cloud_storage": False}

    def __init__(self, client, target: CvatTarget):
        if target.edition != self.edition:
            raise ValueError(f"{type(self).__name__} cannot serve edition {target.edition!r}")
        self.client = client
        self.target = target
        self._task = client.tasks.retrieve(target.task_id)
        if getattr(self._task, "project_id", target.project_id) != target.project_id:
            raise ValueError("task does not belong to the requested project")

        task_org = getattr(self._task, "organization", None)
        if target.organization_id is not None:
            if task_org != target.organization_id:
                raise ValueError("task organization does not match the requested organization")
        elif task_org is not None:
            raise ValueError(
                f"{self.edition} task is organization-scoped; provide organization_id explicitly"
            )
        if self.edition == "community" and task_org is not None:
            raise ValueError("Community CVAT cannot serve an organization-scoped task")

    def preflight(self) -> CapabilityReport:
        version = self.client.get_server_version() if hasattr(self.client, "get_server_version") else "unknown"
        return CapabilityReport(self.edition, str(version), writable=False, **self._caps)

    def require(self, capability: str) -> None:
        if not self._caps.get(capability, False):
            raise CapabilityUnavailable(f"{capability} is not available on {self.edition} CVAT")

    def task_labels(self) -> dict[int, str]:
        labels = self._task.get_labels()
        mapping = {label.id: label.name for label in labels}
        if not mapping or len(set(mapping.values())) != len(mapping):
            raise ValueError("ambiguous ontology")
        return mapping

    def frame_count(self) -> int:
        return int(self._task.size)

    def read_frame(self, index: int) -> bytes:
        if not 0 <= index < self.frame_count():
            raise ValueError("frame outside task")
        with self._task.get_frame(index, quality="original") as source:
            raw = source.read(32 * 1024**2 + 1)
        if len(raw) > 32 * 1024**2:
            raise ValueError("frame over budget")
        return raw

    def read_annotations(self) -> dict:
        return self._task.get_annotations().to_dict()

    def write_shapes(self, shapes: list[dict]) -> list[int]:
        raise CapabilityUnavailable("unguarded CVAT writes are disabled")

    def delete_shapes(self, shape_ids: list[int]) -> None:
        raise CapabilityUnavailable("unguarded CVAT deletes are disabled")

    def write_shapes_if_revision(self, shapes: list[dict], revision: str) -> list[int]:
        raise CapabilityUnavailable("atomic revision-checked CVAT writes not qualified")

    def delete_shapes_if_revision(self, shape_ids: list[int], revision: str) -> None:
        raise CapabilityUnavailable("atomic revision-checked CVAT deletes not qualified")


class CommunityAdapter(_BaseAdapter):
    edition = "community"


class OnlineAdapter(_BaseAdapter):
    """CVAT Online/Cloud adapter for the shared annotation API.

    The actual account plan and token permissions still need a live preflight;
    these flags describe documented Online product capabilities, not the
    permissions granted to a particular token.
    """

    edition = "online"
    # Only the common task API is assumed here. Optional Online-plan features
    # (quality reports, cloud storage and account permissions) stay unqualified
    # until the live account preflight confirms them.
    _caps = {"organizations": True, "sso": False, "quality_control": False, "cloud_storage": False}


class EnterpriseAdapter(_BaseAdapter):
    edition = "enterprise"
    _caps = {"organizations": True, "sso": True, "quality_control": True, "cloud_storage": True}

    def quality_report(self, job_id: int) -> dict:
        self.require("quality_control")
        return self.client.quality_api.create_report({"job_id": job_id}).to_dict()


def adapter_for(client, target: CvatTarget) -> CvatAdapter:
    """The only place edition choice is made."""
    adapters = {
        "community": CommunityAdapter,
        "online": OnlineAdapter,
        "enterprise": EnterpriseAdapter,
    }
    return adapters[target.edition](client, target)
