"""Read-only ViSP cube experiment. Serve behind a loopback SSH tunnel."""

import argparse
import base64
from contextlib import closing
from io import BytesIO
import wave
import hashlib
import json
import os
from pathlib import Path
import secrets
import sqlite3

import cv2
from PIL import Image
from fastapi import Depends, FastAPI, Header, HTTPException, Request
import numpy as np
import uvicorn

ROOT = Path(__file__).resolve().parent
JOB = "2845121/4840523"
COMMAND = "track the cube"


def iou(a, b):
    def area(r):
        return (r[2] - r[0]) * (r[3] - r[1])

    intersection = max(0, min(a[2], b[2]) - max(a[0], b[0])) * max(
        0, min(a[3], b[3]) - max(a[1], b[1])
    )
    return intersection / (area(a) + area(b) - intersection)


class Worker:
    def __init__(self, directory, database):
        self.database = database
        self.images = []
        hashes = (ROOT / "frames.sha256").read_text().splitlines()
        for line in hashes:
            sha, name = line.split()
            raw = (directory / name).read_bytes()
            if hashlib.sha256(raw).hexdigest() != sha:
                raise ValueError(f"Unrecognized source: {name}")
            self.images.append(
                cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_GRAYSCALE)
            )
        self.scope = hashlib.sha256(("v1:" + JOB + str(hashes)).encode()).hexdigest()
        self.gold = json.loads((ROOT / "reference.json").read_text())
        with closing(sqlite3.connect(database)) as db:
            db.executescript("""CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY,scope TEXT,seed TEXT);
            CREATE TABLE IF NOT EXISTS frames(run TEXT,idx INTEGER,box TEXT,PRIMARY KEY(run,idx));""")

    def step(self, index, raw, seed, command):
        if (
            not isinstance(command, str)
            or command.strip().lower().rstrip(".") != COMMAND
            or type(index) is not int
            or not 0 <= index < len(self.images)
        ):
            raise ValueError("Expected 'track the cube' and a valid frame")
        if (
            not isinstance(seed, list)
            or len(seed) != 4
            or any(type(x) is not int for x in seed)
        ):
            raise ValueError("Invalid selection")
        x, y, r, b = seed
        if not (
            0 <= x < r <= 640 and 0 <= y < b <= 480 and iou(seed, self.gold["0"]) >= 0.6
        ):
            raise ValueError("Select the printed cube tightly on frame zero")
        # Verify decoded Cloud pixels, allowing only small codec differences.
        # A nearby frame can be globally similar; compare the cube region as well.
        with Image.open(BytesIO(raw), formats=["JPEG", "PNG"]) as header:
            if header.size != (640, 480):
                raise ValueError("Unexpected dimensions")
        frame = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_GRAYSCALE)
        if frame is None or frame.shape != (480, 640):
            raise ValueError("Unexpected image")
        diff = cv2.absdiff(frame, self.images[index])
        if diff.mean() > 4 or diff[105:280, 265:430].mean() > 6:
            raise ValueError("Pixels differ from the approved video frame")
        key = hashlib.sha256(json.dumps([self.scope, seed]).encode()).hexdigest()
        with closing(sqlite3.connect(self.database)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                "INSERT OR IGNORE INTO runs VALUES(?,?,?)",
                (key, self.scope, json.dumps(seed)),
            )
            saved = db.execute(
                "SELECT box FROM frames WHERE run=? AND idx=?", (key, index)
            ).fetchone()
            if saved:
                return json.loads(saved[0])
            if index:
                prev = db.execute(
                    "SELECT box FROM frames WHERE run=? AND idx=?", (key, index - 1)
                ).fetchone()
                if not prev:
                    raise ValueError("Resume at the first unfinished frame")
                prev = json.loads(prev[0])
                if prev["box"] is None:
                    box = None
                else:
                    # Small, measured motion on this bench clip. The original template never drifts.
                    px, py, pr, pb = prev["box"]
                    lx, ly = max(0, px - 12), max(0, py - 12)
                    roi = frame[ly : min(480, pb + 12), lx : min(640, pr + 12)]
                    template = self.images[0][y:b, x:r]
                    corr = cv2.matchTemplate(roi, template, cv2.TM_CCOEFF_NORMED)
                    _, score, _, (dx, dy) = cv2.minMaxLoc(corr)
                    box = (
                        [lx + dx, ly + dy, lx + dx + r - x, ly + dy + b - y]
                        if score >= 0.68
                        else None
                    )
            else:
                box = seed
            result = dict(
                frame=index, box=box, state="suggestion" if box else "review_required"
            )
            if index == len(self.images) - 1:
                boxes = {
                    i: json.loads(v)["box"]
                    for i, v in db.execute(
                        "SELECT idx,box FROM frames WHERE run=?", (key,)
                    )
                }
                boxes[index] = box
                overlap = [
                    iou(boxes[i], truth) if boxes[i] else 0.0
                    for n, truth in self.gold.items()
                    if (i := int(n)) > 0
                ]
                result["scores"] = {
                    "mean_box_iou": sum(overlap) / len(overlap),
                    "scored_frames": len(overlap),
                    "at_50": sum(s >= 0.5 for s in overlap),
                }
            db.execute(
                "INSERT INTO frames VALUES(?,?,?)", (key, index, json.dumps(result))
            )
            return result


