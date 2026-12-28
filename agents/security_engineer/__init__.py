from agents.contracts import SecurityReport
from agents.definition import AgentDefinition
from agents.llm.registry import ModelKind
from database.models.enums import AgentKey

AGENT = AgentDefinition(
    key=AgentKey.SECURITY_ENGINEER,
    role="Security Engineer",
    description="Runs scanners and reviews authentication, authorization and input handling.",
    output=SecurityReport,
    model_kind=ModelKind.REVIEW,
    tools=(
        "list_files",
        "read_file",
        "search_files",
        "search_project_memory",
        "report_progress",
        "git_diff",
        "run_security_scan",
    ),
    write_paths=(),
    any_source_path_in_existing_repo=False,
    skills=("Bandit", "Semgrep", "pip-audit", "application security"),
)
