from agents.contracts import RequirementSpec
from agents.definition import AgentDefinition
from agents.llm.registry import ModelKind
from database.models.enums import AgentKey

AGENT = AgentDefinition(
    key=AgentKey.REQUIREMENT_ANALYST,
    role="Project Manager and Requirement Analyst",
    description="Turns a request into requirements, user stories and testable acceptance criteria.",
    output=RequirementSpec,
    model_kind=ModelKind.PLANNING,
    tools=("list_files", "read_file", "search_files", "search_project_memory", "report_progress"),
    write_paths=("docs/requirements/**",),
    any_source_path_in_existing_repo=False,
    skills=("requirements", "user stories", "estimation"),
)
