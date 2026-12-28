from agents.contracts import TaskPlan
from agents.definition import AgentDefinition
from agents.llm.registry import ModelKind
from database.models.enums import AgentKey

AGENT = AgentDefinition(
    key=AgentKey.MANAGER,
    role="Manager Agent",
    description="Plans projects, assigns and tracks work, and validates what was delivered.",
    output=TaskPlan,
    model_kind=ModelKind.PLANNING,
    tools=("list_files", "read_file", "search_files", "search_project_memory", "report_progress", "git_log"),
    write_paths=(),
    any_source_path_in_existing_repo=False,
    skills=("planning", "coordination", "validation"),
)
