"""OpenRouter: one key for the models of many companies, through its OpenAI-compatible chat API."""

from __future__ import annotations

import json
from functools import lru_cache
from typing import Any

import httpx
import openai

from agents.llm.base import ModelReply, ProviderError, RunInfo, ToolCall, ToolSpec, Usage

URL = "https://openrouter.ai/api/v1"
_STOPS = {"stop": "done", "tool_calls": "tools", "length": "truncated", "content_filter": "refused"}


class OpenRouterProvider:
    name = "openrouter"

    def __init__(self, api_key: str, url: str = URL) -> None:
        self._client = openai.OpenAI(api_key=api_key, base_url=url, max_retries=4, timeout=1200)

    def complete(
        self, *, model: str, system: str, transcript: list[dict[str, Any]], tools: list[ToolSpec],
        max_output_tokens: int, effort: str, info: RunInfo,
    ) -> ModelReply:  # fmt: skip
        extra: dict[str, Any] = {"reasoning": {"effort": effort}}
        if model.startswith("anthropic/"):  # the other companies cache without being asked
            extra["cache_control"] = {"type": "ephemeral"}
        messages = [{"role": "system", "content": system}]
        messages += [item for message in transcript for item in self._messages(message)]
        try:
            response = self._client.chat.completions.create(
                model=model,
                messages=messages,  # type: ignore[arg-type]
                tools=[
                    {"type": "function",
                     "function": {"name": t.name, "description": t.description, "parameters": t.input_schema}}
                    for t in tools
                ],
                max_tokens=max_output_tokens,
                extra_body=extra,
            )  # fmt: skip
        except openai.APIStatusError as error:
            raise _problem(error.status_code, error.message) from error
        except (openai.OpenAIError, json.JSONDecodeError) as error:
            raise ProviderError(f"OpenRouter is not answering: {error}", retryable=True) from error

        # A model that fails halfway is reported inside a successful response.
        choice = response.choices[0] if response.choices else None
        failure = (choice.model_extra or {}).get("error") if choice else None
        failure = failure or (response.model_extra or {}).get("error")
        if failure or choice is None:
            failure = failure or {}
            raise _problem(failure.get("code"), str(failure.get("message") or "empty response"))

        message = choice.message
        stop = _STOPS.get(choice.finish_reason, "invalid")
        calls = [
            ToolCall(call.id, call.function.name, _arguments(call.function.arguments))
            for call in message.tool_calls or []
            if call.type == "function"
        ]
        if stop in ("done", "tools"):
            stop = "tools" if calls else "done" if message.content else "invalid"
        usage = response.usage
        details = usage.prompt_tokens_details if usage else None
        read = (details.cached_tokens if details else 0) or 0
        written = getattr(details, "cache_write_tokens", 0) or 0
        return ModelReply(
            provider=self.name,
            model=model,
            text=message.content or "",
            tool_calls=calls if stop == "tools" else [],
            # The model's reasoning is part of this message and must go back exactly as it came.
            raw=[
                message.model_dump(
                    mode="json",
                    exclude_none=True,
                    include={"role", "content", "tool_calls", "reasoning_details"},
                )
            ],
            usage=Usage(
                usage.prompt_tokens - read - written, usage.completion_tokens, read, written,
                cost_usd=(usage.model_extra or {}).get("cost"),
            ) if usage else Usage(),
            stop=stop,
            stop_detail=message.refusal or "",
        )  # fmt: skip

    def _messages(self, message: dict[str, Any]) -> list[dict[str, Any]]:
        if message["role"] == "user":
            return [{"role": "user", "content": message["text"]}]
        if message["role"] == "tool_results":
            return [
                {"role": "tool", "tool_call_id": r["id"],
                 "content": f"ERROR: {r['content']}" if r["is_error"] else r["content"]}
                for r in message["results"]
            ]  # fmt: skip
        if message["provider"] == self.name:
            return message["raw"]
        turn: dict[str, Any] = {"role": "assistant", "content": message["text"] or None}
        if message["tool_calls"]:
            turn["tool_calls"] = [
                {"id": c["id"], "type": "function",
                 "function": {"name": c["name"], "arguments": json.dumps(c["input"])}}
                for c in message["tool_calls"]
            ]  # fmt: skip
        return [turn]


def _arguments(text: str) -> Any:
    try:
        return json.loads(text or "{}")
    except json.JSONDecodeError:
        return {"INVALID_JSON": text}


def _problem(code: Any, message: str) -> ProviderError:
    if code == 402:
        return ProviderError(
            f"Your OpenRouter credit is too low. Add some at https://openrouter.ai/credits. ({message})",
            retryable=False,
        )
    if code in (400, 401, 403, 404):
        return ProviderError(f"OpenRouter rejected the request: {code} {message}", retryable=False)
    return ProviderError(f"OpenRouter is not answering: {code} {message}", retryable=True)


@lru_cache
def list_prices(url: str = URL) -> dict[str, dict[str, float]]:
    """US dollars per million tokens for every model, from OpenRouter's public list. A failure is not remembered."""
    try:
        response = httpx.get(f"{url}/models", timeout=30)
        response.raise_for_status()
        models = response.json()["data"]
    except (httpx.HTTPError, ValueError, KeyError) as error:
        raise ProviderError(f"OpenRouter's price list cannot be read: {error}", retryable=True) from error
    names = {
        "prompt": "input",
        "completion": "output",
        "input_cache_read": "cache_read",
        "input_cache_write": "cache_write",
    }
    prices = {
        model["id"]: {
            ours: float(model["pricing"][theirs]) * 1_000_000
            for theirs, ours in names.items()
            if model["pricing"].get(theirs) is not None
        }
        for model in models
    }
    # Routers such as openrouter/auto have the price -1, because it depends on the model they pick.
    return {
        name: price
        for name, price in prices.items()
        if {"input", "output"} <= price.keys() and min(price.values()) >= 0
    }