def app(worker, token):
    def auth(authorization: str = Header(default="")):
        if not secrets.compare_digest(
            authorization.encode(), ("Bearer " + token).encode()
        ):
            raise HTTPException(403)

    api = FastAPI(
        docs_url=None, redoc_url=None, openapi_url=None, dependencies=[Depends(auth)]
    )

    @api.post("/speech")
    async def speech(request: Request):
        from pocketsphinx import Decoder

        raw = bytearray()
        async for chunk in request.stream():
            if len(raw) + len(chunk) > 320100:
                raise HTTPException(413)
            raw.extend(chunk)
        try:
            with wave.open(BytesIO(raw)) as clip:
                if (clip.getnchannels(), clip.getsampwidth(), clip.getframerate()) != (
                    1,
                    2,
                    16000,
                ):
                    raise ValueError()
                pcm = clip.readframes(clip.getnframes())
                if not 3200 <= len(pcm) <= 320000 or len(pcm) != clip.getnframes() * 2:
                    raise ValueError()
            samples = np.frombuffer(pcm, dtype="<i2").astype(float)
            if np.sqrt(np.mean(samples**2)) < 32:
                raise ValueError()
            decoder = Decoder(samprate=16000, loglevel="ERROR")
            decoder.add_jsgf_string(
                "commands",
                "#JSGF V1.0; grammar commands; public <c> = track the cube | stop | cancel;",
            )
            decoder.activate_search("commands")
            decoder.start_utt()
            decoder.process_raw(pcm, False, True)
            decoder.end_utt()
            hypothesis = decoder.hyp()
            if not hypothesis or hypothesis.hypstr != COMMAND:
                raise ValueError()
            return {"transcript": COMMAND}
        except (wave.Error, EOFError, ValueError):
            raise HTTPException(
                422, "Repeat the inspection command or type it"
            ) from None

    @api.post("/frame")
    async def frame(request: Request):
        try:
            buf = bytearray()
            async for chunk in request.stream():
                if len(buf) + len(chunk) > 1_000_000:
                    raise ValueError("Frame exceeds budget")
                buf.extend(chunk)
            data = json.loads(buf)
            if data["job"] != JOB:
                raise ValueError("Wrong job")
            return worker.step(
                data["index"],
                base64.b64decode(data["image"], validate=True),
                data["seed"],
                data["command"],
            )
        except (KeyError, TypeError, ValueError, OSError) as exc:
            raise HTTPException(
                400, "Invalid frame, selection, command, job or order"
            ) from exc

    return api


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("frames", type=Path)
    parser.add_argument("journal", type=Path)
    args = parser.parse_args()
    token = os.environ.get("HARNESS_CUBE_TOKEN", "")
    if len(token) < 32 or not token.isascii():
        parser.error(
            "Set HARNESS_CUBE_TOKEN to a private ASCII token of at least 32 characters"
        )
    uvicorn.run(
        app(Worker(args.frames, args.journal), token), host="127.0.0.1", port=8913
    )
