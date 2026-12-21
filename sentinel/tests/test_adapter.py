import pytest

from sentinel.bridge.connection import connect_cvat_client

from sentinel.bridge.adapters import (
    CapabilityUnavailable,
    CommunityAdapter,
    EnterpriseAdapter,
    OnlineAdapter,
    adapter_for,
)
from sentinel.core.schemas import CvatTarget
from sentinel.tests.fakes import ConditionalFakeAdapter, FakeClient, FakeTask


def target(edition="community", organization_id=None):
    host = "https://app.cvat.ai" if edition == "online" else "http://127.0.0.1:8080"
    return CvatTarget(edition=edition, server_url=host,
                      organization_id=organization_id, project_id=2, task_id=3)


def test_adapter_selection_by_edition():
    client = FakeClient()
    assert isinstance(adapter_for(client, target()), CommunityAdapter)
    ent = FakeClient(FakeTask(organization=9))
    assert isinstance(adapter_for(ent, target("enterprise", 9)), EnterpriseAdapter)
    online = FakeClient()
    assert isinstance(adapter_for(online, target("online")), OnlineAdapter)


def test_edition_mismatch_rejected():
    with pytest.raises(ValueError):
        CommunityAdapter(FakeClient(), target("enterprise", 9))
    with pytest.raises(ValueError):
        EnterpriseAdapter(FakeClient(), target())
    with pytest.raises(ValueError):
        OnlineAdapter(FakeClient(), target())


def test_project_scope_enforced():
    with pytest.raises(ValueError):
        CommunityAdapter(FakeClient(FakeTask(project_id=99)), target())


def test_organization_scope():
    with pytest.raises(ValueError):
        EnterpriseAdapter(FakeClient(FakeTask(organization=None)), target("enterprise", 9))
    with pytest.raises(ValueError):
        EnterpriseAdapter(FakeClient(FakeTask(organization=8)), target("enterprise", 9))
    with pytest.raises(ValueError):
        OnlineAdapter(FakeClient(FakeTask(organization=8)), target("online", 9))
    with pytest.raises(ValueError, match="organization_id explicitly"):
        OnlineAdapter(FakeClient(FakeTask(organization=9)), target("online"))


def test_online_organization_scope_is_supported_when_explicit():
    a = OnlineAdapter(FakeClient(FakeTask(organization=9)), target("online", 9))
    assert a.target.organization_id == 9


def test_capability_parity_and_edition_extras():
    c = adapter_for(FakeClient(), target()).preflight()
    o = adapter_for(FakeClient(), target("online")).preflight()
    e = adapter_for(FakeClient(FakeTask(organization=9)), target("enterprise", 9)).preflight()
    assert (c.organizations, c.sso) == (False, False)
    assert (o.organizations, o.quality_control, o.cloud_storage) == (True, False, False)
    assert (e.organizations, e.sso, e.quality_control) == (True, True, True)
    with pytest.raises(CapabilityUnavailable):
        adapter_for(FakeClient(), target()).require("organizations")


def test_read_and_write_roundtrip():
    task = FakeTask()
    a = ConditionalFakeAdapter(task, target())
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
    a = ConditionalFakeAdapter(FakeTask(), target())
    with pytest.raises(ValueError):
        a.write_shapes([{"label_id": 99, "type": "rectangle", "points": [1, 1, 5, 5], "frame": 0}])


def test_cloud_connection_requires_a_token_before_importing_sdk():
    with pytest.raises(ValueError, match="Personal Access Token"):
        connect_cvat_client(target("online"), "   ")


def test_cloud_connection_uses_configured_host_and_pat(monkeypatch):
    import sys
    from types import ModuleType

    calls = []
    fake = ModuleType("cvat_sdk")
    fake.make_client = lambda host, **kwargs: calls.append((host, kwargs)) or object()
    monkeypatch.setitem(sys.modules, "cvat_sdk", fake)

    client = connect_cvat_client(target("online"), "test-pat")
    assert client is not None
    assert calls == [("https://app.cvat.ai", {"access_token": "test-pat"})]


def test_real_adapter_never_advertises_or_executes_unguarded_writes():
    a = adapter_for(FakeClient(), target())
    assert not a.preflight().writable
    with pytest.raises(CapabilityUnavailable):
        a.write_shapes([])
    with pytest.raises(CapabilityUnavailable):
        a.delete_shapes([1])
    with pytest.raises(CapabilityUnavailable):
        a.write_shapes_if_revision([], "unqualified")
