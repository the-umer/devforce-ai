"""Runs the graphs. Several workers can run side by side.

Work is claimed with a lease that is renewed while it runs. If a worker dies, its
leases run out and another worker continues from the last checkpoint.
"""

from __future__ import annotations

import os
import signal
import socket
import tempfile
import threading
import uuid
from datetime import timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any

from langgraph.types import Command
from sqlalchemy import select, update

from agents.llm.base import ProviderError
from backend.config import get_settings
from backend.projects.service import claim_project, pause_project
from backend.signals import wait_for_work
from backend.tasks.service import claim_task
from database.models import AgentExecutionLog, Project, Task
from database.models.base import utcnow
from database.models.enums import PROJECT_CLOSED, ProjectStatus
from database.session import session_scope
from monitoring.events import emit
from monitoring.logging import configure_logging, get_logger
from orchestration.checkpoints.store import get_checkpointer
from orchestration.graphs import project_graph, task_graph
from orchestration.nodes.running import RunFailed, Stopped
from sandbox.execution.client import SandboxUnavailable

log = get_logger("worker")
MAX_FAILURES = 6
MAX_BUSY = 24  # a provider that limits requests is given about two hours


@lru_cache  # filled before the worker threads start
def _graphs() -> tuple[Any, Any]:
    saver = get_checkpointer()
    return project_graph.build(saver), task_graph.build(saver)


def _continue(graph: Any, thread: str, first: dict[str, Any]) -> None:
    config = {"configurable": {"thread_id": thread}, "recursion_limit": 400}
    snapshot = graph.get_state(config)
    if not snapshot.created_at:
        graph.invoke(first, config)
    elif any(t.interrupts for t in snapshot.tasks):
        graph.invoke(Command(resume=True), config)
    elif snapshot.next:
        graph.invoke(None, config)


# The container health check looks at the age of this file.
ALIVE = Path(tempfile.gettempdir()) / "worker-alive"


def _answered_since(session: Any, kind: type[Task] | type[Project], item: Any) -> bool:
    """Whether a model has answered in this piece of work after the wait that followed the last failure."""
    if item.not_before is None:
        return False
    owner = (
        AgentExecutionLog.task_id == item.id
        if kind is Task
        else (AgentExecutionLog.project_id == item.id) & AgentExecutionLog.task_id.is_(None)
    )
    answer = select(AgentExecutionLog.id).where(
        owner, AgentExecutionLog.kind == "model", AgentExecutionLog.created_at > item.not_before
    )
    return session.scalar(answer.limit(1)) is not None


