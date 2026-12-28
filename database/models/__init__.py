"""The 22 Phase 1 tables. Phase 2 and 3 tables live in integrations/models.py."""

from database.models.base import Base
from database.models.people import Agent, AgentPermission, AgentProfile, User
from database.models.projects import (
    AgentMessage,
    GithubRepository,
    Project,
    ProjectMilestone,
    ProjectRequirement,
    Task,
    TaskAssignment,
    TaskDependency,
)
from database.models.records import (
    AgentExecutionLog,
    AgentMemory,
    ApprovalDecision,
    ApprovalRequest,
    AuditLog,
    CodeReviewReport,
    Notification,
    ProjectMemory,
    TestReport,
    ToolExecutionRecord,
)

__all__ = [
    "Agent",
    "AgentExecutionLog",
    "AgentMemory",
    "AgentMessage",
    "AgentPermission",
    "AgentProfile",
    "ApprovalDecision",
    "ApprovalRequest",
    "AuditLog",
    "Base",
    "CodeReviewReport",
    "GithubRepository",
    "Notification",
    "Project",
    "ProjectMemory",
    "ProjectMilestone",
    "ProjectRequirement",
    "Task",
    "TaskAssignment",
    "TaskDependency",
    "TestReport",
    "ToolExecutionRecord",
    "User",
]
