"""Fixture-only writeback qualification; no live CVAT capability is implied."""
import sqlite3
import pytest

from sentinel.bridge.adapters import adapter_for
from sentinel.core.confirmation import Principal, ReviewError
from sentinel.core.ledger import Ledger
from sentinel.core.schemas import CvatTarget
from sentinel.core.writeback import MutationService
from sentinel.tests.fakes import ConditionalFakeAdapter, FakeClient, FakeTask

TARGET = CvatTarget(edition="community", server_url="http://127.0.0.1:8080", project_id=2, task_id=3)
ACTOR = Principal("operator-1", "device-1")


@pytest.fixture()
def env(tmp_path):
    task = FakeTask()
    adapter = ConditionalFakeAdapter(task, TARGET)
    ledger = Ledger(tmp_path / "l.db")
    yield adapter, ledger, MutationService(adapter, ledger, "s1", principal=ACTOR), task
    ledger.close()


def item(oid="o1", frame=0, label=1, box=(1, 1, 5, 5)):
    return {"object_id": oid, "frame_idx": frame, "label_id": label, "bbox_xyxy": list(box)}


def confirm(svc, review):
    svc.confirm_verbal(review.review_id, review.confirmation_digest, "confirm " + review.challenge)
    svc.confirm_screen(review.review_id, review.confirmation_digest)
    return review


def approve(svc, ledger, items=None):
    items = items or [item()]
    for i in items:
        ledger.stage(svc.session_id, i)
    return confirm(svc, svc.prepare_create(items))


def undo_review(svc, ids=None):
    return confirm(svc, svc.prepare_undo(ids or ["o1"]))


def test_commit_requires_approval(env):
    _, _, svc, task = env
    assert not svc.commit("nonexistent").reconciled and task.shapes == []
    with pytest.raises(ReviewError, match="legacy"):
        svc.approve("o1", "rev-1")


def test_default_real_adapter_proposal_only(env):
    _, ledger, _, task = env
    adapter = adapter_for(FakeClient(task), TARGET)
    svc = MutationService(adapter, ledger, "s1", principal=ACTOR)
    ledger.stage("s1", item())
    with pytest.raises(ReviewError, match="proposal-only"):
        svc.prepare_create([item()])
    assert not svc.commit("nonexistent").reconciled
    assert task.shapes == []


def test_no_auth_no_review(env):
    adapter, ledger, _, task = env
    svc = MutationService(adapter, ledger, "s1")
    ledger.stage("s1", item())
    with pytest.raises(ReviewError, match="authenticated"):
        svc.prepare_create([item()])
    assert not svc.commit("nonexistent").reconciled and not task.shapes


def test_commit_writes_readback_and_reconciles(env):
    _, ledger, svc, task = env
    review = approve(svc, ledger)
    result = svc.commit(review.review_id)
    assert result.reconciled and result.written == 1
    assert len(task.shapes) == 1
    kinds = [e["kind"] for e in ledger.events("s1")]
    assert kinds == ["review.created", "review.verbal", "review.screen", "mutation.intent", "mutation.readback"]


def test_click_only_voice_only_wrong_challenge_rejected(env):
    _, ledger, svc, task = env
    ledger.stage("s1", item())
    review = svc.prepare_create([item()])
    assert not svc.commit(review.review_id).reconciled
    with pytest.raises(ReviewError):
        svc.confirm_screen(review.review_id, review.confirmation_digest)
    with pytest.raises(ReviewError, match="challenge mismatch"):
        svc.confirm_verbal(review.review_id, review.confirmation_digest, "yes")
    svc.confirm_verbal(review.review_id, review.confirmation_digest, "confirm " + review.challenge)
    assert not svc.commit(review.review_id).reconciled and not task.shapes
    svc.confirm_screen(review.review_id, review.confirmation_digest)
    assert svc.commit(review.review_id).reconciled


@pytest.mark.parametrize("other", [Principal("operator-2", "device-1"), Principal("operator-1", "device-2")])
def test_wrong_principal_rejected(env, other):
    adapter, ledger, svc, task = env
    review = approve(svc, ledger)
    stranger = MutationService(adapter, ledger, "s1", principal=other)
    assert not stranger.commit(review.review_id).reconciled
    with pytest.raises(ReviewError):
        stranger.confirm_screen(review.review_id, review.confirmation_digest)
    assert not task.shapes


