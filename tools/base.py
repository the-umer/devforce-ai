from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict

from agents.registry import agent_may_write, matches
from sandbox.execution.client import SandboxClient


class ToolInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Denied(Exception):
    """A rule forbids this call. The reason goes back to the agent."""


class ApprovalRequired(Exception):
    """The owner has to agree first."""

    def __init__(self, title: str, explanation: str, fingerprint: str = "") -> None:
        super().__init__(title)
        self.title = title
        self.explanation = explanation
        # Anything besides the arguments that must not change between approval and execution.
        self.fingerprint = fingerprint


@dataclass
class ToolContext:
    """Everything a tool may know. Built by the platform for one agent run."""

    owner_id: uuid.UUID
    project_id: uuid.UUID
    task_id: uuid.UUID | None
    task_key: str
    attempt: int
    agent_key: str
    workflow: str
    root: Path
    base_commit: str
    write_paths: list[str]
    sandbox: SandboxClient

    def may_write(self, path: str) -> bool:
        return agent_may_write(self.agent_key, self.workflow, path)

    def in_task_scope(self, path: str) -> bool:
        return matches(self.write_paths, path)


@dataclass
class ToolResult:
    content: str
    ok: bool = True


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    input: type[ToolInput]
    run: Callable[[ToolContext, Any], ToolResult]
    # Raises Denied or ApprovalRequired.
    check: Callable[[ToolContext, Any], None] = lambda context, args: None


MAX_RESULT_CHARS = 30_000


def clip(text: str, limit: int = MAX_RESULT_CHARS) -> str:
    if len(text) <= limit:
        return text
    return f"{text[: limit // 2]}\n[... {len(text) - limit} characters left out ...]\n{text[-limit // 2 :]}"


def untrusted(source: str, text: str) -> str:
    """Marks text that came from files or programs, so that it is not mistaken for instructions."""
    safe = text.replace("</untrusted>", "<\\/untrusted>")
    return f'<untrusted source="{source.replace(chr(34), chr(39))}">\n{safe}\n</untrusted>'
