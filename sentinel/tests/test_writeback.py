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


def item(oid="o1", frame=0, label=1, box=(1, 1, 5, 5)):
    return {"object_id": oid, "frame_idx": frame, "label_id": label, "bbox_xyxy": list(box)}


def approve(svc, ledger, oid="o1", staged=None):
    ledger.stage("s1", staged or {"object_id": oid, "frame_idx": 0, "label_id": 1, "bbox_xyxy": [1, 1, 5, 5]})
    return svc.approve(oid, base_revision="rev-1")


def test_commit_requires_approval(env):
    _, _, svc, task = env
    r = svc.commit([item()], {})
    assert not r.reconciled and task.shapes == []


def test_commit_writes_readback_and_reconciles(env):
    _, ledger, svc, task = env
    approve(svc, ledger)
    r = svc.commit([item()], {})
    assert r.reconciled and r.written == 1
    assert len(task.shapes) == 1
    kinds = [e["kind"] for e in ledger.events("s1")]
    assert kinds == ["mutation.intent", "mutation.readback"]  # intent journaled first


# Priority 1: approval bound to exact content -------------------------------
@pytest.mark.parametrize(
    "change",
    [{"bbox_xyxy": [2, 2, 6, 6]}, {"label_id": 2}, {"frame_idx": 1}, {"attributes": [{"name": "occluded", "value": "true"}]}],
)
def test_content_change_after_approval_invalidates_it(env, change):
    _, ledger, svc, task = env
    approve(svc, ledger)
    r = svc.commit([{**item(), **change}], {})
    assert not r.reconciled and "changed after approval" in r.reason
    assert task.shapes == []


# P5: approval is bound to the base CVAT revision ---------------------------
def test_stale_revision_is_a_preflight_conflict(env):
    _, ledger, svc, task = env
    approve(svc, ledger)
    r = svc.commit([item()], {}, current_revision="rev-2")  # approved against rev-1
    assert not r.reconciled and "stale revision" in r.reason
    assert task.shapes == []  # nothing written, nonce not consumed
    assert ledger.approval("o1", "s1") is not None


def test_approval_nonce_is_single_use(env):
    _, ledger, svc, task = env
    approve(svc, ledger)
    assert svc.commit([item()], {}, current_revision="rev-1").reconciled
    r = svc.commit([item()], {}, current_revision="rev-1")  # replay must fail
    assert not r.reconciled and "no live approval" in r.reason
    assert len(task.shapes) == 1  # no duplicate write


def test_matching_revision_commits(env):
    _, ledger, svc, task = env
    approve(svc, ledger)
    r = svc.commit([item()], {}, current_revision="rev-1")
    assert r.reconciled and task.shapes


# Priority 2: readback compares content, not just ids -----------------------
def test_wrong_geometry_cannot_be_verified(env):
    _, ledger, svc, task = env
    approve(svc, ledger)

    def shifted(shapes):
        task.update_annotations({"shapes": [{**s, "points": [p + 3 for p in s["points"]]} for s in shapes]})
        return [s["id"] for s in task.shapes]

    svc.adapter.write_shapes = shifted
    r = svc.commit([item()], {})
    assert not r.reconciled and "mismatch" in r.reason
    assert ledger.rows("s1", "unreconciled")


def test_wrong_label_or_frame_cannot_be_verified(env):
    _, ledger, svc, task = env
    approve(svc, ledger)

    def relabel(shapes):
        task.update_annotations({"shapes": [{**s, "label_id": 2, "frame": 3} for s in shapes]})
        return [s["id"] for s in task.shapes]

    svc.adapter.write_shapes = relabel
    assert not svc.commit([item()], {}).reconciled


# Priority 3: uncertain outcomes are persisted and block retries -----------
def test_write_failure_blocks_further_writes(env):
    adapter, ledger, svc, task = env
    approve(svc, ledger)

    def boom(shapes):
        raise TimeoutError("connection reset after send")

    adapter.write_shapes = boom
    r = svc.commit([item()], {})
    assert not r.reconciled and "unknown" in r.reason
    assert ledger.rows("s1", "unreconciled")
    r2 = svc.commit([item()], {})
    assert not r2.reconciled and "reconcile first" in r2.reason


def test_no_ids_is_unreconciled_not_success(env):
    _, ledger, svc, _ = env
    approve(svc, ledger)
    svc.adapter.write_shapes = lambda shapes: []
    r = svc.commit([item()], {})
    assert not r.reconciled and "no ids" in r.reason
    assert ledger.rows("s1", "unreconciled") and not ledger.can_write("s1")


def test_partial_ids_are_unreconciled(env):
    _, ledger, svc, _ = env
    approve(svc, ledger, "o1")
    ledger.stage("s1", {"object_id": "o2", "frame_idx": 0, "label_id": 1, "bbox_xyxy": [6, 6, 9, 9]})
    svc.approve("o2", base_revision="rev-1")
    svc.adapter.write_shapes = lambda shapes: [777]
    r = svc.commit([item(), item("o2", box=(6, 6, 9, 9))], {})
    assert not r.reconciled and "1 ids for 2 shapes" in r.reason
    assert len(ledger.rows("s1", "unreconciled")) == 2


def test_readback_failure_after_write_is_unreconciled(env):
    _, ledger, svc, _ = env
    approve(svc, ledger)
    real = svc.adapter.read_annotations
    svc.adapter.read_annotations = lambda: (_ for _ in ()).throw(ConnectionError("dropped"))
    r = svc.commit([item()], {})
    assert not r.reconciled and "readback unavailable" in r.reason
    row = ledger.rows("s1", "unreconciled")[0]
    assert row["server_shape_ids"]  # ids kept so a human can reconcile, never re-write
    svc.adapter.read_annotations = real


# Priority 4: conflict-aware undo ------------------------------------------
def test_undo_deletes_only_written_shapes(env):
    _, ledger, svc, task = env
    approve(svc, ledger)
    svc.commit([item()], {})
    result = svc.undo()
    assert result.deleted and not result.unresolved
    assert task.shapes == []
    assert svc.undo().deleted == []  # idempotent


def test_undo_preserves_human_edits(env):
    _, ledger, svc, task = env
    approve(svc, ledger)
    svc.commit([item()], {})
    task.shapes[0]["points"] = [0, 0, 9, 9, 9, 0]  # a human edited it afterwards
    result = svc.undo()
    assert result.preserved == [task.shapes[0]["id"]] and result.unresolved
    assert len(task.shapes) == 1  # human work survives
    assert ledger.rows("s1", "conflict") and not ledger.can_write("s1")


def test_undo_reports_unverified_deletion_as_conflict(env):
    _, ledger, svc, task = env
    approve(svc, ledger)
    svc.commit([item()], {})
    svc.adapter.delete_shapes = lambda ids: None  # server silently ignores it
    result = svc.undo()
    assert result.unresolved and not result.deleted
    assert ledger.rows("s1", "conflict")


def test_human_can_resolve_a_conflict(env):
    _, ledger, svc, task = env
    approve(svc, ledger)
    svc.commit([item()], {})
    task.shapes[0]["points"] = [0, 0, 9, 9, 9, 0]
    svc.undo()
    svc.resolve_conflict("o1", "reconciled")
    assert ledger.can_write("s1")