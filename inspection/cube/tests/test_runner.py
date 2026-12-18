from pathlib import Path

import pytest

from inspection.cube.runner import InspectionRunner, submission_key
from sentinel.core.ledger import Ledger


@pytest.fixture()
def ledger(tmp_path):
    db = Ledger(tmp_path / "journal.db")
    yield db
    db.close()


def make(ledger, step=lambda i: {"box": [i, i, i + 5, i + 5], "state": "suggestion"},
         total=5, worker_id="w1"):
    return InspectionRunner(ledger, step, total, task_id=7, worker_id=worker_id)


def test_same_content_returns_same_run(ledger):
    r = make(ledger)
    first, created = r.submit("u1:1/2", "1/2", [1, 1, 5, 5], "track it", "model-v1")
    assert created
    again, created = r.submit("u1:1/2", "1/2", [1, 1, 5, 5], "track it", "model-v1")
    assert not created and again == first
    assert len([k for k in ledger.db.execute("SELECT job_id FROM jobs").fetchall()]) == 1


def test_changed_content_is_a_conflict(ledger):
    r = make(ledger)
    r.submit("u1:1/2", "1/2", [1, 1, 5, 5], "track it", "model-v1")
    with pytest.raises(ValueError, match="different inputs"):
        r.submit("u1:1/2", "1/2", [1, 1, 5, 5], "track it", "model-v2")
    with pytest.raises(ValueError, match="different inputs"):
        r.submit("u1:1/2", "1/2", [2, 2, 6, 6], "track it", "model-v1")


def test_run_completes_and_records_every_frame(ledger):
    r = make(ledger)
    run_id, _ = r.submit("u1:1/2", "1/2", [1, 1, 5, 5], "track it", "m")
    r.start(run_id)
    r.join(run_id)
    s = r.status(run_id)
    assert s.status == "prepared" and s.processed == 5 and s.total == 5
    assert s.unresolved == []


def test_unresolved_frames_stay_visible(ledger):
    def step(i):
        return {"box": None, "state": "review_required"} if i == 2 else {"box": [0, 0, 1, 1], "state": "suggestion"}

    r = make(ledger, step=step)
    run_id, _ = r.submit("u1:1/2", "1/2", [1, 1, 5, 5], "track it", "m")
    r.start(run_id)
    r.join(run_id)
    s = r.status(run_id)
    assert s.unresolved == [2] and s.review == 1


def test_restart_resumes_without_duplicates(ledger, tmp_path):
    calls = []

    def crashy(i):
        calls.append(i)
        if i == 3:
            raise RuntimeError("worker lost")
        return {"box": [0, 0, 1, 1], "state": "suggestion"}

    r = make(ledger, step=crashy)
    run_id, _ = r.submit("u1:1/2", "1/2", [1, 1, 5, 5], "track it", "m")
    r.start(run_id)
    r.join(run_id)
    assert r.status(run_id).status == "failed"
    # a second runner (a restarted worker) resumes from the checkpoint
    r2 = make(ledger, step=lambda i: {"box": [0, 0, 1, 1], "state": "suggestion"}, worker_id="w2")
    r2.start(run_id)
    r2.join(run_id)
    s = r2.status(run_id)
    assert s.processed == 5  # no duplicate frame rows
    indices = [e["payload"]["index"] for e in ledger.events("u1:1/2") if e["kind"] == "frame.done"]
    assert len(indices) == len(set(indices))


def test_fenced_worker_cannot_commit(ledger):
    gate = {"stop": False}

    def slow(i):
        if i == 1:
            gate["stop"] = True
        return {"box": [0, 0, 1, 1], "state": "suggestion"}

    r = make(ledger, step=slow, worker_id="w1")
    run_id, _ = r.submit("u1:1/2", "1/2", [1, 1, 5, 5], "track it", "m")
    # another worker takes over the lease with a NEW token while w1 holds the old one
    session = "u1:1/2"
    w1_token = ledger.acquire_lease(7, session, "w1", ttl_seconds=0)
    ledger.acquire_lease(7, session, "w2", ttl_seconds=300)
    assert not ledger.lease_valid(7, session, w1_token)
    r.start(run_id)
    r.join(run_id)
    assert r.status(run_id).processed == 0  # fenced out before committing anything


def test_cancel_is_acknowledged_not_assumed(ledger):
    r = make(ledger)
    run_id, _ = r.submit("u1:1/2", "1/2", [1, 1, 5, 5], "track it", "m")
    r.cancel(run_id)
    assert r.status(run_id).status == "cancel_requested"  # requested, not yet cancelled
    r.start(run_id)
    r.join(run_id)
    assert r.status(run_id).status == "cancelled"


def test_submission_key_is_content_addressed():
    assert submission_key("1/2", [1, 2, 3, 4], "go", "m") == submission_key("1/2", [1, 2, 3, 4], "go", "m")
    assert submission_key("1/2", [1, 2, 3, 4], "go", "m") != submission_key("1/2", [1, 2, 3, 5], "go", "m")