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
    bound = ledger.approve("o1", "s1", base_revision="rev-1")
    live = ledger.approval("o1", "s1")
    assert live["payload_digest"] == bound["payload_digest"]
    assert (live["base_revision"], live["nonce"]) == ("rev-1", bound["nonce"])
    with pytest.raises(ValueError):  # cannot approve twice
        ledger.approve("o1", "s1", base_revision="rev-1")
    ledger.stage("s1", {**item, "object_id": "o2"})
    with pytest.raises(ValueError):  # only staged proposals can be approved
        ledger.set_state("o2", "s1", "rejected")
        ledger.approve("o2", "s1", base_revision="rev-1")
    ledger.close()


def test_bad_state_rejected(ledger):
    ledger.stage("s1", prop())
    with pytest.raises(ValueError):
        ledger.set_state("o1", "s1", "deleted")
    with pytest.raises(KeyError):
        ledger.set_state("missing", "s1", "approved")


def test_single_writer_lease(ledger):
    assert ledger.acquire_lease(3, "s1", "worker-a")
    assert not ledger.acquire_lease(3, "s2", "worker-b")  # live lease held elsewhere
    assert ledger.release_lease(3, "s1")
    assert ledger.acquire_lease(3, "s2", "worker-b")


# Durable unattended execution: leases expire and are fenced ----------------
T0 = "2026-12-17T10:00:00+00:00"
T1 = "2026-12-17T10:06:00+00:00"  # past a 300 s TTL


def test_expired_lease_is_resumed_by_another_worker(ledger):
    old = ledger.acquire_lease(3, "s1", "worker-a", ttl_seconds=300, now=T0)
    assert old and ledger.lease_valid(3, "s1", old, now=T0)
    assert ledger.acquire_lease(3, "s1", "worker-b", ttl_seconds=300, now=T0) is None
    new = ledger.acquire_lease(3, "s1", "worker-b", ttl_seconds=300, now=T1)
    assert new and new != old
    # the stalled worker can no longer publish: its token is fenced out
    assert not ledger.lease_valid(3, "s1", old, now=T1)
    assert ledger.lease_valid(3, "s1", new, now=T1)
    # and it cannot release the new holder's lease
    assert not ledger.release_lease(3, "s1", old)
    assert ledger.release_lease(3, "s1", new)


def test_lease_expires_even_if_nobody_resumes(ledger):
    token = ledger.acquire_lease(3, "s1", "worker-a", ttl_seconds=60, now=T0)
    assert not ledger.lease_valid(3, "s1", token, now=T1)


# Durable jobs: every user-visible status has a stored record ----------------
def test_job_lifecycle_is_durable(ledger):
    ledger.start_job("j1", "s1", 3, "refine_selection")
    assert ledger.job("j1")["status"] == "running"
    ledger.update_job("j1", step="segment", checkpoint={"frames_done": 1})
    ledger.update_job("j1", status="prepared")
    ledger.update_job("j1", status="verified", receipt={"readback_digest": "a" * 64})
    job = ledger.job("j1")
    assert (job["status"], job["checkpoint"], job["receipt"]) == (
        "verified", {"frames_done": 1}, {"readback_digest": "a" * 64})


def test_job_survives_reopen(tmp_path):
    path = tmp_path / "l.db"
    first = Ledger(path)
    first.start_job("j1", "s1", 3, "refine_selection")
    first.update_job("j1", step="awaiting approval")
    first.close()
    second = Ledger(path)  # a restarted server sees the same job
    assert second.job("j1")["step"] == "awaiting approval"
    second.close()


def test_illegal_job_transitions_are_rejected(ledger):
    ledger.start_job("j1", "s1", 3, "refine_selection")
    with pytest.raises(ValueError):  # cannot skip preparation and readback
        ledger.update_job("j1", status="verified")
    with pytest.raises(ValueError):
        ledger.update_job("j1", status="bogus")
    ledger.update_job("j1", status="cancelled")
    ledger.start_job("j2", "s1", 3, "refine_selection")
    ledger.update_job("j2", status="prepared")
    ledger.update_job("j2", status="failed", error="worker crashed")
    with pytest.raises(ValueError):
        ledger.update_job("j2", status="running")  # terminal states stay terminal
    assert ledger.job("j2")["error"] == "worker crashed"


# P4: idempotent submission ------------------------------------------------
def test_submission_is_idempotent(ledger):
    first, created = ledger.submit_job("j1", "s1", 3, "refine", "key-1", "hash-a")
    assert created and first["job_id"] == "j1"
    again, created = ledger.submit_job("j2", "s1", 3, "refine", "key-1", "hash-a")
    assert not created and again["job_id"] == "j1"  # same job, no duplicate
    with pytest.raises(ValueError, match="different inputs"):
        ledger.submit_job("j3", "s1", 3, "refine", "key-1", "hash-b")
    assert ledger.job("j2") is None and ledger.job("j3") is None


# P4: cancellation is requested, then acknowledged separately --------------
def test_cancellation_requires_acknowledgement(ledger):
    ledger.start_job("j1", "s1", 3, "refine")
    ledger.request_cancel("j1", "annotator pressed stop")
    assert ledger.job("j1")["status"] == "cancel_requested"  # not yet cancelled
    with pytest.raises(ValueError):
        ledger.update_job("j1", status="verified")  # cannot skip to verified while cancelling
    ledger.acknowledge_cancel("j1", "cancelled")
    assert ledger.job("j1")["status"] == "cancelled"
    with pytest.raises(ValueError):  # terminal: cannot be cancelled twice
        ledger.request_cancel("j1")


# P5: approval expires and is single-use ------------------------------------
def test_approval_expires(ledger):
    ledger.stage("s1", prop())
    ledger.approve("o1", "s1", base_revision="rev-1", ttl_seconds=1)
    row = ledger.db.execute("SELECT expires_at FROM proposals WHERE object_id='o1'").fetchone()
    ledger.db.execute("UPDATE proposals SET expires_at = '2000-01-01T00:00:00+00:00' WHERE object_id='o1'")
    assert ledger.approval("o1", "s1") is None  # expired: not live
    assert row[0]


def test_approval_is_consumed_once(ledger):
    ledger.stage("s1", prop())
    ledger.approve("o1", "s1", base_revision="rev-1")
    ledger.consume_approval("o1", "s1")
    assert ledger.approval("o1", "s1") is None
    with pytest.raises(KeyError):  # a replayed commit cannot reuse it
        ledger.consume_approval("o1", "s1")


def test_existing_database_is_migrated(tmp_path):
    import sqlite3

    path = tmp_path / "old.db"
    old = sqlite3.connect(path)
    old.executescript(
        "CREATE TABLE proposals (object_id TEXT, session_id TEXT, frame_idx INTEGER, payload TEXT,"
        " state TEXT, server_shape_ids TEXT DEFAULT '[]', payload_digest TEXT,"
        " PRIMARY KEY (object_id, session_id));"
        "CREATE TABLE jobs (job_id TEXT PRIMARY KEY, session_id TEXT, task_id INTEGER, action TEXT,"
        " status TEXT, step TEXT DEFAULT '', checkpoint TEXT, error TEXT, receipt TEXT);"
    )
    old.close()
    ledger = Ledger(path)  # must add the new columns, not lose the old data
    props = {row[1] for row in ledger.db.execute("PRAGMA table_info(proposals)")}
    jobs = {row[1] for row in ledger.db.execute("PRAGMA table_info(jobs)")}
    assert {"approval_nonce", "expires_at", "base_revision"} <= props
    assert {"request_key", "request_hash"} <= jobs
    ledger.close()