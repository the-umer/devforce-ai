"""The provider-independent model interface.

A transcript is a list of neutral messages. It is append-only: earlier entries are
never edited, because some models reject a conversation whose history has changed.

    {"role": "user", "text": str}
    {"role": "model", "provider": str, "raw": [...], "text": str, "tool_calls": [{id, name, input}]}
    {"role": "tool_results", "results": [{id, content, is_error}]}
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol


class ProviderError(RuntimeError):
    """The provider could not answer. `retryable` says whether trying again later makes sense.

    `busy` means that it answers, but only allows so many requests: waiting long enough will help.
    """

    def __init__(self, message: str, *, retryable: bool, busy: bool = False) -> None:
        super().__init__(message)
        self.retryable = retryable
        self.busy = busy


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    input_schema: dict[str, Any]


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    input: Any


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    # The exact charge, from providers that report it. Otherwise the price list is used.
    cost_usd: float | None = None


@dataclass
class ModelReply:
    provider: str
    model: str
    text: str
    tool_calls: list[ToolCall]
    raw: list[Any]
    usage: Usage
    # done | tools | truncated | refused | invalid
    stop: str
    stop_detail: str = ""


@dataclass(frozen=True)
class RunInfo:
    """Which run a request belongs to. Real providers ignore it; the scripted one is keyed by it."""

    agent_key: str = ""
    purpose: str = ""
    task_key: str = ""
    attempt: int = 1
    step: int = 0
    context: dict[str, Any] = field(default_factory=dict)


class LLMProvider(Protocol):
    name: str

    def complete(
        self, *, model: str, system: str, transcript: list[dict[str, Any]], tools: list[ToolSpec],
        max_output_tokens: int, effort: str, info: RunInfo,
    ) -> ModelReply: ...  # fmt: skip


def model_message(reply: ModelReply) -> dict[str, Any]:
    return {
        "role": "model",
        "provider": reply.provider,
        "raw": reply.raw,
        "text": reply.text,
        "tool_calls": [{"id": c.id, "name": c.name, "input": c.input} for c in reply.tool_calls],
        "stop": reply.stop,
        "stop_detail": reply.stop_detail,
    }
