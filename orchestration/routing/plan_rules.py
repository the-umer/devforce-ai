"""Checks a plan before anyone sees it, so that it can be carried out as written."""

from __future__ import annotations

import re
import shlex
from collections.abc import Iterable
from graphlib import CycleError, TopologicalSorter

from agents.contracts import PlannedTask, TaskPlan
from agents.registry import agent_may_write, matches
from sandbox.policies.commands import CommandRejected, check_command, check_relative_path

_TESTS = ["**/tests/**", "tests/**", "**/__tests__/**", "**/*.test.*", "**/test_*.py"]


def plan_problems(plan: TaskPlan, required: Iterable[str], workflow: str) -> list[str]:
    problems: list[str] = []
    tasks = {t.key: t for t in plan.tasks}
    if len(tasks) != len(plan.tasks):
        return ["Two tasks have the same key."]
    for task in plan.tasks:
        problems += _task_problems(task, tasks, workflow)
    try:
        order = {
            k: _ancestors(k, tasks)
            for k in TopologicalSorter({t.key: t.depends_on for t in plan.tasks}).static_order()
            if k in tasks
        }
    except CycleError as error:
        return [*problems, f"The dependencies form a circle: {' -> '.join(error.args[1])}"]
    covered = {k for t in plan.tasks for k in t.requirement_keys}
    if missing := sorted(set(required) - covered):
        problems.append(f"No task covers: {', '.join(missing)}")
    for a in plan.tasks:
        for b in plan.tasks:
            if a.key < b.key and a.key not in order[b.key] and b.key not in order[a.key]:
                shared = sorted(
                    {o for o in a.expected_outputs if matches(b.write_paths, o) and not matches(_TESTS, o)}
                    & {o for o in b.expected_outputs}
                    | {
                        p
                        for p in a.write_paths
                        if p in b.write_paths and not matches(_TESTS, p.replace("**", "x").replace("*", "x"))
                    }
                )
                if shared:
                    problems.append(
                        f"{a.key} and {b.key} can run at the same time but both write {', '.join(shared)}. "
                        "Add a dependency or divide the files."
                    )
    return problems


def _ancestors(key: str, tasks: dict[str, PlannedTask]) -> set[str]:
    found: set[str] = set()
    todo = list(tasks[key].depends_on)
    while todo:
        item = todo.pop()
        if item in tasks and item not in found:
            found.add(item)
            todo += tasks[item].depends_on
    return found


def _task_problems(task: PlannedTask, tasks: dict[str, PlannedTask], workflow: str) -> list[str]:
    problems = [
        f"{task.key} depends on {d}, which does not exist." for d in task.depends_on if d not in tasks
    ]
    for path in [*task.write_paths, *task.expected_outputs]:
        example = re.sub(r"\*+", "x", path).rstrip("/")
        try:
            check_relative_path(example)
        except CommandRejected as error:
            problems.append(f"{task.key}: {error}")
            continue
        if not agent_may_write(task.agent, workflow, example):
            problems.append(f"{task.key}: {task.agent} may not write '{path}'.")
    for output in task.expected_outputs:
        if not any(c in output for c in "*?[") and not matches(task.write_paths, output):
            problems.append(f"{task.key}: the expected file '{output}' is outside write_paths.")
    ids = [c.id for c in task.acceptance_criteria]
    if len(ids) != len(set(ids)):
        problems.append(f"{task.key}: acceptance criteria IDs repeat.")
    for criterion in task.acceptance_criteria:
        if criterion.check == "command":
            command = re.sub(r"^cd\s+\S+\s*&&\s*", "", criterion.target)
            try:
                check_command(shlex.split(command))
            except (CommandRejected, ValueError) as error:
                problems.append(f"{task.key} {criterion.id}: this command cannot run here: {error}")
    return problems


def renumber(plan: TaskPlan, start: int) -> TaskPlan:
    """Give planned tasks the numbers they will have on the board, with dependencies first."""
    ordered = in_order(plan)
    names = {t.key: f"T-{start + i:03d}" for i, t in enumerate(ordered)}
    # Replaced in one pass, so that a new number is never replaced again.
    pattern = re.compile(r"\b(" + "|".join(map(re.escape, names)) + r")\b(?!\d)")
    swap = lambda words: pattern.sub(lambda m: names[m.group(1)], words)  # noqa: E731
    tasks = [
        t.model_copy(
            update={
                "key": names[t.key],
                "depends_on": [names[d] for d in t.depends_on],
                "description": swap(t.description),
            }
        )
        for t in ordered
    ]
    return plan.model_copy(update={"tasks": tasks, "summary": swap(plan.summary)})


def in_order(plan: TaskPlan) -> list[PlannedTask]:
    tasks = {t.key: t for t in plan.tasks}
    return [tasks[k] for k in TopologicalSorter({t.key: t.depends_on for t in plan.tasks}).static_order()]
