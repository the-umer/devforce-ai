from agents.contracts import ReviewReport
from agents.definition import AgentDefinition
from agents.llm.registry import ModelKind
from database.models.enums import AgentKey

AGENT = AgentDefinition(
    key=AgentKey.CODE_REVIEWER,
    role="Code Reviewer",
    description="Inspects code written by other agents and approves or rejects it. Cannot change code.",
    output=ReviewReport,
    model_kind=ModelKind.REVIEW,
    tools=(
        "list_files",
        "read_file",
        "search_files",
        "search_project_memory",
        "report_progress",
        "git_diff",
        "git_log",
        "run_command",
        "run_tests",
    ),
    write_paths=(),
    any_source_path_in_existing_repo=False,
    skills=("code review", "design", "correctness"),
)
