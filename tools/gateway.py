"""The single door between agents and the outside. Every tool call passes these checks, in this order:

known tool, allowed for this agent, valid arguments, inside the task's scope, approved if needed.
Each call is recorded once under a unique key. Repeating a key returns the saved result.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

from pydantic import ValidationError
from sqlalchemy import select

from agents.registry import AGENTS
from backend.approvals.service import last_comment, latest_for_action, request_approval
from database.models import Agent, AgentPermission, Project, Task, ToolExecutionRecord
from database.models.enums import AgentKey, ApprovalKind, ApprovalStatus
from database.session import session_scope
from monitoring.events import emit
from monitoring.logging import get_logger
from monitoring.redaction import redact
from monitoring.tracing import tracer
from sandbox.execution.client import SandboxUnavailable
from tools import communication
from tools.base import ApprovalRequired, Denied, Tool, ToolContext, clip
from tools.docker import tools as docker_tools
from tools.filesystem import files
from tools.git import tools as git_tools
from tools.terminal import commands
from tools.testing import tools as testing_tools

log = get_logger("gateway")
TOOLS: dict[str, Tool] = {
    tool.name: tool
    for module in (files, commands, testing_tools, git_tools, docker_tools, communication)
    for tool in module.TOOLS
}


@dataclass(frozen=True)
class Outcome:
    content: str
    is_error: bool = False


@dataclass(frozen=True)
class Waiting:
    """The call needs the owner's decision before it can run."""

    approval_id: str


def allowed_tools(agent_key: str) -> list[str]:
    """Tools in the agent's definition that the owner has not switched off."""
    with session_scope() as session:
        switched_off = set(
            session.scalars(
                select(AgentPermission.tool)
                .join(Agent, Agent.id == AgentPermission.agent_id)
                .where(Agent.key == agent_key, ~AgentPermission.allowed)
            )
        )
    return [t for t in AGENTS[AgentKey(agent_key)].tools if t not in switched_off]


def execute(context: ToolContext, name: str, arguments: Any, key: str) -> Outcome | Waiting:
    with session_scope() as session:
        saved = session.scalar(select(ToolExecutionRecord).where(ToolExecutionRecord.idempotency_key == key))
        if saved:
            return Outcome(saved.result["content"], not saved.ok)

    started = time.monotonic()
    with tracer.start_as_current_span("tool", attributes={"tool.name": name, "agent": context.agent_key}):
        try:
            tool, parsed = _check(context, name, arguments)
        except Denied as error:
            return _record(context, name, arguments, key, "denied", False, f"Refused: {error}.", started)
        except ApprovalRequired as need:
            decision = _approval(context, name, arguments, need)
            if isinstance(decision, Waiting):
                return decision
            if decision is not None:
                return _record(context, name, arguments, key, "denied", False, decision.content, started)
            tool = TOOLS[name]
            parsed = tool.input.model_validate(arguments)
        try:
            result = tool.run(context, parsed)
            content, ok = result.content, result.ok
        except Denied as error:
            return _record(context, name, arguments, key, "denied", False, f"Refused: {error}.", started)
        except SandboxUnavailable:
            # Not the agent's fault and not a result. Let the worker try again later.
            raise
        except ApprovalRequired as need:
            content, ok = f"Refused: {need.title}. Request that change separately.", False
        except (OSError, UnicodeError) as error:
            content, ok = f"The tool failed: {type(error).__name__}: {error}", False
        return _record(context, name, arguments, key, "allowed", ok, content, started)


def _check(context: ToolContext, name: str, arguments: Any) -> tuple[Tool, Any]:
    tool = TOOLS.get(name)
    if tool is None:
        raise Denied(f"there is no tool called '{name}'")
    if name not in allowed_tools(context.agent_key):
        raise Denied(f"your role may not use '{name}'")
    try:
        parsed = tool.input.model_validate(arguments)
    except ValidationError as error:
        problems = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in error.errors()[:6])
        raise Denied(f"the arguments are not valid ({problems})") from None
    tool.check(context, parsed)
    return tool, parsed


def _approval(
    context: ToolContext, name: str, arguments: Any, need: ApprovalRequired
) -> Outcome | Waiting | None:
    """None means approved: go ahead with exactly this call."""
    action = {
        "tool": name,
        "arguments": arguments,
        "agent": context.agent_key,
        "file_state": need.fingerprint,
    }
    with session_scope() as session:
        found = latest_for_action(session, context.project_id, context.task_id, action)
        if found and found.status == ApprovalStatus.APPROVED:
            return None
        if found and found.status in (ApprovalStatus.REJECTED, ApprovalStatus.CHANGES_REQUESTED):
            comment = last_comment(session, found.id)
            return Outcome(f"The owner did not approve this. {comment}".strip(), True)
        project = session.get_one(Project, context.project_id)
        task = session.get(Task, context.task_id) if context.task_id else None
        request = request_approval(
            session, project, task, kind=ApprovalKind.ACTION, requested_by=context.agent_key,
            title=need.title, explanation=need.explanation, action=action,
        )  # fmt: skip
        return Waiting(str(request.id))


def _record(
    context: ToolContext,
    name: str,
    arguments: Any,
    key: str,
    decision: str,
    ok: bool,
    content: str,
    started: float,
) -> Outcome:
    content = redact(clip(content, 100_000)).replace("\0", "")
    duration = int((time.monotonic() - started) * 1000)
    with session_scope() as session:
        session.add(
            ToolExecutionRecord(
                idempotency_key=key, project_id=context.project_id, task_id=context.task_id, agent_key=context.agent_key,
                tool=name[:60], arguments=_storable(arguments), decision=decision, ok=ok, result={"content": content},
                duration_ms=duration,
            )
        )  # fmt: skip
        project = session.get_one(Project, context.project_id)
        emit(
            session, "tool.denied" if decision == "denied" else "tool.executed", actor=context.agent_key,
            summary=_summary(name, arguments, ok), project=project, task_id=context.task_id,
            data={"tool": name, "ok": ok, "duration_ms": duration},
        )  # fmt: skip
    log.info(
        "tool",
        tool=name,
        agent=context.agent_key,
        task=context.task_key,
        decision=decision,
        ok=ok,
        ms=duration,
    )
    return Outcome(content, not ok)


def _storable(arguments: Any) -> dict[str, Any]:
    if not isinstance(arguments, dict):
        return {"value": redact(str(arguments))[:2000]}
    return {
        k: redact(v)[:50_000].replace("\0", "") if isinstance(v, str) else v for k, v in arguments.items()
    }


def _summary(name: str, arguments: Any, ok: bool) -> str:
    detail = ""
    if isinstance(arguments, dict):
        if isinstance(arguments.get("argv"), list):
            detail = " ".join(map(str, arguments["argv"]))
        else:
            detail = str(arguments.get("path") or arguments.get("folder") or arguments.get("pattern") or "")
    return redact(f"{name} {detail}".strip()[:300]) + ("" if ok else " (not successful)")
