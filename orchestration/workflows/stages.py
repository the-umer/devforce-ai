"""The tasks that the platform itself adds around the Manager Agent's plan, per workflow."""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from agents.contracts import TaskPlan
from backend.tasks.service import create_task
from database.models import Project, Task
from database.models.enums import AgentKey, Priority, TaskPhase, WorkflowType


def create_planning_tasks(session: Session, project: Project) -> list[Task]:
    existing = project.workflow == WorkflowType.MODIFY_REPO
    common: dict[str, Any] = {"phase": TaskPhase.PLANNING, "gate": "documents", "priority": Priority.HIGH}
    if project.workflow == WorkflowType.DEBUG:
        return [
            create_task(
                session, project, [], title="Reproduce the bug", agent_key=AgentKey.QA_ENGINEER, gate="reproduction",
                phase=TaskPhase.PLANNING, priority=Priority.HIGH, write_paths=["**"],
                description="Write the smallest test that fails because of the reported bug. Put it with the existing tests and "
                "follow their style. It must fail now and pass once the bug is fixed. Do not change product code.",
            )
        ]  # fmt: skip
    analysis = create_task(
        session, project, [], title="Analyse the requirements", agent_key=AgentKey.REQUIREMENT_ANALYST,
        expected_outputs=["docs/requirements/SRS.md"], write_paths=["docs/requirements/**"],
        description="Turn the owner's request into a requirement specification."
        + (" The project already exists: inspect it, and specify only the requested change." if existing else ""),
        **common,
    )  # fmt: skip
    design = create_task(
        session, project, [analysis], title="Design the architecture", agent_key=AgentKey.ARCHITECT,
        required_inputs=["docs/requirements/SRS.md"], expected_outputs=["docs/architecture/ARCHITECTURE.md"],
        write_paths=["docs/architecture/**", "contracts/**"],
        description="Design the application described in docs/requirements/SRS.md."
        + (" Keep the existing structure and technology. Design only what the change needs. If the project has no API contract "
           "file and the change does not need one, set api_contract_path to null." if existing else ""),
        **common,
    )  # fmt: skip
    return [analysis, design]


def create_planned_tasks(session: Session, project: Project, plan: TaskPlan) -> list[Task]:
    made: dict[str, Task] = {}
    for item in plan.tasks:
        made[item.key] = create_task(
            session, project, [made[d] for d in item.depends_on], title=item.title, description=item.description,
            agent_key=item.agent, phase=TaskPhase.IMPLEMENTATION, gate="code", priority=item.priority,
            required_inputs=item.required_inputs, expected_outputs=item.expected_outputs, write_paths=item.write_paths,
            requirement_keys=item.requirement_keys, acceptance_criteria=[c.model_dump() for c in item.acceptance_criteria],
        )  # fmt: skip
    return list(made.values())


def create_quality_tasks(
    session: Session, project: Project, work: list[Task], round_number: int
) -> list[Task]:
    """One after the other, because each may change what the next one looks at."""
    criteria = [
        c
        for s in project.spec.get("user_stories", [])
        for c in s["acceptance_criteria"]
        if c["check"] in ("test", "command", "file_exists")
    ]
    again = f" (round {round_number})" if round_number > 1 else ""
    common = {"phase": TaskPhase.QUALITY}
    testing = create_task(
        session, project, work, title=f"Test the whole product{again}", agent_key=AgentKey.QA_ENGINEER, gate="tests",
        description="Test the product as a whole against the requirement specification. Add tests for behaviour that crosses "
        "the boundaries of single tasks, and for every `test` criterion that has none.",
        acceptance_criteria=criteria, write_paths=["**"], **common,
    )  # fmt: skip
    security = create_task(
        session, project, [testing], title=f"Review security{again}", agent_key=AgentKey.SECURITY_ENGINEER, gate="security",
        description="Review the product for security problems. Defects go to the Debugging Engineer, and you check again afterwards.",
        write_paths=["**"], **common,
    )  # fmt: skip
    tasks = [testing, security]
    if project.workflow == WorkflowType.NEW_APP and round_number == 1:
        tasks.append(
            create_task(
                session, project, [security], title="Prepare deployment", agent_key=AgentKey.DEVOPS_ENGINEER, gate="deployment",
                description="Write the container and compose files, the example environment, and a workflow that runs the tests. "
                "Prepare the deployment only. Never deploy.",
                write_paths=["Dockerfile", "**/Dockerfile", ".dockerignore", "**/.dockerignore", "docker-compose*.yml",
                             ".env.example", ".github/workflows/**", "deploy/**"],
                expected_outputs=["docker-compose.yml", ".env.example"], **common,
            )
        )  # fmt: skip
    tasks.append(
        create_task(
            session, project, [tasks[-1]], title=f"Write the documentation{again}", agent_key=AgentKey.DOCUMENTATION_ENGINEER,
            gate="documentation", description="Document the finished product for its users and developers, from the code as it is now.",
            write_paths=["README.md", "CHANGELOG.md", "docs/**"], expected_outputs=["README.md"], **common,
        )
    )  # fmt: skip
    return tasks


def create_fix_task(session: Session, project: Project, reproduction: Task) -> list[Task]:
    names = reproduction.result["work"]["failing_tests"]
    criteria = [
        {
            "id": f"AC-{i}",
            "text": f"The reproduction test {name} passes",
            "check": "test",
            "target": name.split("::")[-1],
        }
        for i, name in enumerate(names, 1)
    ]
    return [
        create_task(
            session, project, [], title="Fix the bug", agent_key=AgentKey.DEBUGGER, gate="code", phase=TaskPhase.IMPLEMENTATION,
            priority=Priority.HIGH, write_paths=["**"], acceptance_criteria=criteria,
            description="Find the root cause of the reported bug and fix it with the smallest change that corrects it. "
            "The reproduction test must pass, and no other test may break. Do not change the reproduction test.",
        )
    ]  # fmt: skip
