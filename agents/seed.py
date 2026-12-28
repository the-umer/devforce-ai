"""Keeps the agents table in line with the code. Safe to run at every start."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from agents.registry import AGENTS
from database.models import Agent, AgentPermission


def seed_agents(session: Session) -> None:
    for key, definition in AGENTS.items():
        words = {"role": definition.role, "description": definition.description}
        session.execute(
            insert(Agent)
            .values(key=key.value, **words)
            .on_conflict_do_update(index_elements=["key"], set_=words)
        )
        agent_id = session.scalar(select(Agent.id).where(Agent.key == key.value))
        for tool in definition.tools:
            session.execute(
                insert(AgentPermission)
                .values(agent_id=agent_id, tool=tool, write_paths=list(definition.write_paths))
                .on_conflict_do_nothing(index_elements=["agent_id", "tool"])
            )
