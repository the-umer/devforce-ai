"""The sandbox runner service: the only process that can talk to Docker."""

from __future__ import annotations

import hmac
import os
import threading
from collections.abc import Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, ValidationError

from sandbox.execution import docker_engine as engine
from sandbox.execution.protocol import AuditSpec, ExecSpec, ImageSpec, InstallSpec
from sandbox.policies.limits import MAX_UPLOAD_BYTES

TOKEN = os.environ.get("RUNNER_TOKEN", "")
_slots = threading.BoundedSemaphore(int(os.environ.get("RUNNER_MAX_CONTAINERS", "4")))


@asynccontextmanager
async def lifespan(_: FastAPI):
    if not TOKEN:
        raise RuntimeError("RUNNER_TOKEN is not set")
    await run_in_threadpool(engine.remove_expired)
    yield


app = FastAPI(
    title="DevForce sandbox runner", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None
)


async def _handle[S: BaseModel, R: BaseModel](
    request: Request, spec_type: type[S], work: Callable[[S, bytes], R], token: str, spec_json: str
) -> R:
    if not hmac.compare_digest(token.encode(), f"Bearer {TOKEN}".encode()):
        raise HTTPException(401, "unknown caller")
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_UPLOAD_BYTES:
            raise HTTPException(413, "the project is too large for the sandbox")
    try:
        spec = spec_type.model_validate_json(spec_json)
    except ValidationError as error:
        raise HTTPException(422, str(error)) from None

    def limited() -> R:
        with _slots:
            return work(spec, bytes(body))

    try:
        return await run_in_threadpool(limited)
    except ValueError as error:
        raise HTTPException(400, str(error)) from None
    except engine.SandboxError as error:
        raise HTTPException(503, str(error)) from None


@app.get("/health")
def health() -> dict[str, str]:
    if engine.docker("version", "--format", "{{.Server.Version}}").returncode != 0:
        raise HTTPException(503, "Docker is not reachable")
    if engine.docker("image", "inspect", engine.IMAGE).returncode != 0:
        raise HTTPException(503, f"image {engine.IMAGE} is not built")
    return {"status": "ok"}


@app.post("/exec")
async def exec_(request: Request, x_spec: str = Header(), authorization: str = Header(default="")):
    return await _handle(request, ExecSpec, engine.execute, authorization, x_spec)


@app.post("/install")
async def install(request: Request, x_spec: str = Header(), authorization: str = Header(default="")):
    return await _handle(request, InstallSpec, engine.install, authorization, x_spec)


@app.post("/audit")
async def audit(request: Request, x_spec: str = Header(), authorization: str = Header(default="")):
    return await _handle(request, AuditSpec, engine.audit, authorization, x_spec)


@app.post("/image")
async def image(request: Request, x_spec: str = Header(), authorization: str = Header(default="")):
    return await _handle(request, ImageSpec, engine.build_and_check_image, authorization, x_spec)
