"""Read-only ViSP cube experiment. Serve behind a loopback SSH tunnel.

Jobs come from an administrator allowlist (SENTINEL_JOBS JSON file); a job not
listed is denied exactly like the old single-job check. Runs are submitted once
and owned by the server (see runner.py); closing the browser stops polling only.
"""

import argparse
import base64
from contextlib import closing
from contextlib import asynccontextmanager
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
from starlette.concurrency import run_in_threadpool
import numpy as np
import uvicorn

from inspection.cube.jobs import InspectionJob, JobRegistry
from inspection.cube.cube_runs import CubeRuns
from inspection.cube.agent_planner import (configured_planner, PlannerError, PUBLIC_JOB,
                                            validate_choice, MESSAGES, HINDI)
from inspection.cube.voice import SarvamSpeech, SpeechProviderError, validate_audio
from sentinel.core.deployment_policy import DataEgressPolicy

ROOT = Path(__file__).resolve().parent


def iou(a, b):
    def area(r):
        return (r[2] - r[0]) * (r[3] - r[1])

    intersection = max(0, min(a[2], b[2]) - max(a[0], b[0])) * max(
        0, min(a[3], b[3]) - max(a[1], b[1])
    )
    return intersection / (area(a) + area(b) - intersection)


def command_plan(data, registry):
    """Resolve a finalized command against a permitted job without starting work."""
    if not isinstance(data, dict) or not isinstance(data.get("job"), str):
        raise ValueError("Invalid job")
    parts = data["job"].split("/")
    if len(parts) != 2 or any(not part.isascii() or not part.isdigit() for part in parts):
        raise ValueError("Invalid job")
    job = registry.get(int(parts[0]), int(parts[1]))
    if job is None or job.key != data["job"]:
        raise ValueError("Job is not permitted")
    command = data.get("command")
    if not isinstance(command, str) or not command.strip() or len(command) > 512:
        raise ValueError("Enter a command")
    normalized = " ".join(command.strip().lower().rstrip(".!?").split())
    aliases = {"track the cube", "track cube", "follow the cube", "follow cube",
               "track this cube", "track the selected cube", "track the cube to the end",
               "track this cube to the end", "track the cube throughout the video"}
    if normalized != job.command and not (job.command == "track the cube" and normalized in aliases):
        raise ValueError("Command is not supported for this job")
    seed = data.get("seed")
    if seed is None:
        return {"action": "ask_for_box", "message": "Draw a box around the cube."}
    if (not isinstance(seed, list) or len(seed) != 4 or
            any(type(value) is not int for value in seed)):
        raise ValueError("Invalid selection")
    x, y, right, bottom = seed
    if not (0 <= x < right <= 640 and 0 <= y < bottom <= 480):
        raise ValueError("Invalid selection")
    if type(data.get("frame")) is not int or data["frame"] != job.frame_start:
        raise ValueError("Select the object on the first frame")
    return {"action": "track_preview", "job": job.key, "seed": seed, "command": job.command,
            "frame_start": job.frame_start, "frame_end": job.frame_end - 1}


class Worker:
    def __init__(self, directory, database, job: InspectionJob):
        self.database = database
        self.job = job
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
        self.scope = hashlib.sha256(("v1:" + job.key + str(hashes)).encode()).hexdigest()
        self.gold = json.loads((ROOT / "reference.json").read_text())
        with closing(sqlite3.connect(database)) as db:
            db.executescript("""CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY,scope TEXT,seed TEXT);
            CREATE TABLE IF NOT EXISTS frames(run TEXT,idx INTEGER,box TEXT,PRIMARY KEY(run,idx));""")

    def run_key(self, seed):
        return hashlib.sha256(json.dumps([self.scope, seed]).encode()).hexdigest()

    def checkpoint(self, seed):
        key = self.run_key(seed)
        with closing(sqlite3.connect(self.database)) as db:
            saved = db.execute("SELECT COUNT(*) FROM frames WHERE run=?", (key,)).fetchone()[0]
        return {"run_id": key, "saved": saved}

    def step(self, index, raw, seed, command):
        if (
            not isinstance(command, str)
            or command.strip().lower().rstrip(".") != self.job.command
            or type(index) is not int
            or not self.job.covers(index)
            or not 0 <= index < len(self.images)
        ):
            raise ValueError(f"Expected {self.job.command!r} and a frame in range")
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
        key = self.run_key(seed)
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

    def run_frame(self, index, seed):
        """Server-owned execution: no browser image, the stored source frame is used."""
        if not self.job.covers(index) or not 0 <= index < len(self.images):
            raise ValueError("frame outside the permitted range")
        frame = self.images[index]
        ok, buf = cv2.imencode(".png", frame)
        if not ok:
            raise ValueError("cannot encode source frame")
        return self.step(index, buf.tobytes(), seed, self.job.command)

