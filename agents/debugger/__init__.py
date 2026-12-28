from agents.contracts import DebugReport
from agents.definition import AgentDefinition
from agents.llm.registry import ModelKind
from database.models.enums import AgentKey

AGENT = AgentDefinition(
    key=AgentKey.DEBUGGER,
    role="Debugging Engineer",
    description="Finds the root cause of failures, fixes them and proves the fix.",
    output=DebugReport,
    model_kind=ModelKind.DEBUGGING,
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
    write_paths=("backend/**", "frontend/**", "tests/**"),
    any_source_path_in_existing_repo=True,
    skills=("root cause analysis", "stack traces", "regression tests"),
)
