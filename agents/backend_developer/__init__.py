from agents.contracts import ImplementationReport
from agents.definition import AgentDefinition
from agents.llm.registry import ModelKind
from database.models.enums import AgentKey

AGENT = AgentDefinition(
    key=AgentKey.BACKEND_DEVELOPER,
    role="Backend Developer",
    description="Implements APIs, business logic, authentication and backend unit tests.",
    output=ImplementationReport,
    model_kind=ModelKind.CODING,
    tools=(
        "list_files",
        "read_file",
        "search_files",
        "search_project_memory",
        "report_progress",
        "write_file",
        "edit_file",
        "delete_file",
        "run_command",
        "run_tests",
        "install_dependencies",
        "git_diff",
        "git_log",
    ),
    write_paths=("backend/**",),
    any_source_path_in_existing_repo=True,
    skills=("Python", "FastAPI", "Pydantic", "SQLAlchemy"),
)
