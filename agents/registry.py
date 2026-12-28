"""All twelve agents, and the paths each may write."""

from __future__ import annotations

from importlib import import_module

import pathspec

from agents.definition import AgentDefinition
from database.models.enums import AgentKey, WorkflowType

AGENTS: dict[AgentKey, AgentDefinition] = {
    key: import_module(f"agents.{key.value}").AGENT for key in AgentKey
}

# Never writable by any agent, whatever a task or a permission says.
PROTECTED = pathspec.GitIgnoreSpec.from_lines([".git", ".git/**", "**/.git", "**/.git/**", ".env", "**/.env"])
# In an existing repository, these belong to the DevOps Engineer alone.
_DEVOPS_ONLY = pathspec.GitIgnoreSpec.from_lines([".github/**", "deploy/**"])


def matches(patterns: list[str] | tuple[str, ...], path: str) -> bool:
    return pathspec.GitIgnoreSpec.from_lines(patterns).match_file(path)


def agent_may_write(agent: str, workflow: str, path: str) -> bool:
    definition = AGENTS[AgentKey(agent)]
    if PROTECTED.match_file(path):
        return False
    if matches(definition.write_paths, path):
        return True
    if definition.any_source_path_in_existing_repo and workflow != WorkflowType.NEW_APP:
        return not _DEVOPS_ONLY.match_file(path)
    return False