def test_changed_binding_rejected(env):
    _, ledger, svc, _ = env
    ledger.stage("s1", item())
    review = svc.prepare_create([item()])
    with pytest.raises(ReviewError, match="changed review"):
        svc.confirm_verbal(review.review_id, "bad-digest", "confirm " + review.challenge)


def test_expired_review_rejected(env):
    _, ledger, svc, task = env
    review = approve(svc, ledger)
    ledger.db.execute("UPDATE mutation_reviews SET expires_at=0")
    assert not svc.commit(review.review_id).reconciled and not task.shapes


@pytest.mark.parametrize("change", [{"bbox_xyxy": [2, 2, 6, 6]}, {"label_id": 2}, {"frame_idx": 1},
                                   {"attributes": [{"name": "occluded", "value": "true"}]}])
def test_content_change_after_approval_invalidates_it(env, change):
    _, ledger, svc, task = env
    review = approve(svc, ledger)
    r = svc.commit(review.review_id, [{**item(), **change}])
    assert not r.reconciled and "changed after approval" in r.reason and not task.shapes


def test_stale_revision_is_a_preflight_conflict(env):
    _, ledger, svc, task = env
    review = approve(svc, ledger)
    task.shapes.append({"id": 1, "label_id": 1, "points": [0, 0, 1, 1]})
    r = svc.commit(review.review_id)
    assert not r.reconciled and "stale revision" in r.reason
    assert len(task.shapes) == 1
    assert ledger.rows("s1")[0]["state"] == "staged"


def test_approval_nonce_single_use(env):
    _, ledger, svc, task = env
    review = approve(svc, ledger)
    assert svc.commit(review.review_id).reconciled
    assert not svc.commit(review.review_id).reconciled and len(task.shapes) == 1


def test_stage_changed_after_approval(env):
    _, ledger, svc, task = env
    review = approve(svc, ledger)
    ledger.db.execute("UPDATE proposals SET payload='{}' WHERE object_id='o1'")
    assert not svc.commit(review.review_id).reconciled and not task.shapes


def test_partial_batch_rejected_before_dispatch(env):
    _, ledger, svc, task = env
    review = approve(svc, ledger, [item(), item("o2", box=(2,2,6,6))])
    assert not svc.commit(review.review_id, [item()]).reconciled and not task.shapes
    assert all(r["state"] == "staged" for r in ledger.rows("s1"))


@pytest.mark.parametrize("key,value", [("points", [0,0,1,1]), ("label_id", 2), ("frame", 2),
                                       ("occluded", True), ("outside", True), ("rotation", 15)])
def test_wrong_readback_cannot_verify(env, key, value):
    adapter, ledger, svc, task = env
    review = approve(svc, ledger)
    original = adapter.write_shapes
    def altered(shapes):
        ids = original(shapes)
        task.shapes[-1][key] = value
        return ids
    adapter.write_shapes = altered
    r = svc.commit(review.review_id)
    assert not r.reconciled and "mismatch" in r.reason
    assert ledger.rows("s1", "unreconciled")


def test_write_failure_blocks_scope_across_sessions(env):
    adapter, ledger, svc, task = env
    review = approve(svc, ledger)
    other = MutationService(adapter, ledger, "s2", principal=ACTOR)
    second = approve(other, ledger, [item("o2")])
    adapter.write_shapes = lambda shapes: (_ for _ in ()).throw(TimeoutError("lost"))
    r = svc.commit(review.review_id)
    assert not r.reconciled and "unknown" in r.reason
    assert not svc.commit(review.review_id).reconciled
    assert "reconcile first" in other.commit(second.review_id).reason and not task.shapes


@pytest.mark.parametrize("ids", [[], [777], [777, 777], ["777", 778]])
def test_invalid_id_counts_are_unreconciled(env, ids):
    adapter, ledger, svc, _ = env
    review = approve(svc, ledger, [item(), item("o2", box=(2,2,6,6))])
    adapter.write_shapes = lambda shapes: ids
    assert not svc.commit(review.review_id).reconciled
    assert len(ledger.rows("s1", "unreconciled")) == 2


