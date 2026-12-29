"""The free models at build.nvidia.com, through NVIDIA's OpenAI-compatible chat API."""

from __future__ import annotations

from typing import Any

import httpx
import openai

from agents.llm.base import ModelReply, ProviderError, RunInfo, ToolCall, ToolSpec, Usage
from agents.llm.openrouter_provider import STOPS, OpenRouterProvider, arguments

URL = "https://integrate.api.nvidia.com/v1"
_GLM_EFFORT = {"low": "low", "medium": "high", "high": "high"}  # everything above: max


class NvidiaProvider(OpenRouterProvider):
    name = "nvidia"

    def __init__(self, api_key: str, url: str = URL) -> None:
        super().__init__(api_key, url)
        self._client = self._client.with_options(max_retries=6)  # the limit is per minute

    def complete(
        self, *, model: str, system: str, transcript: list[dict[str, Any]], tools: list[ToolSpec],
        max_output_tokens: int, effort: str, info: RunInfo,
    ) -> ModelReply:  # fmt: skip
        messages = [{"role": "system", "content": system}]
        messages += [item for message in transcript for item in self._messages(message)]
        text = thoughts = reason = ""
        parts: dict[int, dict[str, str]] = {}
        usage = Usage()
        try:
            # In pieces, because a gateway gives up on a long answer that stays silent.
            stream = self._client.chat.completions.create(  # type: ignore[call-overload]
                model=model,
                messages=messages,
                tools=[
                    {"type": "function",
                     "function": {"name": t.name, "description": t.description, "parameters": t.input_schema}}
                    for t in tools
                ],
                max_tokens=max_output_tokens,
                stream=True,
                stream_options={"include_usage": True},
                # Each model has its own settings and may refuse others.
                extra_body={"reasoning_effort": _GLM_EFFORT.get(effort, "max")} if "/glm-" in model else None,
            )  # fmt: skip
            for chunk in stream:
                if chunk.usage:
                    usage = Usage(chunk.usage.prompt_tokens, chunk.usage.completion_tokens)
                if not chunk.choices:
                    continue
                choice = chunk.choices[0]
                reason = choice.finish_reason or reason
                text += choice.delta.content or ""
                thoughts += (choice.delta.model_extra or {}).get("reasoning_content") or ""
                for piece in choice.delta.tool_calls or []:
                    part = parts.setdefault(piece.index, {"id": "", "name": "", "arguments": ""})
                    part["id"] = piece.id or part["id"]
                    if piece.function:
                        part["name"] = piece.function.name or part["name"]
                        part["arguments"] += piece.function.arguments or ""
        except openai.APIStatusError as error:
            retryable = error.status_code in (408, 409, 429) or error.status_code >= 500
            says = "is not answering" if retryable else "rejected the request"
            raise ProviderError(
                f"NVIDIA {says}: {error.status_code} {error.message}", retryable=retryable
            ) from error
        except (openai.OpenAIError, httpx.HTTPError, ValueError) as error:
            raise ProviderError(f"NVIDIA is not answering: {error}", retryable=True) from error

        calls = [ToolCall(p["id"], p["name"], arguments(p["arguments"])) for _, p in sorted(parts.items())]
        stop = STOPS.get(reason, "invalid")
        if stop in ("done", "tools"):
            stop = "tools" if calls else "done" if text else "invalid"
        raw: dict[str, Any] = {"role": "assistant", "content": text}
        if thoughts:
            raw["reasoning_content"] = thoughts
        if calls:
            raw["tool_calls"] = [
                {"id": p["id"], "type": "function", "function": {"name": p["name"], "arguments": p["arguments"]}}
                for _, p in sorted(parts.items())
            ]  # fmt: skip
        return ModelReply(
            provider=self.name,
            model=model,
            text=text,
            tool_calls=calls if stop == "tools" else [],
            raw=[raw],
            usage=usage,
            stop=stop,
        )
