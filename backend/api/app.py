from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI
from sqlalchemy import text

from agents.seed import seed_agents
from backend.api import auth, overview, projects, work
from database.session import get_engine, session_scope
from monitoring.logging import configure_logging


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    configure_logging()
    with session_scope() as session:
        seed_agents(session)
    yield


app = FastAPI(
    title="DevForce AI",
    version="1.0.0",
    lifespan=lifespan,
    docs_url="/api/docs",
    openapi_url="/api/openapi.json",
    redoc_url=None,
)
api = APIRouter(prefix="/api/v1")
for module in (auth, projects, work, overview):
    api.include_router(module.router)
app.include_router(api)


@app.get("/health")
def health() -> dict[str, str]:
    with get_engine().connect() as connection:
        connection.execute(text("SELECT 1"))
    return {"status": "ok"}
