"""Replays a written scenario instead of calling a model.

It exists so that the orchestration, tools, sandbox and gates can be tested for real
without an API key. Every record it produces says provider "scripted", the dashboard
labels such projects, and the evaluation refuses to count them as benchmark results.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from agents.llm.base import ModelReply, ProviderError, RunInfo, ToolCall, ToolSpec, Usage


class ScriptedProvider:
    """A scenario maps "agent/purpose/task_key/attempt" (with * wildcards) to a list of steps.

    Each step is a list of tool calls: [{tool: write_file, input: {...}}, ...].
    """

    name = "scripted"

    def __init__(self, scenario: Path | dict[str, Any]) -> None:
        self.root = scenario.parent if isinstance(scenario, Path) else Path()
        data = yaml.safe_load(scenario.read_text()) if isinstance(scenario, Path) else scenario
        self._runs: list[tuple[list[str], list[Any]]] = [
            (entry["when"].split("/"), entry["steps"]) for entry in data["runs"]
        ]

    def complete(
        self, *, model: str, system: str, transcript: list[dict[str, Any]], tools: list[ToolSpec],
        max_output_tokens: int, effort: str, info: RunInfo,
    ) -> ModelReply:  # fmt: skip
        key = [info.agent_key, info.purpose, info.task_key or "-", str(info.attempt)]
        steps = next(
            (s for pattern, s in self._runs if all(p in ("*", k) for p, k in zip(pattern, key, strict=True))),
            None,
        )
        if steps is None:
            raise ProviderError(f"the scenario has no entry for {'/'.join(key)}", retryable=False)
        if info.step >= len(steps):
            raise ProviderError(
                f"the scenario for {'/'.join(key)} has only {len(steps)} steps", retryable=False
            )
        offered = {t.name for t in tools}
        calls = []
        for index, call in enumerate(steps[info.step]):
            if call["tool"] not in offered:
                raise ProviderError(
                    f"{info.agent_key} was not offered the tool {call['tool']}", retryable=False
                )
            calls.append(
                ToolCall(f"call_{info.step}_{index}", call["tool"], self._load(call.get("input", {})))
            )
        return ModelReply(self.name, "scripted", "", calls, [], Usage(), "tools" if calls else "done")

    def _load(self, value: Any) -> Any:
        """{$file: path} is replaced by that file's content, so scenarios can keep code in real files."""
        if isinstance(value, dict):
            if set(value) == {"$file"}:
                return (self.root / value["$file"]).read_text()
            return {k: self._load(v) for k, v in value.items()}
        return [self._load(v) for v in value] if isinstance(value, list) else value
