"""The free models at build.nvidia.com, through NVIDIA's OpenAI-compatible chat API."""

from __future__ import annotations

import threading
import time
from typing import Any

import httpx2
import openai

from agents.llm.base import ModelReply, ProviderError, RunInfo, ToolCall, ToolSpec, Usage
from agents.llm.openrouter_provider import STOPS, OpenRouterProvider, arguments
from monitoring.logging import get_logger

log = get_logger("nvidia")
URL = "https://integrate.api.nvidia.com/v1"
# NVIDIA retires models at short notice. Then the first of these that still runs answers instead.
_SUBSTITUTES = ("nvidia/nemotron-3-ultra-550b-a55b", "nvidia/nemotron-3.5-lightning-30b-a3b")
_GLM_EFFORT = {"low": "low", "medium": "high", "high": "high"}  # everything above: max


class _Retired(Exception):
    pass


class _Pace:
    """Spreads the requests of all agents, because NVIDIA counts them together: about 40 a minute."""

    def __init__(self, interval: float) -> None:
        self._interval = interval
        self._next = 0.0
        self._lock = threading.Lock()

    def before(self, _request: httpx2.Request) -> None:
        with self._lock:
            start = max(time.monotonic(), self._next)
            self._next = start + self._interval
        time.sleep(max(0.0, start - time.monotonic()))

    def after(self, response: httpx2.Response) -> None:
        if response.status_code == 429:  # everyone waits, or the limit never clears
            with self._lock:
                self._next = max(self._next, time.monotonic() + 10 * self._interval)


class NvidiaProvider(OpenRouterProvider):
    name = "nvidia"

    def __init__(self, api_key: str, url: str = URL, interval: float = 2.0) -> None:
        super().__init__(api_key, url)
        pace = _Pace(interval)
        hooks: dict[str, Any] = {"request": [pace.before], "response": [pace.after]}
        self._client = self._client.with_options(http_client=openai.DefaultHttpxClient(event_hooks=hooks))
        self._retired: set[str] = set()

    def complete(self, *, model: str, info: RunInfo, **request: Any) -> ModelReply:
        for candidate in dict.fromkeys((model, *_SUBSTITUTES)):
            if candidate in self._retired:
                continue
            try:
                return self._ask(model=candidate, **request)
            except _Retired:
                self._retired.add(candidate)
                log.warning("model_retired", model=candidate)
        self._retired.clear()
        raise ProviderError(
            f"NVIDIA no longer offers {model} or the models that could replace it. Choose another one with tool calling "
            "at https://build.nvidia.com/models and set the MODEL_ lines in .env.",
            retryable=False,
        )

    def _ask(
        self, *, model: str, system: str, transcript: list[dict[str, Any]], tools: list[ToolSpec],
        max_output_tokens: int, effort: str,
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
            if error.status_code in (404, 410):
                raise _Retired from error
            retryable = error.status_code in (408, 409, 429) or error.status_code >= 500
            if error.status_code == 429:
                raise ProviderError(
                    "NVIDIA's free limit on requests is reached for now (429).", retryable=True, busy=True
                ) from error
            says = "is not answering" if retryable else "rejected the request"
            raise ProviderError(
                f"NVIDIA {says}: {error.status_code} {error.message}", retryable=retryable
            ) from error
        except (openai.OpenAIError, httpx2.HTTPError, ValueError) as error:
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
