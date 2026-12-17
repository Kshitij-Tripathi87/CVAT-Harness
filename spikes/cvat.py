"""GET-only inventory against the local sandbox. Never follow redirects."""
import argparse
from http.client import HTTPConnection, HTTPException
import json
import os
import re

from harness.contracts import digest


def read(path, token=None):
    connection = HTTPConnection("127.0.0.1", 8080, timeout=10)
    headers = {"Accept": "application/vnd.cvat+json"}
    if token:
        headers["Authorization"] = f"Token {token}"
    try:
        connection.request("GET", "/api/" + path, headers=headers)
        response = connection.getresponse()
        if response.status != 200:
            raise ValueError("unexpected CVAT status")
        limit = 16 * 1024 * 1024
        body = response.read(limit + 1)
        if len(body) > limit:
            raise ValueError("response too large")
        value = json.loads(body)
        if not isinstance(value, dict):
            raise ValueError("expected JSON object")
        return value
    finally:
        connection.close()


def inventory(task_id=None):
    version = read("server/about").get("version")
    if not isinstance(version, str) or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version):
        raise ValueError("missing or unsupported CVAT version")
    result = {"version": version, "task_read": False, "writeback_tested": False}
    if task_id is None:
        return result
    token = os.getenv("CVAT_READ_TOKEN")
    if not token or task_id < 1:
        raise ValueError("missing sandbox credentials or invalid task")
    prefix = f"tasks/{task_id}"
    task = read(prefix, token)
    meta = read(prefix + "/data/meta", token)
    annotations = read(prefix + "/annotations/", token)
    if task["id"] != task_id or task["size"] != meta["size"]:
        raise ValueError("inconsistent task metadata")
    counts = {}
    for kind in ("tags", "shapes", "tracks"):
        if not isinstance(annotations[kind], list):
            raise ValueError("unsupported annotations")
        counts[kind] = len(annotations[kind])
    result.update(
        task_read=True, size=meta["size"], start_frame=meta["start_frame"],
        stop_frame=meta["stop_frame"], counts=counts,
        annotation_snapshot_sha256=digest(annotations), metadata_sha256=digest(meta),
    )
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--task", type=int)
    args = parser.parse_args()
    try:
        print(json.dumps(inventory(args.task)))
    except (OSError, HTTPException, ValueError, KeyError, TypeError):
        print(json.dumps({"status": "blocked", "reason": "sandbox_read_failed"}))
        raise SystemExit(2)
