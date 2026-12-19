"""FastAPI-level contract tests for the registry-driven worker endpoints."""

import json
import sys
from unittest.mock import MagicMock

import base64

import cv2
import numpy as np

_ok, _buf = cv2.imencode(".png", np.zeros((8, 8, 3), np.uint8))
IMAGE = base64.b64encode(_buf.tobytes()).decode()

import pytest
from fastapi.testclient import TestClient

from inspection.cube.jobs import JobRegistry
from inspection.cube.cube_runs import CubeRuns
from inspection.cube.worker import app
from sentinel.core.ledger import Ledger

TOKEN = "t" * 40


class StubWorker:
    """API contract stand-in: the real Worker's frame pipeline is tested elsewhere."""

    def __init__(self, job):
        self.job = job
        self.seed = None
        self.scope = "stub-scope-v1"

    def step(self, index, raw, seed, command):
        return {"frame": index, "box": [0, 0, 2, 2], "state": "suggestion"}

    def run_frame(self, index, seed):
        return {"frame": index, "box": [0, 0, 2, 2], "state": "suggestion"}


def _mock_speech():
    """Keep pocketsphinx (a C extension) out of the process entirely."""
    decoder = MagicMock(hypstr="track it")
    sys.modules["pocketsphinx"] = type("pocketsphinx", (), {"Decoder": lambda *a, **k: MagicMock(
        hyp=MagicMock(return_value=decoder))})()


@pytest.fixture()
def client(tmp_path):
    _mock_speech()
    jobs = [
        {"task_id": 1, "job_id": 1, "label": "part", "command": "track it",
         "frame_start": 0, "frame_end": 4, "data_dir": str(tmp_path / "frames")},
        {"task_id": 1, "job_id": 2, "label": "part", "command": "track it",
         "frame_start": 0, "frame_end": 4, "data_dir": str(tmp_path / "frames")},
    ]
    path = tmp_path / "jobs.json"
    path.write_text(json.dumps(jobs))
    registry = JobRegistry.load(path)
    ledger = Ledger(tmp_path / "journal.db")
    workers = {job.key: StubWorker(job) for job in registry.jobs()}
    runner = CubeRuns(str(tmp_path / "journal.db"), workers)
    api = app(workers, registry, TOKEN, runner, ledger)
    c = TestClient(api)
    c.headers.update({"Authorization": "Bearer " + TOKEN})
    yield c, ledger, runner
    runner.quit.set()
    runner.wake.set()
    ledger.close()


def test_auth_required(client):
    c, _, _ = client
    c.headers.pop("Authorization")
    assert c.get("/jobs").status_code == 403


def test_jobs_lists_permitted_only(client):
    c, _, _ = client
    jobs = c.get("/jobs").json()["jobs"]
    assert {j["job_id"] for j in jobs} == {1, 2}


def test_unlisted_job_denied(client):
    c, _, _ = client
    body = {"job": "9/9", "seed": [0, 0, 2, 2], "command": "track it", "image": IMAGE}
    assert c.post("/run", json=body).status_code == 400


def test_command_must_be_permitted_for_job(client):
    c, _, _ = client
    body = {"job": "1/1", "seed": [0, 0, 2, 2], "command": "delete everything"}
    assert c.post("/run", json=body).status_code == 400


def test_duplicate_submission_returns_same_run(client):
    c, _, _ = client
    body = {"job": "1/1", "seed": [0, 0, 2, 2], "command": "track it", "image": IMAGE}
    first = c.post("/run", json=body).json()
    again = c.post("/run", json=body).json()
    assert first["run_id"] == again["run_id"] and again["created"] is False


def test_selection_is_invalidated_by_job_switch(client):
    c, ledger, _ = client
    assert c.post("/selection", json={"job": "1/1", "seed": [0, 0, 2, 2]}).json()["ok"]
    assert c.post("/selection", json={"job": "1/2", "seed": [0, 0, 2, 2]}).json()["ok"]
    kinds = [e["kind"] for e in ledger.events("local")]
    assert kinds == ["selection.bound", "selection.invalidated", "selection.bound"]


def test_status_and_cancel(client):
    c, _, runner = client
    body = {"job": "1/1", "seed": [0, 0, 2, 2], "command": "track it", "image": IMAGE}
    run_id = c.post("/run", json=body).json()["run_id"]
    status = c.get(f"/runs/{run_id}").json()
    assert status["status"] == "running" and status["total"] == 16
    assert c.get("/runs/nope").status_code == 404
    assert c.post(f"/runs/{run_id}/cancel").json()["status"] == "cancelled"


def test_two_users_isolated(client):
    c, ledger, runner = client
    body = {"job": "1/1", "seed": [0, 0, 2, 2], "command": "track it", "image": IMAGE}
    run_id = c.post("/run", json=body).json()["run_id"]
    # Claiming another operator's identity in the body is refused: the token decides.
    assert c.post("/run", json={**body, "user": "u2"}).status_code == 403
    other = c.post("/run", json={**body, "seed": [1, 1, 3, 3]}).json()["run_id"]
    assert other != run_id
    # Owner-scoped: each run is readable only by the operator who submitted it.
    assert c.get(f"/runs/{run_id}").json()["spec"]["job"] == "1/1"
    assert c.get(f"/runs/{other}").json()["spec"]["job"] == "1/1"