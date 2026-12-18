import pytest

from sentinel.core.ledger import Ledger


@pytest.fixture()
def ledger(tmp_path):
    db = Ledger(tmp_path / "ledger.db")
    yield db
    db.close()


def prop(oid="o1", frame=0):
    return {"object_id": oid, "frame_idx": frame, "label": "person", "bbox_xyxy": [1, 1, 5, 5]}


def test_stage_and_events(ledger):
    ledger.stage("s1", prop())
    ledger.record("s1", "batch.start", {"frames": 10})
    rows = ledger.rows("s1")
    assert rows[0]["state"] == "staged"
    assert ledger.events("s1") == [{"kind": "batch.start", "payload": {"frames": 10}}]


def test_duplicate_stage_rejected(ledger):
    ledger.stage("s1", prop())
    with pytest.raises(Exception):
        ledger.stage("s1", prop())


def test_unreconciled_blocks_writes(ledger):
    ledger.stage("s1", prop())
    assert ledger.can_write("s1")
    ledger.set_state("o1", "s1", "unreconciled")
    assert not ledger.can_write("s1")
    ledger.set_state("o1", "s1", "reconciled")
    assert ledger.can_write("s1")


def test_rollback_returns_server_ids(ledger):
    ledger.stage("s1", prop("o1"))
    ledger.stage("s1", prop("o2", frame=1))
    ledger.set_state("o1", "s1", "written", [501])
    ledger.set_state("o2", "s1", "written", [502])
    rows = ledger.undo_eligible("s1")
    assert [r["server_shape_ids"] for r in rows] == [[501], [502]]
    for row in rows:
        ledger.set_state(row["object_id"], "s1", "rolled_back")
    assert ledger.undo_eligible("s1") == []
    assert all(r["state"] == "rolled_back" for r in ledger.rows("s1"))


def test_approval_is_bound_to_content(tmp_path):
    ledger = Ledger(tmp_path / "l.db")
    item = {"object_id": "o1", "frame_idx": 0, "label_id": 1, "bbox_xyxy": [1, 1, 5, 5]}
    ledger.stage("s1", item)
    bound = ledger.approve("o1", "s1")
    assert ledger.approval("o1", "s1") == {"payload_digest": bound}
    with pytest.raises(ValueError):  # cannot approve twice
        ledger.approve("o1", "s1")
    ledger.stage("s1", {**item, "object_id": "o2"})
    with pytest.raises(ValueError):  # only staged proposals can be approved
        ledger.set_state("o2", "s1", "rejected")
        ledger.approve("o2", "s1")
    ledger.close()


def test_bad_state_rejected(ledger):
    ledger.stage("s1", prop())
    with pytest.raises(ValueError):
        ledger.set_state("o1", "s1", "deleted")
    with pytest.raises(KeyError):
        ledger.set_state("missing", "s1", "approved")


def test_single_writer_lease(ledger):
    assert ledger.acquire_lease(3, "s1")
    assert not ledger.acquire_lease(3, "s2")
    ledger.release_lease(3, "s1")
    assert ledger.acquire_lease(3, "s2")