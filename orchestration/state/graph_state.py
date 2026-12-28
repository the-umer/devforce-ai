"""What the two graphs remember between steps.

This is only the position in the workflow. Facts such as statuses, evidence and
reports live in the project tables, and every node reads them from there.
"""

from __future__ import annotations

from typing import TypedDict


class TaskState(TypedDict, total=False):
    task_id: str
    generation: int
    # Who works on the current attempt, and the problems they were given to fix.
    worker: str
    feedback: str
    # Where to go next, and where to continue after waiting.
    route: str
    after_wait: str
    approval_id: str
    escalating: bool


class ProjectState(TypedDict, total=False):
    project_id: str
    # Rises every time the owner asks for changes after a plan or a delivery.
    round: int
    route: str
    after_wait: str
    approval_id: str
    feedback: str
    # Which set of tasks is being waited for: planning | work
    waiting_for: str
