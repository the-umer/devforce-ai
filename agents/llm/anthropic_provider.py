"""Claude, through the official SDK."""

from __future__ import annotations

from typing import Any

import anthropic

from agents.llm.base import ModelReply, ProviderError, RunInfo, ToolCall, ToolSpec, Usage

_STOPS = {
    "end_turn": "done",
    "stop_sequence": "done",
    "tool_use": "tools",
    "max_tokens": "truncated",
    "model_context_window_exceeded": "truncated",
    "refusal": "refused",
    "schema_enforcement_failed": "invalid",
}


class AnthropicProvider:
    name = "anthropic"

    def __init__(self, api_key: str) -> None:
        self._client = anthropic.Anthropic(api_key=api_key, max_retries=4)

    def complete(
        self, *, model: str, system: str, transcript: list[dict[str, Any]], tools: list[ToolSpec],
        max_output_tokens: int, effort: str, info: RunInfo,
    ) -> ModelReply:  # fmt: skip
        try:
            with self._client.beta.messages.stream(
                model=model,
                max_tokens=max_output_tokens,
                system=[{"type": "text", "text": system}],
                messages=[self._message(m) for m in transcript],  # type: ignore[misc]
                tools=[
                    {"name": t.name, "description": t.description, "input_schema": t.input_schema}
                    for t in tools
                ],  # type: ignore[misc]
                thinking={"type": "adaptive"},
                output_config={"effort": effort},  # type: ignore[typeddict-item]
                cache_control={"type": "ephemeral"},
                # If a safety classifier declines, another model answers the same request.
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
            ) as stream:
                message = stream.get_final_message()
        except (anthropic.AuthenticationError, anthropic.PermissionDeniedError) as error:
            raise ProviderError(
                f"Anthropic rejected the API key: {error.message}", retryable=False
            ) from error
        except (anthropic.BadRequestError, anthropic.NotFoundError) as error:
            raise ProviderError(
                f"Anthropic rejected the request: {error.message}", retryable=False
            ) from error
        except anthropic.APIError as error:
            raise ProviderError(f"Anthropic is not answering: {error}", retryable=True) from error
        except ValueError as error:  # tool input that is not valid JSON
            raise ProviderError(f"the reply could not be read: {error}", retryable=True) from error

        stop = _STOPS.get(message.stop_reason or "", "invalid")
        blocks = message.content
        calls = (
            [ToolCall(b.id, b.name, b.input) for b in blocks if b.type == "tool_use"]
            if stop == "tools"
            else []
        )
        detail = ""
        if stop == "refused" and message.stop_details:
            detail = str(getattr(message.stop_details, "explanation", "") or "")
        usage = message.usage
        return ModelReply(
            provider=self.name,
            model=message.model,
            text="\n".join(b.text for b in blocks if b.type == "text"),
            tool_calls=calls,
            raw=[b.model_dump(mode="json", exclude_none=True) for b in blocks],
            usage=Usage(
                usage.input_tokens,
                usage.output_tokens,
                usage.cache_read_input_tokens or 0,
                usage.cache_creation_input_tokens or 0,
            ),
            stop=stop,
            stop_detail=detail,
        )

    def _message(self, message: dict[str, Any]) -> dict[str, Any]:
        if message["role"] == "user":
            return {"role": "user", "content": message["text"]}
        if message["role"] == "tool_results":
            return {
                "role": "user",
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": r["id"],
                        "content": r["content"],
                        "is_error": r["is_error"],
                    }
                    for r in message["results"]
                ],
            }
        if message["provider"] == self.name:
            return {"role": "assistant", "content": message["raw"]}
        content: list[dict[str, Any]] = [{"type": "text", "text": message["text"]}] if message["text"] else []
        content += [{"type": "tool_use", **call} for call in message["tool_calls"]]
        return {"role": "assistant", "content": content}
