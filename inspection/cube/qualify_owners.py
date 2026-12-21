"""Exercise two authenticated operators against the same read-only cube worker."""
import argparse
import base64
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import secrets
import tempfile
import time
from unittest.mock import patch

from fastapi.testclient import TestClient

from inspection.cube.cube_runs import CubeRuns
from inspection.cube.jobs import InspectionJob, JobRegistry
from inspection.cube.worker import Worker, app
from sentinel.core.ledger import Ledger


def check(directory):
    tokens = {name: secrets.token_urlsafe(32) for name in ("first", "second")}
    headers = [{"Authorization": "Bearer " + value} for value in tokens.values()]
    job = InspectionJob(2845121, 4840523, "printed cube", "track the cube", 0, 16, str(directory))
    seeds = [[302, 138, 410, 259], [305, 140, 407, 257]]
    raw = base64.b64encode((directory / "image0090.png").read_bytes()).decode()
    with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, HARNESS_OPERATOR_TOKENS=json.dumps(tokens)):
        db = Path(temp) / "journal.db"
        worker = Worker(directory, db, job)
        workers = {job.key: worker}
        with TestClient(app(workers, JobRegistry([job]), "", CubeRuns(db, workers), Ledger(db))) as client:
            def submit(i):
                body = dict(job=job.key, seed=seeds[i], command=job.command, image=raw)
                response = client.post("/run", headers=headers[i], json=body)
                response.raise_for_status()
                return response.json()["run_id"]

            with ThreadPoolExecutor(2) as executor:
                ids = list(executor.map(submit, range(2)))
            assert ids[0] != ids[1]
            for i, run_id in enumerate(ids):
                assert submit(i) == run_id
                url = "/runs/" + run_id
                assert client.get(url).status_code == 403
                assert client.get(url, headers=headers[1-i]).status_code == 404
                for action in ("pause", "resume", "cancel"):
                    assert client.post(url + "/" + action, headers=headers[1-i]).status_code == 404
                deadline = time.monotonic() + 10
                while time.monotonic() < deadline:
                    result = client.get(url, headers=headers[i]).json()
                    if result["status"] == "prepared":
                        break
                    time.sleep(.02)
                assert result["status"] == "prepared", result
                assert result["spec"]["seed"] == seeds[i]
                assert result["processed"] == 16
                assert result["results"][0]["box"] == seeds[i]
                assert [frame["frame"] for frame in result["results"]] == list(range(16))
                assert result["results"] == [worker.run_frame(frame, seeds[i]) for frame in range(16)]
            assert client.post("/frame", headers=headers[0], json={}).status_code == 403
    print("Two concurrent operators: distinct runs, stable retries, private controls, 16/16 results per seed.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    check(parser.parse_args().directory)
