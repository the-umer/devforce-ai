"""Used by the worker to run things in the sandbox."""

from __future__ import annotations

import base64
import io
import os
import tarfile
from pathlib import Path

import httpx
from pydantic import BaseModel

from backend.config import get_settings
from sandbox.execution.protocol import (
    AuditSpec,
    ExecResult,
    ExecSpec,
    ImageResult,
    ImageSpec,
    InstallResult,
    InstallSpec,
)

_SKIP_DIRS = {
    ".git",
    "node_modules",
    ".next",
    "__pycache__",
    ".venv",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
}


class SandboxUnavailable(RuntimeError):
    """The sandbox could not run the request at all. Never the same thing as a failing command."""


class SandboxRejected(ValueError):
    """The sandbox refused the request because of a policy."""


def pack(root: Path) -> bytes:
    """Regular files only: links are left out, so none can point outside the working copy."""
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as archive:
        for folder, dirs, files in os.walk(root, followlinks=False):
            dirs[:] = sorted(d for d in dirs if d not in _SKIP_DIRS and not Path(folder, d).is_symlink())
            for name in [*dirs, *sorted(files)]:
                path = Path(folder, name)
                if path.is_symlink() or not (path.is_dir() or path.is_file()):
                    continue
                info = archive.gettarinfo(str(path), arcname=str(path.relative_to(root)))
                info.uid = info.gid = 10001
                info.uname = info.gname = ""
                if info.isfile():
                    with path.open("rb") as handle:
                        archive.addfile(info, handle)
                else:
                    archive.addfile(info)
    return buffer.getvalue()


def unpack(tar_b64: str) -> dict[str, bytes]:
    if not tar_b64:
        return {}
    found: dict[str, bytes] = {}
    with tarfile.open(fileobj=io.BytesIO(base64.b64decode(tar_b64))) as archive:
        for member in archive.getmembers():
            if member.isfile() and (handle := archive.extractfile(member)):
                found[member.name.removeprefix("./")] = handle.read()
    return found


class SandboxClient:
    def __init__(self, url: str | None = None, token: str | None = None) -> None:
        settings = get_settings()
        self._client = httpx.Client(
            base_url=url or settings.runner_url,
            headers={"Authorization": f"Bearer {token or settings.runner_token.get_secret_value()}"},
            timeout=httpx.Timeout(1200, connect=10),
            trust_env=False,
        )

    def _post[R: BaseModel](self, path: str, spec: BaseModel, tar: bytes, result: type[R]) -> R:
        try:
            response = self._client.post(path, content=tar, headers={"X-Spec": spec.model_dump_json()})
        except httpx.HTTPError as error:
            raise SandboxUnavailable(f"the sandbox runner did not answer: {error}") from error
        if response.status_code in (400, 413, 422):
            raise SandboxRejected(response.json().get("detail", response.text))
        if response.status_code != 200:
            raise SandboxUnavailable(f"sandbox runner error {response.status_code}: {response.text[:500]}")
        return result.model_validate_json(response.content)

    def execute(self, spec: ExecSpec, root: Path) -> ExecResult:
        return self._post("/exec", spec, pack(root), ExecResult)

    def install(self, spec: InstallSpec, folder: Path) -> InstallResult:
        return self._post("/install", spec, self._manifests(folder), InstallResult)

    def audit(self, spec: AuditSpec, folder: Path) -> ExecResult:
        return self._post("/audit", spec, self._manifests(folder), ExecResult)

    def image(self, spec: ImageSpec, root: Path) -> ImageResult:
        return self._post("/image", spec, pack(root), ImageResult)

    @staticmethod
    def _manifests(folder: Path) -> bytes:
        buffer = io.BytesIO()
        with tarfile.open(fileobj=buffer, mode="w") as archive:
            for name in ("requirements.txt", "package.json", "package-lock.json"):
                path = folder / name
                if path.is_file() and not path.is_symlink():
                    archive.add(path, arcname=name)
        return buffer.getvalue()
