import pytest

from sentinel.bridge.adapters import (
    CapabilityUnavailable,
    CommunityAdapter,
    EnterpriseAdapter,
    adapter_for,
)
from sentinel.core.schemas import CvatTarget
from sentinel.tests.fakes import FakeClient, FakeTask


def target(edition="community", organization_id=None):
    return CvatTarget(edition=edition, server_url="http://127.0.0.1:8080",
                      organization_id=organization_id, project_id=2, task_id=3)


def test_adapter_selection_by_edition():
    client = FakeClient()
    assert isinstance(adapter_for(client, target()), CommunityAdapter)
    ent = FakeClient(FakeTask(organization=9))
    assert isinstance(adapter_for(ent, target("enterprise", 9)), EnterpriseAdapter)


def test_edition_mismatch_rejected():
    with pytest.raises(ValueError):
        CommunityAdapter(FakeClient(), target("enterprise", 9))
    with pytest.raises(ValueError):
        EnterpriseAdapter(FakeClient(), target())


def test_project_scope_enforced():
    with pytest.raises(ValueError):
        CommunityAdapter(FakeClient(FakeTask(project_id=99)), target())


def test_organization_scope():
    with pytest.raises(ValueError):
        EnterpriseAdapter(FakeClient(FakeTask(organization=None)), target("enterprise", 9))
    with pytest.raises(ValueError):
        EnterpriseAdapter(FakeClient(FakeTask(organization=8)), target("enterprise", 9))


def test_capability_parity_and_enterprise_extras():
    c = adapter_for(FakeClient(), target()).preflight()
    e = adapter_for(FakeClient(FakeTask(organization=9)), target("enterprise", 9)).preflight()
    assert (c.organizations, c.sso) == (False, False)
    assert (e.organizations, e.sso, e.quality_control) == (True, True, True)
    with pytest.raises(CapabilityUnavailable):
        adapter_for(FakeClient(), target()).require("organizations")


def test_read_and_write_roundtrip():
    task = FakeTask()
    a = adapter_for(FakeClient(task), target())
    assert a.frame_count() == 4
    assert a.read_frame(0).startswith(b"\x89PNG")
    with pytest.raises(ValueError):
        a.read_frame(4)
    ids = a.write_shapes([{"label_id": 1, "type": "rectangle", "points": [1, 1, 5, 5],
                           "frame": 0, "attributes": []}])
    assert len(ids) == 1
    a.delete_shapes(ids)
    assert a.read_annotations()["shapes"] == []


def test_unknown_label_rejected():
    a = adapter_for(FakeClient(), target())
    with pytest.raises(ValueError):
        a.write_shapes([{"label_id": 99, "type": "rectangle", "points": [1, 1, 5, 5], "frame": 0}])