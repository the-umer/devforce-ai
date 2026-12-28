"""What the API returns."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict


class Out(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class UserOut(Out):
    id: uuid.UUID
    email: str
    display_name: str
    settings: dict[str, Any]


class ProjectOut(Out):
    id: uuid.UUID
    name: str
    request: str
    workflow: str
    status: str
    complexity: str | None
    error: str | None
    budget_usd: float
    created_at: datetime
    updated_at: datetime
    completed_at: datetime | None
    # Filled by the endpoint.
    tasks_total: int = 0
    tasks_completed: int = 0
    pending_approvals: int = 0
    cost_usd: float = 0
    scripted: bool = False


class MilestoneOut(Out):
    name: str
    reached_at: datetime | None


class RequirementOut(Out):
    key: str
    kind: str
    text: str
    acceptance_criteria: list[Any]


class ProjectDetail(ProjectOut):
    source: dict[str, Any]
    plan: dict[str, Any]
    final_report: dict[str, Any]
    require_plan_approval: bool
    max_parallel_tasks: int
    max_attempts: int
    milestones: list[MilestoneOut] = []
    requirements: list[RequirementOut] = []
    repository: str | None = None
    pull_request_url: str | None = None


class TaskOut(Out):
    id: uuid.UUID
    project_id: uuid.UUID
    project_name: str = ""
    key: str
    title: str
    phase: str
    agent_key: str
    active_agent: str | None
    priority: str
    status: str
    outcome: str | None
    paused: bool
    blocked_reason: str | None
    attempt: int
    max_attempts: int
    deadline: datetime | None
    requires_approval: bool
    latest_report: str | None
    dependencies: list[str] = []
    started_at: datetime | None
    completed_at: datetime | None
    created_at: datetime


class AssignmentOut(Out):
    agent_key: str
    assigned_by: str
    attempt: int
    outcome: str | None
    created_at: datetime
    ended_at: datetime | None


class TaskDetail(TaskOut):
    description: str
    required_inputs: list[Any]
    expected_outputs: list[Any]
    acceptance_criteria: list[Any]
    requirement_keys: list[Any]
    write_paths: list[Any]
    merged_commit: str | None
    completion_evidence: dict[str, Any]
    checks: dict[str, Any] = {}
    report: dict[str, Any] = {}
    assignments: list[AssignmentOut] = []
    cost_usd: float = 0


class ApprovalOut(Out):
    id: uuid.UUID
    project_id: uuid.UUID
    project_name: str = ""
    task_id: uuid.UUID | None
    kind: str
    requested_by: str
    title: str
    explanation: str
    action: dict[str, Any]
    action_hash: str
    status: str
    created_at: datetime
    decided_at: datetime | None = None
    comment: str = ""


class MessageOut(Out):
    id: uuid.UUID
    sender_agent_id: str
    receiver_agent_id: str
    project_id: uuid.UUID
    task_id: uuid.UUID | None
    message_type: str
    message_content: dict[str, Any]
    timestamp: datetime
    priority: str
    status: str


class ReviewOut(Out):
    id: uuid.UUID
    project_id: uuid.UUID
    task_id: uuid.UUID
    task_key: str = ""
    task_title: str = ""
    project_name: str = ""
    attempt: int
    reviewer: str
    kind: str
    decision: str
    summary: str
    findings: list[Any]
    created_at: datetime


class TestReportOut(Out):
    __test__ = False
    id: uuid.UUID
    project_id: uuid.UUID
    task_id: uuid.UUID | None
    task_key: str = ""
    project_name: str = ""
    attempt: int
    suite: str
    trigger: str
    state: str
    total: int
    passed: int
    failed: int
    skipped: int
    coverage_percent: float | None
    commit: str | None
    duration_ms: int
    created_at: datetime


class TestReportDetail(TestReportOut):
    cases: list[Any]
    output_tail: str


class EventOut(Out):
    id: int
    project_id: uuid.UUID | None
    task_id: uuid.UUID | None
    actor: str
    event: str
    summary: str
    data: dict[str, Any]
    created_at: datetime


class MemoryOut(Out):
    id: uuid.UUID
    kind: str
    key: str
    content: str
    source: str
    updated_at: datetime


class AgentOut(BaseModel):
    key: str
    role: str
    description: str
    display_name: str
    model: str
    tools: list[dict[str, Any]]
    write_paths: list[str]
    working_on: list[dict[str, Any]]
    completed_assignments: int
    average_seconds: float | None
    cost_usd: float
    lessons: list[str]


class NotificationOut(Out):
    id: uuid.UUID
    project_id: uuid.UUID | None
    event: str
    level: str
    title: str
    body: str
    created_at: datetime
    read_at: datetime | None


class Metrics(BaseModel):
    projects_total: int
    projects_active: int
    projects_completed: int
    tasks_failed: int
    pending_approvals: int
    active_agents: int
    completed_assignments: int
    average_task_seconds: float | None
    input_tokens: int
    output_tokens: int
    cost_usd: float
