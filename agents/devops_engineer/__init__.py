from agents.contracts import DeploymentReport
from agents.definition import AgentDefinition
from agents.llm.registry import ModelKind
from database.models.enums import AgentKey

AGENT = AgentDefinition(
    key=AgentKey.DEVOPS_ENGINEER,
    role="DevOps and Deployment Engineer",
    description="Prepares containers, Compose, CI and health checks. Never deploys.",
    output=DeploymentReport,
    model_kind=ModelKind.CODING,
    tools=(
        "list_files",
        "read_file",
        "search_files",
        "search_project_memory",
        "report_progress",
        "write_file",
        "edit_file",
        "check_docker_image",
        "git_diff",
    ),
    write_paths=(
        "Dockerfile",
        "**/Dockerfile",
        ".dockerignore",
        "**/.dockerignore",
        "docker-compose*.yml",
        ".env.example",
        ".github/workflows/**",
        "deploy/**",
    ),
    any_source_path_in_existing_repo=False,
    skills=("Docker", "Docker Compose", "GitHub Actions"),
)