class Worker:
    def __init__(self, name: str | None = None) -> None:
        self.name = name or f"{socket.gethostname()}-{os.getpid()}-{uuid.uuid4().hex[:6]}"
        self.lease = get_settings().task_lease_seconds
        self.stopping = threading.Event()
        self._held: set[tuple[type[Task] | type[Project], uuid.UUID]] = set()
        self._lock = threading.Lock()

    # --- One piece of work ---------------------------------------------------------

    def run_once(self) -> bool:
        """Claim and run one project step or one task. Returns False if there was nothing to do."""
        project_step, task_step = _graphs()
        with session_scope() as session:
            project = claim_project(session, self.name, self.lease)
        if project:
            self._run(
                Project, project.id, project_step, f"project:{project.id}", {"project_id": str(project.id)}
            )
            return True
        with session_scope() as session:
            task = claim_task(session, self.name, self.lease)
        if task:
            first = {"task_id": str(task.id), "generation": task.generation}
            self._run(Task, task.id, task_step, f"task:{task.id}:{task.generation}", first)
            return True
        return False

    def _run(
        self,
        kind: type[Task] | type[Project],
        item_id: uuid.UUID,
        graph: Any,
        thread: str,
        first: dict[str, Any],
    ) -> None:
        with self._lock:
            self._held.add((kind, item_id))
        try:
            _continue(graph, thread, first)
            self._release(kind, item_id)
        except Stopped as stopped:
            log.info("stopped", item=str(item_id), reason=str(stopped))
            self._release(kind, item_id)
        except (ProviderError, SandboxUnavailable, RunFailed) as error:
            final = isinstance(error, RunFailed) or not getattr(error, "retryable", True)
            self._failed(kind, item_id, str(error), final=final, busy=getattr(error, "busy", False))
        except Exception as error:
            log.exception("step_failed", item=str(item_id))
            self._failed(
                kind, item_id, f"Internal error: {type(error).__name__}: {error}"[:1000], final=False
            )
        finally:
            with self._lock:
                self._held.discard((kind, item_id))

    def _release(self, kind: type[Task] | type[Project], item_id: uuid.UUID) -> None:
        with session_scope() as session:
            session.execute(
                update(kind)
                .where(kind.id == item_id, kind.lease_owner == self.name)
                .values(lease_owner=None, lease_expires_at=None, provider_failures=0)
            )

    def _failed(
        self,
        kind: type[Task] | type[Project],
        item_id: uuid.UUID,
        reason: str,
        *,
        final: bool,
        busy: bool = False,
    ) -> None:
        """Try again later. After several failures, or if waiting cannot help, pause and tell the owner."""
        with session_scope() as session:
            item: Any = session.get_one(kind, item_id, with_for_update=True)
            if item.lease_owner != self.name:
                return
            item.lease_owner = item.lease_expires_at = None
            if _answered_since(session, kind, item):
                item.provider_failures = 0  # only failures in a row count
            item.provider_failures += 1
            wait = min(300 if busy else 600, 5 * 2**item.provider_failures)
            item.not_before = utcnow() + timedelta(seconds=wait)
            if kind is Task:
                item.resume_ready = True
                project = session.get_one(Project, item.project_id, with_for_update=True)
            else:
                item.needs_advance = True
                project = item
            log.warning(
                "work_failed", item=str(item_id), reason=reason, failures=item.provider_failures, final=final
            )
            if project.status in PROJECT_CLOSED or project.status == ProjectStatus.PAUSED:
                return
            if final or item.provider_failures >= (MAX_BUSY if busy else MAX_FAILURES):
                pause_project(session, project, reason=reason, actor="platform")
                emit(session, "project.stuck", actor="platform", project=project, summary=reason)
            else:
                emit(
                    session, "work.delayed", actor="platform", project=project, task_id=item.id if kind is Task else None,
                    summary=f"Trying again in {wait} seconds: {reason[:300]}",
                )  # fmt: skip

    # --- Running as a service ----------------------------------------------------------

    def _renew(self) -> None:
        while not self.stopping.wait(self.lease / 3):
            ALIVE.touch()
            with self._lock:
                held = list(self._held)
            try:
                with session_scope() as session:
                    for kind, item_id in held:
                        session.execute(
                            update(kind)
                            .where(kind.id == item_id, kind.lease_owner == self.name)
                            .values(lease_expires_at=utcnow() + timedelta(seconds=self.lease))
                        )
            except Exception:
                log.exception("lease_renewal_failed")

    def _loop(self) -> None:
        while not self.stopping.is_set():
            try:
                worked = self.run_once()
            except Exception:
                log.exception("claim_failed")
                worked = False
            if not worked:
                wait_for_work(self.stopping, 1.0)

    def start(self, threads: int | None = None) -> list[threading.Thread]:
        _graphs()
        ALIVE.touch()
        running = [threading.Thread(target=self._renew, daemon=True, name="lease")]
        running += [
            threading.Thread(target=self._loop, daemon=True, name=f"work-{i}")
            for i in range(threads or get_settings().worker_threads)
        ]
        for thread in running:
            thread.start()
        return running


def main() -> None:
    configure_logging()
    worker = Worker()
    signal.signal(signal.SIGTERM, lambda *_: worker.stopping.set())
    signal.signal(signal.SIGINT, lambda *_: worker.stopping.set())
    threads = worker.start()
    log.info("worker_started", name=worker.name, threads=len(threads) - 1)
    worker.stopping.wait()
    # Unfinished steps continue from their checkpoint when a worker starts again.
    for thread in threads:
        thread.join(timeout=20)


if __name__ == "__main__":
    main()
