import os
import secrets
from uuid import UUID

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from harness.contracts import Request
from harness.planning import load_profile, plan
from harness.store import Conflict, Store, Unavailable

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)


def authenticated(authorization: str = Header(default="")):
    token = os.getenv("HARNESS_TOKEN", "")
    if len(token) < 32 or not secrets.compare_digest(
        authorization.encode(), f"Bearer {token}".encode()
    ):
        raise HTTPException(401, "unauthorized")


@app.exception_handler(RequestValidationError)
async def invalid_request(request, exc):
    return JSONResponse({"detail": "invalid_request"}, status_code=422)


@app.exception_handler(Unavailable)
async def unavailable(request, exc):
    return JSONResponse({"detail": "store_unavailable"}, status_code=503)


@app.get("/v1/health")
def health(store: Store = Depends(Store)):
    if not store.ready():
        raise Unavailable
    load_profile()
    return {"status": "ready", "capability": "planning_only"}


@app.post("/v1/runs", dependencies=[Depends(authenticated)])
def create(
    request: Request,
    idempotency_key: str = Header(pattern=r"^[A-Za-z0-9_-]{1,80}$"),
    store: Store = Depends(Store),
):
    profile = load_profile()
    try:
        return store.create(idempotency_key, plan(profile, request))
    except Conflict:
        raise HTTPException(409, "key_reused_for_different_inputs") from None
    except ValueError:
        raise HTTPException(422, "unsupported_input") from None


@app.get("/v1/runs/{run_id}", dependencies=[Depends(authenticated)])
def status(run_id: UUID, store: Store = Depends(Store)):
    record = store.get(load_profile(), run_id)
    if record is None:
        raise HTTPException(404, "unknown_run")
    return record
