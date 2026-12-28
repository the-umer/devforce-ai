from agents.contracts import ArchitectureDesign
from agents.definition import AgentDefinition
from agents.llm.registry import ModelKind
from database.models.enums import AgentKey

AGENT = AgentDefinition(
    key=AgentKey.ARCHITECT,
    role="Software Architect",
    description="Designs the architecture, API contract and database schema.",
    output=ArchitectureDesign,
    model_kind=ModelKind.PLANNING,
    tools=(
        "list_files",
        "read_file",
        "search_files",
        "search_project_memory",
        "report_progress",
        "write_file",
        "edit_file",
        "check_openapi",
    ),
    write_paths=("docs/architecture/**", "contracts/**"),
    any_source_path_in_existing_repo=False,
    skills=("architecture", "API design", "security design"),
)
