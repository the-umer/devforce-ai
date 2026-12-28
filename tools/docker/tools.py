from __future__ import annotations

from pydantic import Field

from sandbox.execution.client import SandboxRejected
from sandbox.execution.protocol import ImageSpec
from tools.base import Tool, ToolContext, ToolInput, ToolResult, clip, untrusted


class CheckDockerImage(ToolInput):
    dockerfile: str = "backend/Dockerfile"
    build_context: str = "backend"
    port: int = Field(default=8000, ge=1, le=65535)
    health_path: str = Field(default="/health", pattern=r"^/[A-Za-z0-9_\-./]*$")
    needs_postgres: bool = False
    environment: dict[str, str] = {}


def check_docker_image(context: ToolContext, args: CheckDockerImage) -> ToolResult:
    try:
        result = context.sandbox.image(
            ImageSpec(
                dockerfile=args.dockerfile, context=args.build_context, port=args.port, health_path=args.health_path,
                env=args.environment, with_postgres=args.needs_postgres,
            ),
            context.root,
        )  # fmt: skip
    except SandboxRejected as error:
        return ToolResult(f"Refused: {error}", ok=False)
    state = (
        "built and healthy"
        if result.healthy
        else "built, but the health check failed"
        if result.built
        else "build failed"
    )
    return ToolResult(
        f"{state} (status {result.status_code})\n{untrusted('build', clip(result.output))}", ok=result.healthy
    )


TOOLS = [
    Tool(
        "check_docker_image",
        "Build a Dockerfile, start the image without internet (with a PostgreSQL if needed) and call its health check. "
        "Nothing is published or deployed.",
        CheckDockerImage, check_docker_image,
    )
]  # fmt: skip
