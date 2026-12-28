from agents.contracts import TestingReport
from agents.definition import AgentDefinition
from agents.llm.registry import ModelKind
from database.models.enums import AgentKey

AGENT = AgentDefinition(
    key=AgentKey.QA_ENGINEER,
    role="Testing and QA Engineer",
    description="Writes and runs tests, and measures coverage of the acceptance criteria.",
    output=TestingReport,
    model_kind=ModelKind.REVIEW,
    tools=(
        "list_files",
        "read_file",
        "search_files",
        "search_project_memory",
        "report_progress",
        "write_file",
        "edit_file",
        "run_command",
        "run_tests",
        "install_dependencies",
        "git_diff",
    ),
    write_paths=(
        "**/tests/**",
        "tests/**",
        "**/e2e/**",
        "**/__tests__/**",
        "**/*.test.ts",
        "**/*.test.tsx",
        "**/test_*.py",
    ),
    any_source_path_in_existing_repo=False,
    skills=("Pytest", "HTTPX", "Playwright", "coverage"),
)
