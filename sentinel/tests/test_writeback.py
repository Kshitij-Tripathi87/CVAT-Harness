import pytest

from sentinel.bridge.adapters import adapter_for
from sentinel.core.ledger import Ledger
from sentinel.core.schemas import CvatTarget
from sentinel.core.writeback import MutationService
from sentinel.tests.fakes import FakeClient, FakeTask


@pytest.fixture()
def env(tmp_path):
    task = FakeTask()
    client = FakeClient(task)
    target = CvatTarget(edition="community", server_url="http://127.0.0.1:8080", project_id=2, task_id=3)
    adapter = adapter_for(client, target)
    ledger = Ledger(tmp_path / "l.db")
    yield adapter, ledger, MutationService(adapter, ledger, "s1"), task
    ledger.close()


def item(oid="o1", frame=0):
    return {"object_id": oid, "frame_idx": frame, "label_id": 1, "bbox_xyxy": [1, 1, 5, 5]}


def approve(ledger, oid="o1"):
    ledger.stage("s1", {"object_id": oid, "frame_idx": 0})
    ledger.set_state(oid, "s1", "approved")


def test_commit_requires_approval(env):
    _, _, svc, task = env
    r = svc.commit([item()], {})
    assert not r.reconciled and task.shapes == []


def test_commit_writes_readback_and_reconciles(env):
    _, ledger, svc, task = env
    approve(ledger)
    r = svc.commit([item()], {})
    assert r.reconciled and r.written == 1
    assert len(task.shapes) == 1
    kinds = [e["kind"] for e in ledger.events("s1")]
    assert kinds == ["mutation.intent", "mutation.readback"]  # intent journaled first


def test_write_failure_blocks_further_writes(env):
    adapter, ledger, svc, task = env
    approve(ledger)

    def boom(shapes):
        raise TimeoutError("connection reset after send")

    adapter.write_shapes = boom
    r = svc.commit([item()], {})
    assert not r.reconciled and "unknown" in r.reason
    assert ledger.rows("s1", "unreconciled")
    r2 = svc.commit([item()], {})
    assert not r2.reconciled and "reconcile first" in r2.reason


def test_undo_deletes_only_written_shapes(env):
    _, ledger, svc, task = env
    approve(ledger)
    svc.commit([item()], {})
    assert svc.undo() == 1
    assert task.shapes == []
    assert svc.undo() == 0  # idempotent