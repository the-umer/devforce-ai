from agents.contracts import DocumentationReport
from agents.definition import AgentDefinition
from agents.llm.registry import ModelKind
from database.models.enums import AgentKey

AGENT = AgentDefinition(
    key=AgentKey.DOCUMENTATION_ENGINEER,
    role="Documentation Engineer",
    description="Documents what was actually built.",
    output=DocumentationReport,
    model_kind=ModelKind.CODING,
    tools=(
        "list_files",
        "read_file",
        "search_files",
        "search_project_memory",
        "report_progress",
        "write_file",
        "edit_file",
        "git_log",
        "run_command",
    ),
    write_paths=("README.md", "CHANGELOG.md", "docs/**"),
    any_source_path_in_existing_repo=False,
    skills=("technical writing", "API documentation"),
)
