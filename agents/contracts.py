"""Typed inputs and outputs of every agent."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator

from database.models.enums import AgentKey, Priority

Short = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=240)]
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=12000)]
RelPath = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid")


# --- Shared -----------------------------------------------------------------


class AcceptanceCriterion(Contract):
    id: Annotated[str, StringConstraints(pattern=r"^AC-\d+(\.\d+)?$")] = Field(
        description="For example AC-3 or AC-3.1"
    )
    text: Text
    check: Literal["command", "file_exists", "test", "judgement"] = Field(
        description="How this is verified: a command that must succeed, a file that must exist, "
        "a test whose name contains `target`, or the reviewer's judgement."
    )
    target: str = Field(
        default="",
        max_length=400,
        description="Command (space separated, no shell), path, or test name. Empty for judgement.",
    )

    @model_validator(mode="after")
    def _needs_target(self) -> AcceptanceCriterion:
        self.target = self.target.strip()
        if self.check != "judgement" and not self.target:
            raise ValueError(f"a '{self.check}' check needs a target")
        return self


class TaskAssignment(Contract):
    """What an agent receives. Built by the platform from the saved task, never by a model."""

    task_id: str
    task_key: str
    project_id: str
    project_name: str
    title: str
    description: str
    assigned_agent: AgentKey
    required_inputs: list[str] = []
    expected_outputs: list[str] = []
    dependencies: list[str] = []
    priority: Priority = Priority.NORMAL
    acceptance_criteria: list[AcceptanceCriterion] = []
    requirement_keys: list[str] = []
    write_paths: list[str] = []
    deadline: datetime | None = None
    status: str = "assigned"
    requires_approval: bool = False
    attempt: int = 1
    max_attempts: int = 3


# --- Manager ----------------------------------------------------------------


class ProjectIntake(Contract):
    summary: Text = Field(description="What the owner wants, in two or three sentences.")
    goals: list[Short] = Field(min_length=1, max_length=12)
    complexity: Literal["simple", "moderate", "complex"]
    needs_frontend: bool
    needs_database: bool
    risks: list[Short] = Field(default=[], max_length=10)
    essential_questions: list[Short] = Field(
        default=[],
        max_length=5,
        description="Only questions whose answer changes what gets built and that engineering judgement cannot settle.",
    )
    assumptions: list[Short] = Field(default=[], max_length=15)


class PlannedTask(Contract):
    key: Annotated[str, StringConstraints(pattern=r"^T-\d{1,3}$")]
    title: Short
    description: Text
    agent: Literal["backend_developer", "frontend_developer", "database_engineer"]
    depends_on: list[str] = []
    priority: Priority = Priority.NORMAL
    requirement_keys: list[str] = Field(
        min_length=1, description="Requirements or stories this task implements."
    )
    required_inputs: list[RelPath] = Field(default=[], description="Files the agent must read first.")
    expected_outputs: list[RelPath] = Field(
        min_length=1, description="Files that must exist when the task is done."
    )
    write_paths: list[RelPath] = Field(
        min_length=1, description="Path patterns the agent may write, as narrow as possible."
    )
    acceptance_criteria: list[AcceptanceCriterion] = Field(min_length=1)


class TaskPlan(Contract):
    summary: Text
    tasks: list[PlannedTask] = Field(min_length=1, max_length=25)
    milestones: list[Short] = Field(default=[], max_length=8)


class CriterionVerdict(Contract):
    criterion_id: str
    met: bool
    evidence: Text = Field(description="The test, file or report that shows it. Never an agent's claim.")


class FinalValidation(Contract):
    summary: Text = Field(description="What was built and how well it meets the request, for the owner.")
    criteria: list[CriterionVerdict]
    known_limitations: list[Short] = Field(default=[], max_length=20)
    ready_for_owner: bool


# --- Specialists ------------------------------------------------------------


class Requirement(Contract):
    key: Annotated[str, StringConstraints(pattern=r"^(FR|NFR)-\d+$")]
    text: Text


class UserStory(Contract):
    key: Annotated[str, StringConstraints(pattern=r"^US-\d+$")]
    as_a: Short
    i_want: Short
    so_that: Short
    requirement_keys: list[str] = []
    acceptance_criteria: list[AcceptanceCriterion] = Field(min_length=1)


class RequirementSpec(Contract):
    title: Short
    overview: Text
    functional: list[Requirement] = Field(min_length=1)
    non_functional: list[Requirement] = []
    user_stories: list[UserStory] = Field(min_length=1)
    out_of_scope: list[Short] = []
    assumptions: list[Short] = []
    milestones: list[Short] = Field(min_length=1, max_length=8)
    complexity: Literal["simple", "moderate", "complex"]


class DecisionRecord(Contract):
    title: Short
    context: Text
    decision: Text
    consequences: Text


class EntityField(Contract):
    name: Short
    type: Short
    notes: str = ""


class Entity(Contract):
    name: Short
    purpose: Short
    fields: list[EntityField] = Field(min_length=1)
    relationships: list[Short] = []


class ArchitectureDesign(Contract):
    overview: Text
    technologies: dict[str, str] = Field(
        description="Choice and reason, for example {'FastAPI': 'typed request handling'}."
    )
    components: dict[str, str] = Field(description="Component name to responsibility and location.")
    entities: list[Entity] = []
    security: list[Short] = Field(min_length=1, description="Authentication, authorization and input rules.")
    performance: list[Short] = []
    data_flow_mermaid: Text = Field(description="A mermaid flowchart of the data flow.")
    decisions: list[DecisionRecord] = Field(min_length=1)
    api_contract_path: str | None = Field(
        default="contracts/openapi.yaml", description="Null only if there is no API."
    )


class ImplementationReport(Contract):
    summary: Text
    decisions: list[Short] = []
    criteria_met: list[str] = Field(description="IDs of the acceptance criteria you believe are met.")
    known_issues: list[Short] = []
    lesson: str = Field(
        default="", max_length=500, description="One reusable lesson for later tasks, if there is one."
    )


class Finding(Contract):
    severity: Literal["critical", "major", "minor"]
    file: RelPath
    line: int = Field(ge=1)
    title: Short
    detail: Text
    suggestion: Text


class ReviewReport(Contract):
    summary: Text
    findings: list[Finding] = []
    judged_criteria: list[CriterionVerdict] = Field(
        default=[], description="A verdict for every acceptance criterion whose check is 'judgement'."
    )
    decision: Literal["approved", "rejected"]


class CriterionCoverage(Contract):
    criterion_id: str
    tests: list[str] = Field(description="Names of the tests that cover it.")


class TestingReport(Contract):
    __test__ = False
    summary: Text
    coverage: list[CriterionCoverage] = []
    missing_coverage: list[Short] = []


class ReproductionReport(Contract):
    summary: Text
    reproduced: bool
    failing_tests: list[Short] = Field(
        default=[], description="Names of the new tests that fail because of the bug."
    )
    suspected_files: list[RelPath] = []
    root_cause_hypothesis: Text


class DebugReport(Contract):
    root_cause: Text
    fix: Text
    regression_tests: list[Short] = Field(
        default=[], description="Tests that would catch this failure again."
    )
    unresolved: list[Short] = []
    lesson: str = Field(default="", max_length=500)


class SecurityReport(Contract):
    summary: Text
    reviewed: list[Short] = Field(
        min_length=1, description="Areas you inspected, such as authentication or uploads."
    )
    findings: list[Finding] = []


class DeploymentReport(Contract):
    summary: Text
    dockerfile: RelPath = "Dockerfile"
    build_context: RelPath = "."
    port: int = Field(ge=1, le=65535)
    health_path: str = Field(pattern=r"^/[A-Za-z0-9_\-./]*$")
    needs_postgres: bool = False
    environment: dict[str, str] = Field(default={}, description="Non-secret example values needed to start.")

    @field_validator("environment")
    @classmethod
    def _names(cls, value: dict[str, str]) -> dict[str, str]:
        for name in value:
            if not re.fullmatch(r"[A-Z][A-Z0-9_]*", name):
                raise ValueError(f"'{name}' is not an environment variable name")
        return value


class DocumentationReport(Contract):
    summary: Text
    documents: list[RelPath] = Field(min_length=1)
    known_limitations: list[Short] = []