def test_readback_failure_after_dispatch(env):
    adapter, ledger, svc, _ = env
    review = approve(svc, ledger)
    original = adapter.write_shapes
    def write_then_disconnect(shapes):
        ids = original(shapes)
        adapter.read_annotations = lambda: (_ for _ in ()).throw(ConnectionError("dropped"))
        return ids
    adapter.write_shapes = write_then_disconnect
    r = svc.commit(review.review_id)
    assert not r.reconciled and "unknown" in r.reason
    assert ledger.rows("s1", "unreconciled")[0]["server_shape_ids"]


def test_crash_after_claim_is_durable_and_scope_fenced(env):
    adapter, ledger, svc, _ = env
    review = approve(svc, ledger)
    svc.journal.claim(svc.scope, svc.session_id, ACTOR, review.review_id, "create", [item()], review.revision)
    ledger.close()
    reopened = Ledger(ledger.path)
    other = MutationService(adapter, reopened, "s2", principal=ACTOR)
    assert other.journal.blocked(other.scope, "s2")
    assert reopened.rows("s1", "unreconciled") and not svc.commit(review.review_id).reconciled
    reopened.close()


def test_claim_atomic_rollback_if_second_item_missing(env):
    _, ledger, svc, _ = env
    review = approve(svc, ledger, [item(), item("o2")])
    ledger.db.execute("DELETE FROM proposals WHERE object_id='o2'")
    with pytest.raises(ReviewError):
        svc.journal.claim(svc.scope, "s1", ACTOR, review.review_id, "create", [item(), item("o2")], review.revision)
    assert ledger.rows("s1")[0]["state"] == "staged"
    assert svc.journal.inspect(svc.scope, "s1", ACTOR, review.review_id)["state"] == "ready"


def test_intent_record_transaction_rollback(env, monkeypatch):
    _, ledger, svc, _ = env
    review = approve(svc, ledger)
    def fail_record(*args):
        raise sqlite3.OperationalError("disk error")
    monkeypatch.setattr(ledger, "record", fail_record)
    with pytest.raises(sqlite3.OperationalError):
        svc.journal.claim(svc.scope, "s1", ACTOR, review.review_id, "create", [item()], review.revision)
    assert ledger.rows("s1")[0]["state"] == "staged"


def test_race_at_conditional_dispatch(env):
    adapter, ledger, svc, task = env
    review = approve(svc, ledger)
    original = adapter.write_shapes_if_revision
    def human_first(shapes, revision):
        task.shapes.append({"id": 1, "label_id": 1, "points": [0,0,1,1]})
        return original(shapes, revision)
    adapter.write_shapes_if_revision = human_first
    assert not svc.commit(review.review_id).reconciled
    assert len(task.shapes) == 1 and task.shapes[0]["id"] == 1
    assert ledger.rows("s1", "unreconciled")


def test_undo_deletes_only_written_shapes(env):
    _, ledger, svc, task = env
    review = approve(svc, ledger)
    assert svc.commit(review.review_id).reconciled
    task.shapes.append({"id": 1, "label_id": 1, "points": [0,0,1,1]})
    undo = undo_review(svc)
    result = svc.undo(undo.review_id)
    assert result.deleted and not result.unresolved
    assert [s["id"] for s in task.shapes] == [1]
    assert not svc.undo(undo.review_id).deleted


def test_undo_requires_fresh_dual_confirmation(env):
    _, ledger, svc, task = env
    review = approve(svc, ledger)
    assert svc.commit(review.review_id).reconciled
    assert svc.undo(review.review_id).unresolved
    undo = svc.prepare_undo(["o1"])
    assert svc.undo(undo.review_id).unresolved
    svc.confirm_verbal(undo.review_id, undo.confirmation_digest, "confirm " + undo.challenge)
    assert svc.undo(undo.review_id).unresolved and task.shapes
    svc.confirm_screen(undo.review_id, undo.confirmation_digest)
    assert not svc.undo(undo.review_id).unresolved


@pytest.mark.parametrize("key,value", [("points", [0,0,7,7]), ("occluded", True), ("outside", True),
                                       ("source", "manual"), ("z_order", 2), ("rotation", 8), ("group", 4)])
def test_undo_preserves_human_edits(env, key, value):
    _, ledger, svc, task = env
    assert svc.commit(approve(svc, ledger).review_id).reconciled
    task.shapes[0][key] = value
    with pytest.raises(ReviewError, match="preserved"):
        svc.prepare_undo(["o1"])
    assert task.shapes[0][key] == value