def app(workers, registry, token, runner, ledger, cloud_speech=None, planner=None, *, egress_policy=None):
    egress = egress_policy or DataEgressPolicy.from_env()
    operators = json.loads(os.environ.get("HARNESS_OPERATOR_TOKENS", "{}"))
    if not isinstance(operators, dict) or any(
        not user or not isinstance(secret, str) or len(secret) < 32 or not secret.isascii()
        for user, secret in operators.items()
    ) or len(set(operators.values())) != len(operators):
        raise ValueError("Invalid operator token configuration")
    if not operators and (len(token)<32 or not token.isascii()):
        raise ValueError("Missing single-operator token")
    credentials = operators or {"local": token}
    def auth(authorization: str = Header(default="")):
        for user, secret in credentials.items():
            if secrets.compare_digest(authorization.encode(), ("Bearer " + secret).encode()):
                return user
        raise HTTPException(403)

    @asynccontextmanager
    async def lifespan(_app):
        runner.start()  # server owns work: recover and resume unfinished runs
        try:
            yield
        finally:
            runner.stop()

    api = FastAPI(
        docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan,
        dependencies=[Depends(auth)],
    )

    @api.get("/jobs")
    async def jobs():
        """Permitted jobs for this deployment (the panel needs no code change)."""
        return {"jobs": [
            {"task_id": job.task_id, "job_id": job.job_id, "label": job.label,
             "command": job.command, "frame_start": job.frame_start,
             "frame_end": job.frame_end}
            for job in registry.jobs()
        ]}

    @api.post("/selection")
    async def selection(request: Request, user=Depends(auth)):
        """Bind a seed box to (operator, job). A new job invalidates the old one."""
        try:
            buf = bytearray()
            async for chunk in request.stream():
                if len(buf) + len(chunk) > 100_000:
                    raise ValueError("selection too large")
                buf.extend(chunk)
            data = json.loads(buf)
            if data.get("user", user) != user:
                raise HTTPException(403)
            job_key = str(data["job"])
            seed = data["seed"]
            if not isinstance(seed, list) or len(seed) != 4 or any(type(x) is not int for x in seed):
                raise ValueError("invalid selection")
            task_id, job_id = (int(part) for part in job_key.split("/"))
            job = registry.get(task_id, job_id)
            if job is None:
                raise ValueError("job is not permitted")
            previous = ledger.events(user)
            for event in previous:
                if event["kind"] == "selection.bound" and event["payload"]["job"] != job_key:
                    ledger.record(user, "selection.invalidated", {"job": job_key})
                    break
            ledger.record(user, "selection.bound",
                          {"job": job_key, "seed": seed, "frame": int(data.get("frame", 0)),
                           "revision": str(data.get("revision", ""))})
            return {"ok": True, "job": job_key}
        except (KeyError, TypeError, ValueError) as exc:
            raise HTTPException(400, "Invalid selection or job") from exc

    @api.post("/command")
    async def command(request: Request):
        raw = bytearray()
        async for chunk in request.stream():
            if len(raw) + len(chunk) > 4096:
                raise HTTPException(413)
            raw.extend(chunk)
        try:
            data = json.loads(raw)
            try:
                return command_plan(data, registry)
            except ValueError as exc:
                if planner is None or str(exc) != "Command is not supported for this job" or data.get("job") != PUBLIC_JOB:
                    raise
            # Validate context independent of the model before any cloud call.
            canonical = command_plan({**data, "command": "track the cube"}, registry)
            if canonical["action"] != "track_preview":
                return canonical
            if (canonical["frame_start"], canonical["frame_end"], canonical["command"]) != (0, 15, "track the cube"):
                raise ValueError("Cloud planner requires the original public cube fixture")
            if not egress.allows_external("text", data["command"].encode("utf-8")):
                raise HTTPException(403, "Cloud text not approved for this deployment and payload")
            choice = await run_in_threadpool(planner, data["command"])
            intent = validate_choice(choice)["intent"]
            if intent != "track_preview":
                return {"action": "clarify", "message": MESSAGES[intent], "message_hi": HINDI[intent]}
            return {**canonical, "requires_confirmation": True}
        except PlannerError as exc:
            raise HTTPException(503, str(exc)) from None
        except (ValueError, TypeError, KeyError) as exc:
            raise HTTPException(400, str(exc)) from exc

    @api.post("/run")
    async def run(request: Request, user=Depends(auth)):
        raw = bytearray()
        async for chunk in request.stream():
            raw.extend(chunk)
            if len(raw) > 1_000_000:
                raise HTTPException(413)
        try:
            data = json.loads(raw)
            if data.get("user", user) != user:
                raise HTTPException(403)
            plan_input = dict(data)
            plan_input.setdefault("frame", 0)
            plan = command_plan(plan_input, registry)
            if plan["action"] != "track_preview":
                raise ValueError("Selection required")
            worker = workers[data["job"]]
            # Validate the selected Cloud frame, box and command before queuing.
            # The worker enforces its own permitted command and half-open frame range.
            worker.step(0, base64.b64decode(data["image"], validate=True), data["seed"], plan["command"])
            run_id, created = runner.submit(user, worker, data["seed"])
            return {"run_id": run_id, "created": created, "job": worker.job.key}
        except (KeyError, ValueError, TypeError, OSError) as exc:
            raise HTTPException(400, "Invalid cube submission") from exc

    @api.get("/runs/{run_id}")
    def status(run_id: str, user=Depends(auth)):
        try:
            return runner.status(user, run_id)
        except KeyError:
            raise HTTPException(404, "Unknown run") from None

    @api.post("/runs/{run_id}/{action}")
    def control(run_id: str, action: str, user=Depends(auth)):
        if action not in ("pause", "cancel", "resume"):
            raise HTTPException(404)
        try:
            return runner.control(user, run_id, action)
        except KeyError:
            raise HTTPException(404, "Unknown run") from None

    @api.post("/speech")
    async def speech(request: Request, x_speech_provider: str = Header(default="local"),
                     x_speech_language: str = Header(default="auto")):
        raw = bytearray()
        async for chunk in request.stream():
            if len(raw) + len(chunk) > 320100:
                raise HTTPException(413)
            raw.extend(chunk)
        try:
            validate_audio(bytes(raw))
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
            if x_speech_provider == "sarvam":
                if not egress.allows_external("audio", bytes(raw)):
                    raise HTTPException(403, "Cloud audio not approved for this deployment and payload")
                if cloud_speech is None:
                    raise HTTPException(503, "Cloud speech is not configured")
                return await run_in_threadpool(cloud_speech.transcribe, bytes(raw), x_speech_language)
            if x_speech_provider != "local":
                raise ValueError()
            from pocketsphinx import Decoder
            decoder = Decoder(samprate=16000, loglevel="ERROR")
            decoder.add_jsgf_string(
                "commands",
                "#JSGF V1.0; grammar commands; public <c> = " + " | ".join(
                    sorted({c for c in registry.commands()} | {"stop", "cancel"})
                ) + ";",
            )
            decoder.activate_search("commands")
            decoder.start_utt()
            decoder.process_raw(pcm, False, True)
            decoder.end_utt()
            hypothesis = decoder.hyp()
            if not hypothesis or hypothesis.hypstr not in registry.commands():
                raise ValueError()
            return {"transcript": hypothesis.hypstr}
        except SpeechProviderError as exc:
            raise HTTPException(503, str(exc)) from None
        except (wave.Error, EOFError, ValueError):
            raise HTTPException(
                422, "Repeat the inspection command or type it"
            ) from None

    @api.post("/frame")
    async def frame(request: Request):
        if operators:
            raise HTTPException(403, "Use an operator-owned run")
        try:
            buf = bytearray()
            async for chunk in request.stream():
                if len(buf) + len(chunk) > 1_000_000:
                    raise ValueError("Frame exceeds budget")
                buf.extend(chunk)
            data = json.loads(buf)
            job_key = str(data["job"])
            if job_key not in workers:
                raise ValueError("Wrong job")
            worker = workers[job_key]
            result = worker.step(
                data["index"],
                base64.b64decode(data["image"], validate=True),
                data["seed"],
                data["command"],
            )
            if data.get("receipt") is True:
                result["checkpoint"] = worker.checkpoint(data["seed"])
            return result
        except (KeyError, TypeError, ValueError, OSError) as exc:
            raise HTTPException(
                400, "Invalid frame, selection, command, job or order"
            ) from exc

    return api


