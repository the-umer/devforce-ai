"""OpenAI, through the Responses API. Optional: used only when a MODEL_* setting names it."""

from __future__ import annotations

import json
from typing import Any

import openai

from agents.llm.base import ModelReply, ProviderError, RunInfo, ToolCall, ToolSpec, Usage


class OpenAIProvider:
    name = "openai"

    def __init__(self, api_key: str) -> None:
        self._client = openai.OpenAI(api_key=api_key, max_retries=4, timeout=1200)

    def complete(
        self, *, model: str, system: str, transcript: list[dict[str, Any]], tools: list[ToolSpec],
        max_output_tokens: int, effort: str, info: RunInfo,
    ) -> ModelReply:  # fmt: skip
        items = [item for message in transcript for item in self._items(message)]
        try:
            response = self._client.responses.create(
                model=model,
                instructions=system,
                input=items,  # type: ignore[arg-type]
                tools=[
                    {"type": "function", "name": t.name, "description": t.description,
                     "parameters": t.input_schema, "strict": False}
                    for t in tools
                ],
                max_output_tokens=max_output_tokens,
                store=False,
                include=["reasoning.encrypted_content"],
            )  # fmt: skip
        except (
            openai.AuthenticationError,
            openai.PermissionDeniedError,
            openai.BadRequestError,
            openai.NotFoundError,
        ) as error:
            raise ProviderError(f"OpenAI rejected the request: {error}", retryable=False) from error
        except openai.OpenAIError as error:
            raise ProviderError(f"OpenAI is not answering: {error}", retryable=True) from error

        calls: list[ToolCall] = []
        refusal = ""
        for item in response.output:
            if item.type == "function_call":
                try:
                    calls.append(ToolCall(item.call_id, item.name, json.loads(item.arguments)))
                except json.JSONDecodeError:
                    calls.append(ToolCall(item.call_id, item.name, {"INVALID_JSON": item.arguments}))
            elif item.type == "message":
                refusal += "".join(p.refusal for p in item.content if p.type == "refusal")
        if response.status == "incomplete":
            stop, calls = "truncated", []
        elif refusal:
            stop, calls = "refused", []
        else:
            stop = "tools" if calls else "done"
        usage = response.usage
        cached = usage.input_tokens_details.cached_tokens if usage else 0
        return ModelReply(
            provider=self.name,
            model=model,
            text=response.output_text,
            tool_calls=calls,
            raw=[item.model_dump(mode="json", exclude_none=True) for item in response.output],
            usage=Usage(usage.input_tokens - cached, usage.output_tokens, cached) if usage else Usage(),
            stop=stop,
            stop_detail=refusal,
        )

    def _items(self, message: dict[str, Any]) -> list[dict[str, Any]]:
        if message["role"] == "user":
            return [{"role": "user", "content": message["text"]}]
        if message["role"] == "tool_results":
            return [
                {"type": "function_call_output", "call_id": r["id"],
                 "output": f"ERROR: {r['content']}" if r["is_error"] else r["content"]}
                for r in message["results"]
            ]  # fmt: skip
        if message["provider"] == self.name:
            return message["raw"]
        items: list[dict[str, Any]] = (
            [{"role": "assistant", "content": message["text"]}] if message["text"] else []
        )
        items += [
            {
                "type": "function_call",
                "call_id": c["id"],
                "name": c["name"],
                "arguments": json.dumps(c["input"]),
            }
            for c in message["tool_calls"]
        ]
        return items
