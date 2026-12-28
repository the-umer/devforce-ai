from __future__ import annotations

from dataclasses import dataclass, field
from functools import cached_property
from importlib import resources

from pydantic import BaseModel

from agents.llm.registry import ModelKind
from database.models.enums import AgentKey


@dataclass(frozen=True)
class AgentDefinition:
    key: AgentKey
    role: str
    description: str
    output: type[BaseModel]
    model_kind: ModelKind
    tools: tuple[str, ...]
    # Path patterns (gitignore style) this agent may ever write. A task narrows them further.
    write_paths: tuple[str, ...] = ()
    # In an existing repository the layout is not ours, so developers may be given any source path.
    any_source_path_in_existing_repo: bool = False
    skills: tuple[str, ...] = field(default=())

    @cached_property
    def instructions(self) -> str:
        return (
            resources.files(f"agents.{self.key.value}")
            .joinpath("instructions.md")
            .read_text(encoding="utf-8")
        )