if __name__ == "__main__":
    from sentinel.core.ledger import Ledger

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("journal", type=Path)
    parser.add_argument("--jobs", type=Path,
                        default=Path(os.environ.get("SENTINEL_JOBS", "inspection/cube/jobs.json")))
    args = parser.parse_args()
    token = os.environ.get("HARNESS_CUBE_TOKEN", "")
    if not os.environ.get("HARNESS_OPERATOR_TOKENS") and (len(token) < 32 or not token.isascii()):
        parser.error(
            "Set HARNESS_CUBE_TOKEN to a private ASCII token of at least 32 characters"
        )
    registry = JobRegistry.load(args.jobs)
    ledger = Ledger(args.journal)
    workers = {}
    for job in registry.jobs():
        workers[job.key] = Worker(Path(job.data_dir), args.journal, job)
    runner = CubeRuns(args.journal, workers)
    cloud_speech = None
    if os.environ.get("HARNESS_SARVAM_CALL_LIMIT"):
        cloud_speech = SarvamSpeech(os.environ.get("SARVAM_API_KEY", ""),
                                    int(os.environ["HARNESS_SARVAM_CALL_LIMIT"]))
    uvicorn.run(
        app(workers, registry, token, runner, ledger, cloud_speech, configured_planner(args.journal)), host="127.0.0.1", port=8913
    )

