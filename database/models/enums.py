"""Closed vocabularies shared by the database, the agents and the API."""

from enum import StrEnum


class AgentKey(StrEnum):
    MANAGER = "manager"
    REQUIREMENT_ANALYST = "requirement_analyst"
    ARCHITECT = "architect"
    BACKEND_DEVELOPER = "backend_developer"
    FRONTEND_DEVELOPER = "frontend_developer"
    DATABASE_ENGINEER = "database_engineer"
    CODE_REVIEWER = "code_reviewer"
    QA_ENGINEER = "qa_engineer"
    DEBUGGER = "debugger"
    SECURITY_ENGINEER = "security_engineer"
    DEVOPS_ENGINEER = "devops_engineer"
    DOCUMENTATION_ENGINEER = "documentation_engineer"


class WorkflowType(StrEnum):
    NEW_APP = "new_app"
    MODIFY_REPO = "modify_repo"
    DEBUG = "debug"


class ProjectStatus(StrEnum):
    PLANNING = "planning"
    AWAITING_APPROVAL = "awaiting_approval"
    IN_PROGRESS = "in_progress"
    PAUSED = "paused"
    AWAITING_SIGNOFF = "awaiting_signoff"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


PROJECT_CLOSED = {ProjectStatus.COMPLETED, ProjectStatus.FAILED, ProjectStatus.CANCELLED}


class TaskStatus(StrEnum):
    """The eight board columns."""

    BACKLOG = "backlog"
    PENDING = "pending"
    ASSIGNED = "assigned"
    IN_PROGRESS = "in_progress"
    UNDER_REVIEW = "under_review"
    TESTING = "testing"
    BLOCKED = "blocked"
    COMPLETED = "completed"


class TaskOutcome(StrEnum):
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


class TaskPhase(StrEnum):
    PLANNING = "planning"
    IMPLEMENTATION = "implementation"
    QUALITY = "quality"


class MessageType(StrEnum):
    TASK_ASSIGNMENT = "TASK_ASSIGNMENT"
    TASK_ACCEPTED = "TASK_ACCEPTED"
    PROGRESS_UPDATE = "PROGRESS_UPDATE"
    TASK_COMPLETED = "TASK_COMPLETED"
    TASK_FAILED = "TASK_FAILED"
    REVIEW_REQUEST = "REVIEW_REQUEST"
    REVIEW_FEEDBACK = "REVIEW_FEEDBACK"
    CLARIFICATION_REQUIRED = "CLARIFICATION_REQUIRED"
    HUMAN_APPROVAL_REQUIRED = "HUMAN_APPROVAL_REQUIRED"
    ESCALATION = "ESCALATION"
    TASK_REASSIGNMENT = "TASK_REASSIGNMENT"


class Priority(StrEnum):
    LOW = "low"
    NORMAL = "normal"
    HIGH = "high"
    CRITICAL = "critical"


PRIORITY_ORDER = {Priority.CRITICAL: 0, Priority.HIGH: 1, Priority.NORMAL: 2, Priority.LOW: 3}


class ApprovalKind(StrEnum):
    PLAN = "plan"
    ACTION = "action"
    CLARIFICATION = "clarification"
    ESCALATION = "escalation"
    BUDGET = "budget"
    SIGNOFF = "signoff"


class ApprovalStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    CHANGES_REQUESTED = "changes_requested"
    WITHDRAWN = "withdrawn"


class TestState(StrEnum):
    """Tests are only ever reported as passed when a runner's report file says so."""

    __test__ = False

    NOT_EXECUTED = "not_executed"
    PASSED = "passed"
    FAILED = "failed"
    BLOCKED = "blocked"
