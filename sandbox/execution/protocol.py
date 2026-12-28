"""What the worker and the sandbox runner say to each other."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class ExecSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    argv: list[str]
    cwd: str = "."
    profile: Literal["python", "node"] = "python"
    timeout_seconds: int = Field(default=120, ge=1, le=600)
    env: dict[str, str] = Field(default_factory=dict)
    collect: list[str] = Field(default_factory=list, max_length=20)
    python_deps: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    node_deps: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    node_dir: str = "."


class ExecResult(BaseModel):
    exit_code: int | None
    stdout: str = ""
    stderr: str = ""
    timed_out: bool = False
    out_of_memory: bool = False
    duration_ms: int = 0
    collected_tar_b64: str = ""

    @property
    def ok(self) -> bool:
        return self.exit_code == 0 and not self.timed_out


class InstallSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ecosystem: Literal["python", "node"]
    timeout_seconds: int = Field(default=600, ge=10, le=900)


class InstallResult(BaseModel):
    ok: bool
    deps_id: str | None = None
    output: str = ""
    lockfile: str | None = None
    cached: bool = False


class AuditSpec(BaseModel):
    """Checks declared dependencies against the public advisory database."""

    model_config = ConfigDict(extra="forbid")

    ecosystem: Literal["python", "node"]


class ImageSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dockerfile: str = "Dockerfile"
    context: str = "."
    port: int = Field(default=8000, ge=1, le=65535)
    health_path: str = Field(default="/health", pattern=r"^/[A-Za-z0-9_\-./]*$")
    env: dict[str, str] = Field(default_factory=dict)
    with_postgres: bool = False
    startup_seconds: int = Field(default=60, ge=5, le=180)


class ImageResult(BaseModel):
    built: bool
    healthy: bool = False
    status_code: int | None = None
    output: str = ""
