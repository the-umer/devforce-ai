"""Runs one agent until it submits its work, has to wait, or fails.

Each step is saved before the next begins, so a run can be continued by another
process: the saved rows are the transcript, and finished tool calls are not repeated.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from importlib import resources
from typing import Any, Literal

from pydantic import BaseModel, ValidationError
from sqlalchemy import func, select

from agents.definition import AgentDefinition
from agents.llm.base import ProviderError, RunInfo, ToolSpec, model_message
from agents.llm.pricing import UnknownPrice, estimate_cost, price_of
from agents.llm.registry import resolve
from backend.approvals.service import request_approval
from backend.config import get_settings
from database.models import AgentExecutionLog, AgentProfile, Project, Task
from database.models.base import utcnow
from database.models.enums import ApprovalKind, ProjectStatus, TaskOutcome
from database.session import session_scope
from memory.agent_memory.lessons import recent_lessons
from memory.global_memory import guidelines
from monitoring.logging import get_logger
from monitoring.tracing import tracer
from tools import gateway
from tools.base import ToolContext

log = get_logger("runtime")
SUBMIT = "submit_work"
MAX_DISCARDED = 3


@dataclass
class AgentRun:
    run_id: str
    definition: AgentDefinition
    purpose: str
    context: ToolContext
    message: str
    output: type[BaseModel]
    # Checks beyond the schema. Each problem goes back to the agent, which can correct it.
    validate: Callable[[Any], list[str]] = lambda payload: []
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class RunOutcome:
    kind: Literal["submitted", "waiting", "stopped", "failed"]
    payload: dict[str, Any] = field(default_factory=dict)
    approval_id: str = ""
    reason: str = ""


def run_agent(run: AgentRun) -> RunOutcome:
    _start(run)
    with tracer.start_as_current_span(
        "agent", attributes={"agent": run.definition.key, "purpose": run.purpose}
    ):
        while True:
            rows = _rows(run)
            if stop := _stop_requested(run):
                return RunOutcome("stopped", reason=stop)
            last = rows[-1]
            if last.kind == "tool_results" and last.message.get("submitted") is not None:
                return RunOutcome("submitted", payload=last.message["submitted"])
            if last.kind == "model" and last.message["tool_calls"]:
                outcome = _use_tools(run, last)
            else:
                outcome = _ask_model(run, rows)
            if outcome:
                return outcome


# --- Transcript -----------------------------------------------------------------


def _start(run: AgentRun) -> None:
    with session_scope() as session:
        if session.scalar(
            select(AgentExecutionLog.id).where(AgentExecutionLog.run_id == run.run_id).limit(1)
        ):
            return
        names = gateway.allowed_tools(run.definition.key)
        message = {
            "role": "user",
            "text": run.message,
            "system": _system_prompt(session, run),
            "tools": names,
        }
        session.add(_row(run, 0, "user", message))


def _system_prompt(session, run: AgentRun) -> str:
    """Fixed for the whole run: some models reject a conversation whose system prompt changed."""
    owner, key = run.context.owner_id, run.definition.key
    parts = [
        resources.files("agents").joinpath("shared_rules.md").read_text(encoding="utf-8"),
        run.definition.instructions,
        guidelines(),
    ]
    if lessons := recent_lessons(session, owner, key):
        parts.append("# Lessons from your earlier tasks\n" + "\n".join(f"- {lesson}" for lesson in lessons))
    from database.models import Agent

    profile = session.scalar(
        select(AgentProfile)
        .join(Agent, Agent.id == AgentProfile.agent_id)
        .where(Agent.key == key, AgentProfile.owner_id == owner)
    )
    if profile:
        style = f" Style: {profile.personality}" if profile.personality else ""
        parts.append(f"# Your identity\nYour name on this team is {profile.display_name}.{style}")
    return "\n\n".join(parts)


def _row(run: AgentRun, seq: int, kind: str, message: dict[str, Any], **extra: Any) -> AgentExecutionLog:
    return AgentExecutionLog(
        project_id=run.context.project_id, task_id=run.context.task_id, agent_key=run.definition.key, run_id=run.run_id,
        seq=seq, kind=kind, message=message, **extra,
    )  # fmt: skip


def _rows(run: AgentRun) -> list[AgentExecutionLog]:
    with session_scope() as session:
        return list(
            session.scalars(
                select(AgentExecutionLog)
                .where(AgentExecutionLog.run_id == run.run_id)
                .order_by(AgentExecutionLog.seq)
            )
        )


def _append(run: AgentRun, kind: str, message: dict[str, Any], **extra: Any) -> None:
    with session_scope() as session:
        last = session.scalar(
            select(func.max(AgentExecutionLog.seq)).where(AgentExecutionLog.run_id == run.run_id)
        )
        session.add(_row(run, (last or 0) + 1, kind, message, **extra))


def _stop_requested(run: AgentRun) -> str:
    with session_scope() as session:
        project = session.get_one(Project, run.context.project_id)
        if project.status == ProjectStatus.CANCELLED:
            return "cancelled"
        if project.status == ProjectStatus.PAUSED:
            return "paused"
        if run.context.task_id:
            task = session.get_one(Task, run.context.task_id)
            if task.outcome == TaskOutcome.CANCELLED:
                return "cancelled"
            if task.paused:
                return "paused"
    return ""


# --- Model step -------------------------------------------------------------------


def _ask_model(run: AgentRun, rows: list[AgentExecutionLog]) -> RunOutcome | None:
    settings = get_settings()
    steps = sum(1 for r in rows if r.kind == "model")
    discarded = sum(1 for r in rows if r.kind == "discarded")
    if steps >= settings.agent_max_steps:
        return RunOutcome("failed", reason=f"no result after {steps} steps")
    if discarded >= MAX_DISCARDED:
        return RunOutcome(
            "failed",
            reason=f"the model gave no usable answer: {rows[-2].message.get('stop_detail') or rows[-2].message.get('stop')}",
        )

    try:
        provider, model, reference = resolve(run.definition.model_kind)
        price = price_of(reference)
    except UnknownPrice as error:
        raise ProviderError(str(error), retryable=False) from error
    if waiting := _check_budget(run, settings.model_max_output_tokens * price["output"] / 1_000_000):
        return waiting

    first = rows[0].message
    specs = [
        ToolSpec(name, gateway.TOOLS[name].description, gateway.TOOLS[name].input.model_json_schema())
        for name in first["tools"]
    ]
    specs.append(
        ToolSpec(
            SUBMIT,
            "Hand in your finished work with an accurate report. This ends your run.",
            run.output.model_json_schema(),
        )
    )
    transcript = [r.message for r in rows if r.kind != "discarded"]
    info = RunInfo(
        run.definition.key, run.purpose, run.context.task_key, run.context.attempt, steps, run.extra
    )
    started = time.monotonic()
    with tracer.start_as_current_span("model", attributes={"model": reference}) as span:
        reply = provider.complete(
            model=model, system=first["system"], transcript=transcript, tools=specs,
            max_output_tokens=settings.model_max_output_tokens, effort=settings.model_effort, info=info,
        )  # fmt: skip
        span.set_attribute("tokens.output", reply.usage.output_tokens)
    served_by = f"{provider.name}:{reply.model}"
    try:
        cost = estimate_cost(served_by, reply.usage)
    except UnknownPrice:
        cost = estimate_cost(reference, reply.usage)
    usage = {
        "provider": provider.name, "model": reply.model, "input_tokens": reply.usage.input_tokens,
        "output_tokens": reply.usage.output_tokens, "cache_read_tokens": reply.usage.cache_read_tokens,
        "cache_write_tokens": reply.usage.cache_write_tokens, "cost_usd": cost,
        "duration_ms": int((time.monotonic() - started) * 1000),
    }  # fmt: skip
    log.info("model", agent=run.definition.key, task=run.context.task_key, stop=reply.stop, **usage)

    if reply.stop in ("truncated", "refused", "invalid"):
        # An incomplete reply may end inside a tool call, so it is recorded but never replayed or run.
        _append(run, "discarded", model_message(reply), **usage)
        hint = {
            "truncated": "Your last reply was too long and was cut off, so nothing in it was carried out. Work in smaller steps.",
            "refused": "Your last reply was withheld by a safety filter. Continue with the task in a different way.",
            "invalid": "Your last reply could not be read. Please try again.",
        }[reply.stop]
        _append(run, "user", {"role": "user", "text": hint})
        return None
    _append(run, "model", model_message(reply), **usage)
    if not reply.tool_calls:
        _append(
            run,
            "user",
            {
                "role": "user",
                "text": f"Nobody can see that text. Use your tools, and call {SUBMIT} when you are finished.",
            },
        )
    return None


def spent(session, project_id) -> float:
    return float(
        session.scalar(
            select(func.coalesce(func.sum(AgentExecutionLog.cost_usd), 0)).where(
                AgentExecutionLog.project_id == project_id
            )
        )
    )


def _check_budget(run: AgentRun, largest_reply: float) -> RunOutcome | None:
    """Stops before the limit: the next reply must fit in what is left."""
    with session_scope() as session:
        project = session.get_one(Project, run.context.project_id)
        task = session.get(Task, run.context.task_id) if run.context.task_id else None
        used = spent(session, project.id)
        if used + largest_reply <= project.budget_usd:
            return None
        proposal = round(
            project.budget_usd + max(get_settings().project_budget_usd, project.budget_usd * 0.5), 2
        )
        request = request_approval(
            session, project, task, kind=ApprovalKind.BUDGET, requested_by="manager",
            title=f"Raise the spending limit from ${project.budget_usd:.2f} to ${proposal:.2f}",
            explanation=f"The project has used about ${used:.2f}. The next model reply could pass the limit, so work has stopped.",
            action={"budget_usd": project.budget_usd, "new_budget_usd": proposal},
        )  # fmt: skip
        return RunOutcome("waiting", approval_id=str(request.id))


# --- Tool step ----------------------------------------------------------------------


def _use_tools(run: AgentRun, last: AgentExecutionLog) -> RunOutcome | None:
    results: list[dict[str, Any]] = []
    submitted: dict[str, Any] | None = None
    calls = last.message["tool_calls"]
    for index, call in enumerate(calls):
        if stop := _stop_requested(run):
            return RunOutcome("stopped", reason=stop)
        if call["name"] == SUBMIT:
            if len(calls) > 1:
                content, error = (
                    f"Call {SUBMIT} on its own, after you have seen the results of your other calls.",
                    True,
                )
            else:
                submitted, problem = _read_submission(run, call["input"])
                content, error = problem or "Received. Independent checks will now run.", bool(problem)
        else:
            outcome = gateway.execute(
                run.context, call["name"], call["input"], f"{run.run_id}:{last.seq}:{index}"
            )
            if isinstance(outcome, gateway.Waiting):
                return RunOutcome("waiting", approval_id=outcome.approval_id)
            content, error = outcome.content, outcome.is_error
        results.append({"id": call["id"], "content": content, "is_error": error})
    message: dict[str, Any] = {"role": "tool_results", "results": results}
    if submitted is not None:
        message |= {"submitted": submitted, "at": utcnow().isoformat()}
    _append(run, "tool_results", message)
    return None


def _read_submission(run: AgentRun, payload: Any) -> tuple[dict[str, Any] | None, str]:
    try:
        parsed = run.output.model_validate(payload)
    except ValidationError as error:
        problems = "\n".join(f"- {'.'.join(map(str, e['loc']))}: {e['msg']}" for e in error.errors()[:20])
        return None, f"Not accepted. The report does not have the required form:\n{problems}"
    if problems := run.validate(parsed):
        return None, "Not accepted:\n" + "\n".join(f"- {p}" for p in problems[:30])
    return parsed.model_dump(mode="json"), ""