def test_human_edit_between_undo_review_and_execution(env):
    _, ledger, svc, task = env
    assert svc.commit(approve(svc, ledger).review_id).reconciled
    undo = undo_review(svc)
    task.shapes[0]["occluded"] = True
    r = svc.undo(undo.review_id)
    assert r.preserved and r.unresolved and task.shapes[0]["occluded"] is True


def test_undo_reports_unverified_deletion_as_conflict(env):
    adapter, ledger, svc, task = env
    assert svc.commit(approve(svc, ledger).review_id).reconciled
    undo = undo_review(svc)
    adapter.delete_shapes = lambda ids: None
    result = svc.undo(undo.review_id)
    assert result.unresolved and not result.deleted and task.shapes
    assert ledger.rows("s1", "conflict") and not ledger.can_write("s1")
    with pytest.raises(ReviewError):
        svc.resolve_conflict("o1", "reconciled")


def test_undo_race_at_conditional_dispatch(env):
    adapter, ledger, svc, task = env
    assert svc.commit(approve(svc, ledger).review_id).reconciled
    undo = undo_review(svc)
    original = adapter.delete_shapes_if_revision
    def edit_first(ids, revision):
        task.shapes[0]["occluded"] = True
        return original(ids, revision)
    adapter.delete_shapes_if_revision = edit_first
    assert svc.undo(undo.review_id).unresolved
    assert task.shapes[0]["occluded"]


@pytest.mark.parametrize("change", [{"bbox_xyxy": [1,1,99,99]}, {"bbox_xyxy": [1,1,1,5]},
                                   {"bbox_xyxy": [1,1,2.5,5]}, {"polygon": []},
                                   {"polygon": [[1, 1], [2, 2], [3, 3]]},
                                   {"mask_rle": [1, 2]}, {"attributes": "bad"}])
def test_invalid_geometry_or_unsupported_type_cannot_approve(env, change):
    _, ledger, svc, task = env
    bad = {**item(), **change}
    ledger.stage("s1", bad)
    with pytest.raises((ValueError, TypeError)):
        svc.prepare_create([bad])
    assert not task.shapes


def test_receipt_persistence_failure_remains_unresolved(env, monkeypatch):
    _, ledger, svc, task = env
    review = approve(svc, ledger)
    monkeypatch.setattr(svc.journal, "finish", lambda *a, **k: (_ for _ in ()).throw(sqlite3.OperationalError("disk")))
    r = svc.commit(review.review_id)
    assert not r.reconciled and "unknown" in r.reason
    assert len(task.shapes) == 1
    assert svc.journal.blocked(svc.scope, "s1")
    report = svc.reconciliation_report(review.review_id)
    assert report["requires_independent_reconciliation"] and report["observed_annotations"]["shapes"]


def test_readback_preserves_unrelated_annotations(env):
    adapter, ledger, svc, task = env
    task.shapes.append({"id": 8, "label_id": 1, "points": [0,0,1,1]})
    review = approve(svc, ledger)
    original = adapter.write_shapes
    def bad(shapes):
        ids = original(shapes)
        task.shapes[0]["label_id"] = 2
        return ids
    adapter.write_shapes = bad
    result = svc.commit(review.review_id)
    assert not result.reconciled and "unrelated annotations changed" in result.reason


def test_cancel_review_prevents_replay(env):
    _, ledger, svc, task = env
    review = approve(svc, ledger)
    svc.cancel_review(review.review_id)
    assert not svc.commit(review.review_id).reconciled and not task.shapes


def test_concurrent_sessions_same_revision_at_most_one_mutation(env):
    from concurrent.futures import ThreadPoolExecutor
    adapter, ledger, svc, task = env
    a = approve(svc, ledger)
    second_ledger = Ledger(ledger.path)
    other = MutationService(adapter, second_ledger, "s2", principal=ACTOR)
    b = approve(other, second_ledger, [item("o2")])
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(svc.commit, a.review_id)
        second = pool.submit(other.commit, b.review_id)
        results = [first.result(), second.result()]
    assert sum(r.reconciled for r in results) == 1
    assert len(task.shapes) == 1
    second_ledger.close()
