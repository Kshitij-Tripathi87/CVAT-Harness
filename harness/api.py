import hashlib
import os
from dataclasses import dataclass
from uuid import UUID

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from harness.contracts import Request
from harness.planning import load_profile, plan
from harness.store import Conflict, Store, Unavailable

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)


@dataclass(frozen=True)
class Identity:
    user_id: str


def _token_digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _tokens() -> dict[str, str]:
    """sha256(token) -> user_id, from HARNESS_TOKENS ("user:token,user:token").

    Only digests are compared, so the configured tokens never leave the env.
    The legacy single HARNESS_TOKEN is gone: every caller is an individual.
    """
    out: dict[str, str] = {}
    for entry in filter(None, (e.strip() for e in os.getenv("HARNESS_TOKENS", "").split(","))):
        user, _, token = entry.partition(":")
        if not user or len(token) < 32:
            continue
        out[_token_digest(token)] = user
    return out


def authenticated(authorization: str = Header(default="")) -> Identity:
    tokens = _tokens()
    scheme, _, presented = authorization.partition(" ")
    user_id = tokens.get(_token_digest(presented)) if scheme == "Bearer" and presented else None
    if user_id is None:
        raise HTTPException(401, "unauthorized")
    return Identity(user_id)


def authorized(identity: Identity, profile) -> None:
    """Task-level authorization: this user may use this organization's project.

    A user is bound to exactly one organization by the configuration; the
    project scope inside it comes from the profile, never from the request.
    """
    if identity.user_id != profile.user_id:
        raise HTTPException(403, "forbidden")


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


@app.post("/v1/runs")
def create(
    request: Request,
    idempotency_key: str = Header(pattern=r"^[A-Za-z0-9_-]{1,80}$"),
    identity: Identity = Depends(authenticated),
    store: Store = Depends(Store),
):
    profile = load_profile()
    authorized(identity, profile)
    try:
        return store.create(idempotency_key, plan(profile, request))
    except Conflict:
        raise HTTPException(409, "key_reused_for_different_inputs") from None
    except ValueError:
        raise HTTPException(422, "unsupported_input") from None


@app.get("/v1/runs/{run_id}")
def status(run_id: UUID, identity: Identity = Depends(authenticated), store: Store = Depends(Store)):
    authorized(identity, load_profile())
    record = store.get(load_profile(), run_id)
    if record is None:
        raise HTTPException(404, "unknown_run")
    return record
