"""Single-job, single-process concurrency gate for disposable cloud qualification."""
import hashlib
import json
import os
import re
from http.client import HTTPConnection
from threading import Lock

from fastapi import FastAPI, Request
from fastapi.responses import Response
from starlette.concurrency import run_in_threadpool

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
lock = Lock()
fenced = False
LIMIT = 1024 * 1024


def upstream(method, path, headers, body=None):
    conn = HTTPConnection("cvat-server", 8080, timeout=8)
    try:
        conn.request(method, path, body=body, headers=headers)
        response = conn.getresponse()
        data = response.read(LIMIT + 1)
        if len(data) > LIMIT:
            raise ValueError("response exceeds fixture budget")
        return response.status, data
    finally:
        conn.close()


def patch(job, action, guarded, revision, headers, body):
    global fenced
    path = f"/api/jobs/{job}/annotations"
    status, user = upstream("GET", "/api/users/self", headers)
    if status != 200:
        return Response(status_code=403)
    allowed = os.environ["REVIEW_USER_ID" if guarded else "EDITOR_USER_ID"]
    if str(json.loads(user)["id"]) != allowed:
        return Response(status_code=403)
    with lock:
        if fenced:
            return Response(status_code=503)
        if guarded:
            status, data = upstream("GET", path, headers)
            if status != 200:
                return Response(status_code=status)
            canonical = json.dumps(json.loads(data), sort_keys=True, separators=(",", ":"), allow_nan=False)
            if hashlib.sha256(canonical.encode()).hexdigest() != revision:
                return Response(status_code=412)
        try:
            status, data = upstream("PATCH", path + "?action=" + action, headers, body)
        except Exception:
            fenced = True
            raise
        if status >= 500:
            fenced = True
        return Response(data, status_code=status, media_type="application/json")


@app.patch("/api/{route}/jobs/{job}/annotations")
async def guarded_patch(route: str, job: int, request: Request):
    guarded = route == "review"
    if route not in ("review", "editor") or str(job) != os.environ["REVIEW_JOB_ID"]:
        return Response(status_code=404)
    action = request.query_params.get("action")
    if action not in (("create", "delete") if guarded else ("update",)):
        return Response(status_code=400)
    revision = request.headers.get("x-review-revision", "")
    if guarded and not re.fullmatch("[0-9a-f]{64}", revision):
        return Response(status_code=428)
    headers = {name: request.headers[name] for name in
               ("authorization", "cookie", "x-csrftoken", "origin", "referer", "host") if name in request.headers}
    headers["Content-Type"] = "application/json"
    body = await request.body()
    if len(body) > LIMIT:
        return Response(status_code=413)
    return await run_in_threadpool(patch, job, action, guarded, revision, headers, body)

@app.get("/api/editor/jobs/{job}/annotations")
async def read_job(job: int, request: Request):
    if str(job) != os.environ["REVIEW_JOB_ID"]:
        return Response(status_code=404)
    headers = {k: request.headers[k] for k in ("authorization", "cookie", "host") if k in request.headers}
    status, data = await run_in_threadpool(upstream, "GET", f"/api/jobs/{job}/annotations", headers)
    return Response(data, status_code=status, media_type="application/json")
