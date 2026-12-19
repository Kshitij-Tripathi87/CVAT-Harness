"""Durable cube runs: idempotency, owner isolation, fencing and fault outcomes."""

import json
from types import SimpleNamespace

import pytest

from inspection.cube.cube_runs import CubeRuns


class StubWorker:
    def __init__(self):
        self.job = SimpleNamespace(key="1/1", command="track it")
        self.scope = "scope-v1"
        self.fail_at = None

    def run_frame(self, index, seed):
        if self.fail_at == index:
            raise RuntimeError("frame lost")
        return {"frame": index, "box": None if index == 2 else [0, 0, 5, 5],
                "state": "review_required" if index == 2 else "suggestion"}


@pytest.fixture()
def runs(tmp_path):
    r = CubeRuns(str(tmp_path / "runs.db"), {"1/1": StubWorker()})
    yield r
    r.quit.set()
    r.wake.set()


SEED = [0, 0, 5, 5]


def row(runs, run_id):
    with runs.connection() as db:
        return db.execute("SELECT * FROM cube_submissions WHERE id=?", (run_id,)).fetchone()


def test_duplicate_submission_is_one_run(runs):
    first, created = runs.submit("u1", runs.workers["1/1"], SEED)
    again, created_again = runs.submit("u1", runs.workers["1/1"], SEED)
    assert created and not created_again and first == again
    other, created_other = runs.submit("u1", runs.workers["1/1"], [1, 1, 6, 6])
    assert created_other and other != first


def test_owner_isolation(runs):
    run_id, _ = runs.submit("u1", runs.workers["1/1"], SEED)
    with pytest.raises(KeyError):
        runs.status("u2", run_id)  # another operator cannot read it
    with pytest.raises(KeyError):
        runs.control("u2", run_id, "cancel")


def test_advance_processes_frames_and_reports_review(runs):
    run_id, _ = runs.submit("u1", runs.workers["1/1"], SEED)
    for _ in range(3):
        runs.advance(row(runs, run_id))
    s = runs.status("u1", run_id)
    assert s["processed"] == 3 and s["review"] == 1
    assert [r["frame"] for r in s["results"]] == [0, 1, 2]


def test_stale_generation_cannot_commit(runs):
    run_id, _ = runs.submit("u1", runs.workers["1/1"], SEED)
    stale = row(runs, run_id)
    runs.control("u1", run_id, "pause")  # bumps generation
    runs.advance(stale)  # old worker returns with the old generation
    assert runs.status("u1", run_id)["processed"] == 0  # rejected, no duplicate frame


def test_pause_resume_cancel(runs):
    run_id, _ = runs.submit("u1", runs.workers["1/1"], SEED)
    assert runs.control("u1", run_id, "pause")["status"] == "paused"
    assert runs.control("u1", run_id, "resume")["status"] == "running"
    assert runs.control("u1", run_id, "cancel")["status"] == "cancelled"
    with pytest.raises(KeyError):
        runs.status("u1", "unknown")


def test_source_change_fails_the_run(runs):
    run_id, _ = runs.submit("u1", runs.workers["1/1"], SEED)
    runs.workers["1/1"].scope = "scope-v2"  # pixels/hash changed under the run
    runs.advance(row(runs, run_id))
    assert runs.status("u1", run_id)["status"] == "failed"


def test_one_failed_run_does_not_stop_the_queue(runs):
    runs.workers["1/1"].fail_at = 0
    bad, _ = runs.submit("u1", runs.workers["1/1"], SEED)
    runs.advance(row(runs, bad))
    assert runs.status("u1", bad)["status"] == "failed"
    runs.workers["1/1"].fail_at = None
    good, _ = runs.submit("u1", runs.workers["1/1"], [2, 2, 7, 7])
    runs.advance(row(runs, good))
    assert runs.status("u1", good)["processed"] == 1


def test_run_completes_after_all_frames(runs):
    run_id, _ = runs.submit("u1", runs.workers["1/1"], SEED)
    for _ in range(16):
        runs.advance(row(runs, run_id))
    s = runs.status("u1", run_id)
    assert s["status"] == "prepared" and s["processed"] == 16
    assert len({r["frame"] for r in s["results"]}) == 16  # no duplicates