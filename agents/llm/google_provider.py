"""Gemini, through the official Google Gen AI SDK. Used when a MODEL_* setting names it, or when its key is the only one."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
from google import genai
from google.genai import errors, types

from agents.llm.base import ModelReply, ProviderError, RunInfo, ToolCall, ToolSpec, Usage

_EFFORT = {"low": types.ThinkingLevel.LOW, "medium": types.ThinkingLevel.MEDIUM}  # everything above: HIGH
_REFUSED = {"SAFETY", "RECITATION", "BLOCKLIST", "PROHIBITED_CONTENT", "SPII", "MODEL_ARMOR"}
# Google's documented value for calls in the history that another provider's model made.
_FOREIGN_CALL = b"skip_thought_signature_validator"
# Gemini may leave out call ids. Ours start with this, and are not sent back.
_OWN_ID = "devforce-"
# The JSON Schema keywords Gemini documents. The tool gateway checks every input in full anyway.
_KEYWORDS = {
    "$defs", "$ref", "type", "format", "title", "description", "enum", "items", "prefixItems", "minItems", "maxItems",
    "minimum", "maximum", "anyOf", "oneOf", "properties", "additionalProperties", "required",
}  # fmt: skip


class GoogleProvider:
    name = "google"

    def __init__(self, api_key: str, *, attempts: int = 5) -> None:
        self._client = genai.Client(
            api_key=api_key,
            vertexai=False,
            http_options=types.HttpOptions(
                timeout=1_200_000,  # milliseconds
                # The waits add up to a minute, because the free tier limits requests per minute.
                retry_options=types.HttpRetryOptions(attempts=attempts, initial_delay=4, max_delay=60),
            ),
        )

    def complete(
        self, *, model: str, system: str, transcript: list[dict[str, Any]], tools: list[ToolSpec],
        max_output_tokens: int, effort: str, info: RunInfo,
    ) -> ModelReply:  # fmt: skip
        declarations = [
            types.FunctionDeclaration(
                name=t.name, description=t.description, parameters_json_schema=_schema(t.input_schema)
            )
            for t in tools
        ]
        try:
            response = self._client.models.generate_content(
                model=model,
                contents=self._contents(transcript),  # type: ignore[arg-type]
                config=types.GenerateContentConfig(
                    system_instruction=system,
                    tools=[types.Tool(function_declarations=declarations)],
                    automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
                    max_output_tokens=max_output_tokens,
                    thinking_config=types.ThinkingConfig(
                        thinking_level=_EFFORT.get(effort, types.ThinkingLevel.HIGH)
                    ),
                ),
            )
        except errors.APIError as error:
            if limit := _daily_limit(error):
                raise ProviderError(
                    f"Google's daily limit for {model} is used up ({limit} requests a day). It starts again at midnight "
                    "Pacific time. To go on sooner, turn on billing for your key at https://aistudio.google.com, or run "
                    "./devforce key openrouter and ./devforce start. Then press Resume: finished work is kept.",
                    retryable=False,
                ) from error
            retryable = error.code in (408, 429) or error.code >= 500
            says = "is not answering" if retryable else "rejected the request"
            raise ProviderError(
                f"Google {says}: {error.code} {error.message}", retryable=retryable, busy=error.code == 429
            ) from error
        except (httpx.HTTPError, errors.UnknownApiResponseError) as error:
            raise ProviderError(f"Google is not answering: {error}", retryable=True) from error

        candidate = response.candidates[0] if response.candidates else None
        parts = (candidate.content.parts if candidate and candidate.content else None) or []
        reason = candidate.finish_reason.value if candidate and candidate.finish_reason else ""
        blocked = response.prompt_feedback.block_reason if response.prompt_feedback else None
        calls = [
            ToolCall(call.id or f"{_OWN_ID}{uuid.uuid4().hex}", call.name or "", call.args or {})
            for part in parts
            if (call := part.function_call)
        ]
        text = "".join(part.text for part in parts if part.text and not part.thought)
        if blocked or reason in _REFUSED:
            stop = "refused"
        elif reason == "MAX_TOKENS":
            stop = "truncated"
        elif reason != "STOP" or not parts:
            stop = "invalid"
        else:
            stop = "tools" if calls else "done" if text else "invalid"
        usage = response.usage_metadata or types.GenerateContentResponseUsageMetadata()
        cached = usage.cached_content_token_count or 0
        return ModelReply(
            provider=self.name,
            model=model,
            text=text,
            tool_calls=calls if stop == "tools" else [],
            # Thought signatures are inside the parts and must go back exactly as they came.
            raw=[part.model_dump(mode="json", exclude_none=True) for part in parts],
            usage=Usage(
                (usage.prompt_token_count or 0) - cached,
                (usage.candidates_token_count or 0) + (usage.thoughts_token_count or 0),
                cached,
            ),
            stop=stop,
            stop_detail="" if stop in ("tools", "done") else (blocked.value if blocked else reason),
        )

    def _contents(self, transcript: list[dict[str, Any]]) -> list[types.Content]:
        contents = []
        names: dict[str, str] = {}
        for message in transcript:
            if message["role"] == "user":
                contents.append(types.Content(role="user", parts=[types.Part(text=message["text"])]))
            elif message["role"] == "tool_results":
                contents.append(
                    types.Content(role="user", parts=[_result(r, names[r["id"]]) for r in message["results"]])
                )
            else:
                names |= {call["id"]: call["name"] for call in message["tool_calls"]}
                own = message["provider"] == self.name
                parts = (
                    [types.Part.model_validate(part) for part in message["raw"]] if own else _foreign(message)
                )
                contents.append(types.Content(role="model", parts=parts))
        return contents


def _daily_limit(error: errors.APIError) -> str:
    """The number of requests a day if that is the limit that was reached, for which waiting a minute is useless."""
    body = error.details if isinstance(error.details, dict) else {}
    for detail in body.get("error", {}).get("details") or []:
        for violation in detail.get("violations") or []:
            if "PerDay" in str(violation.get("quotaId")):
                return str(violation.get("quotaValue") or "0")
    return ""


def _result(result: dict[str, Any], name: str) -> types.Part:
    return types.Part(
        function_response=types.FunctionResponse(
            id=None if result["id"].startswith(_OWN_ID) else result["id"],
            name=name,
            response={"error" if result["is_error"] else "output": result["content"]},
        )
    )


def _foreign(message: dict[str, Any]) -> list[types.Part]:
    parts = [types.Part(text=message["text"])] if message["text"] else []
    for index, call in enumerate(message["tool_calls"]):
        parts.append(
            types.Part(
                function_call=types.FunctionCall(id=call["id"], name=call["name"], args=call["input"]),
                thought_signature=_FOREIGN_CALL if index == 0 else None,
            )
        )
    return parts


def _schema(schema: Any) -> Any:
    """The same schema with only the keywords Gemini knows."""
    if isinstance(schema, list):
        return [_schema(item) for item in schema]
    if not isinstance(schema, dict):
        return schema
    if "const" in schema:
        schema = {**schema, "enum": [schema["const"]]}
    result = {}
    for key, value in schema.items():
        if key in ("properties", "$defs"):
            result[key] = {name: _schema(inner) for name, inner in value.items()}
        elif key in ("enum", "required"):
            result[key] = value
        elif key in _KEYWORDS:
            result[key] = _schema(value)
    return result
