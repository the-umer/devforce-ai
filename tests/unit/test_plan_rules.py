from agents.contracts import TaskPlan
from orchestration.routing.plan_rules import plan_problems, renumber


def task(
    key,
    needs=(),
    agent="backend_developer",
    outputs=("backend/app/a.py",),
    paths=("backend/**",),
    covers=("FR-1",),
    command=None,
):
    check = {"check": "command", "target": command} if command else {"check": "judgement"}
    return {
        "key": key, "title": key, "description": f"Do {key}", "agent": agent, "depends_on": list(needs), "requirement_keys": list(covers),
        "expected_outputs": list(outputs), "write_paths": list(paths), "acceptance_criteria": [{"id": "AC-1", "text": "ok", **check}],
    }  # fmt: skip


def plan(*tasks):
    return TaskPlan.model_validate({"summary": "T-1 first", "tasks": list(tasks)})


def problems(*tasks, required=("FR-1",), workflow="new_app"):
    return " ".join(plan_problems(plan(*tasks), required, workflow))


def test_good_plan():
    assert problems(task("T-1"), task("T-2", ["T-1"])) == ""


def test_circle_and_unknown_dependency():
    assert "circle" in problems(task("T-1", ["T-2"]), task("T-2", ["T-1"]))
    assert "does not exist" in problems(task("T-1", ["T-9"]))


def test_uncovered_requirement():
    assert "FR-2" in problems(task("T-1"), required=("FR-1", "FR-2"))


def test_parallel_tasks_must_not_write_the_same_files():
    assert "same time" in problems(task("T-1"), task("T-2"))
    assert (
        problems(
            task("T-1", paths=["backend/app/a.py", "backend/tests/**"]),
            task("T-2", outputs=["backend/app/b.py"], paths=["backend/app/b.py", "backend/tests/**"]),
        )
        == ""
    )


def test_agents_stay_in_their_area():
    assert "may not write" in problems(task("T-1", agent="frontend_developer"))
    assert "may not write" not in problems(task("T-1", agent="frontend_developer"), workflow="modify_repo")
    assert "may not write" in problems(
        task("T-1", outputs=[".github/workflows/x.yml"], paths=[".github/**"]), workflow="modify_repo"
    )
    assert "outside" in problems(task("T-1", paths=["backend/other/**"]))


def test_commands_must_be_allowed():
    assert "cannot run here" in problems(task("T-1", command="curl http://example.com"))
    assert problems(task("T-1", command="cd backend && pytest -q")) == ""


def test_renumbering_puts_dependencies_first():
    result = renumber(plan(task("T-1", ["T-2"]), task("T-2"), task("T-3", ["T-1"])), 3)
    assert [(t.key, t.depends_on) for t in result.tasks] == [
        ("T-003", []),
        ("T-004", ["T-003"]),
        ("T-005", ["T-004"]),
    ]
    assert result.tasks[1].description == "Do T-004" and result.summary == "T-004 first"
