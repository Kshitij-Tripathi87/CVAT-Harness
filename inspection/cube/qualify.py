"""Interrupt the HTTP worker and compare replay against an uninterrupted run."""

import argparse
from hashlib import sha256
import base64
import json
import os
from pathlib import Path
import secrets
import sqlite3
import subprocess
import sys
import tempfile
import time
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError

import cv2

from inspection.cube.worker import ROOT, iou

COMMAND = "track the cube"
JOB = "2845121/4840523"


def check(frames, movie):
    cap = cv2.VideoCapture(str(movie))
    samples = []
    while True:
        ok, pixels = cap.read()
        if not ok:
            break
        ok, data = cv2.imencode(".jpg", pixels, [cv2.IMWRITE_JPEG_QUALITY, 95])
        assert ok
        samples.append(base64.b64encode(data).decode())
    cap.release()
    assert len(samples) == 16
    gold = json.loads((ROOT / "reference.json").read_text())
    seed = gold["0"]
    token = secrets.token_urlsafe(32)

    def post(index):
        body = dict(
            job=JOB, index=index, image=samples[index], command=COMMAND, seed=seed
        )
        req = Request(
            "http://127.0.0.1:8913/frame",
            data=json.dumps(body).encode(),
            headers={
                "Authorization": "Bearer " + token,
                "Content-Type": "application/json",
            },
        )
        with urlopen(req, timeout=5) as res:
            return json.load(res)

    def session(db, indices):
        config = db.parent / "jobs.json"
        config.write_text(json.dumps([dict(task_id=2845121, job_id=4840523, label="printed cube",
                                          command=COMMAND, frame_end=16, data_dir=str(frames.resolve()))]))
        proc = subprocess.Popen(
            [sys.executable, "-m", "inspection.cube.worker", str(db), "--jobs", str(config)],
            env={**os.environ, "HARNESS_CUBE_TOKEN": token},
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            for _ in range(200):
                if proc.poll() is not None:
                    raise RuntimeError("Server failed to start; check port 8913")
                try:
                    with urlopen("http://127.0.0.1:8913/", timeout=0.2):
                        pass
                except HTTPError:
                    break
                except URLError:
                    time.sleep(0.05)
            else:
                raise TimeoutError("worker startup")
            return [post(i) for i in indices]
        finally:
            proc.kill()
            proc.wait()

    with tempfile.TemporaryDirectory() as tmp:
        journal = Path(tmp) / "interrupted.db"
        first = session(journal, range(7))
        with sqlite3.connect(journal) as db:
            assert db.execute("select count(*) from frames").fetchone() == (7,)
        resumed = session(journal, range(16))
        clean = session(Path(tmp) / "clean.db", range(16))
        assert first == resumed[:7] and clean == resumed
        with sqlite3.connect(journal) as db:
            assert db.execute("select count(*) from frames").fetchone() == (16,)
    overlap = {
        i: iou(resumed[int(i)]["box"], box) if resumed[int(i)]["box"] else 0.0
        for i, box in gold.items()
        if int(i) > 0
    }
    return dict(
        frames=16,
        interrupted_after=7,
        resume_equals_clean=True,
        reported=sum(r["box"] is not None for r in resumed),
        scored_frames=len(overlap),
        box_iou=overlap,
        mean_box_iou=sum(overlap.values()) / len(overlap),
        fixed_box_mean_iou=sum(iou(seed, gold[i]) for i in overlap) / len(overlap),
        movie_sha256=sha256(movie.read_bytes()).hexdigest(),
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("frames", type=Path)
    p.add_argument("movie", type=Path)
    args = p.parse_args()
    print(json.dumps(check(args.frames, args.movie), indent=2))
