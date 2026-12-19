"""Exercise a running developer stack using generated credentials and synthetic inputs."""
from http.client import HTTPConnection, HTTPException
import os
import json
from pathlib import Path
import time
from uuid import uuid4

from spikes.cvat import inventory


def api(path, expected=200, *, token=None, key=None, body=None):
    conn = HTTPConnection("127.0.0.1", 8000, timeout=8)
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if key:
        headers["Idempotency-Key"] = key
    try:
        if body is None:
            conn.request("GET", "/v1/" + path, headers=headers)
        else:
            conn.request("POST", "/v1/" + path, json.dumps(body), headers)
        response = conn.getresponse()
        if response.status != expected:
            raise RuntimeError(f"expected {expected}, got {response.status}")
        return json.loads(response.read(65536))
    finally:
        conn.close()


def smoke():
    entries = os.getenv("HARNESS_TOKENS", "")
    if not entries:
        entries = next(line.split("=", 1)[1] for line in Path(".env").read_text().splitlines()
                       if line.startswith("HARNESS_TOKENS="))
    token = entries.split(",")[0].split(":", 1)[1]  # first user's token, loopback smoke only
    deadline = time.monotonic() + 240
    while True:
        try:
            api("health")
            cvat = inventory()
            break
        except (OSError, HTTPException, ValueError, RuntimeError):
            if time.monotonic() >= deadline:
                raise RuntimeError("local stack did not become ready") from None
            time.sleep(3)
    if cvat["version"] != "2.42.0":
        raise RuntimeError("version drift")
    payload = json.loads(Path("tests/sequence.json").read_text())
    key = uuid4().hex
    api("runs", 401, body=payload, key=key)
    first = api("runs", body=payload, key=key, token=token)
    replay = api("runs", body=payload, key=key, token=token)
    saved = api("runs/" + first["id"], token=token)
    if first != replay or first != saved or first["writeback"] or first["window_count"] != 27:
        raise RuntimeError("plan persistence or replay failed")
    api("runs", 409, body={**payload, "frame_count": 2999}, key=key, token=token)
    print(json.dumps({"plan_replay": "passed", "sandbox": cvat}))


if __name__ == "__main__":
    smoke()
