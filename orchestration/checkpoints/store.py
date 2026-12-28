"""Where LangGraph keeps its progress: the same PostgreSQL, in a schema of its own."""

from __future__ import annotations

import threading
import time
from typing import Any

import psycopg
from langgraph.checkpoint.postgres import PostgresSaver
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from database.session import psycopg_url

SCHEMA = "checkpoints"
_OPTIONS: dict[str, Any] = {
    "autocommit": True,
    "prepare_threshold": 0,
    "row_factory": dict_row,
    "options": f"-c search_path={SCHEMA}",
}


_lock = threading.Lock()
_saver: PostgresSaver | None = None


def get_checkpointer() -> PostgresSaver:
    global _saver
    with _lock:
        if _saver is None:
            _create_tables()
            pool: ConnectionPool[Any] = ConnectionPool(
                psycopg_url(), min_size=1, max_size=12, kwargs=_OPTIONS, open=True
            )
            _saver = PostgresSaver(pool)
        return _saver


def _create_tables() -> None:
    """Several workers may start together, and creating the tables twice at once fails.

    The lock is polled: LangGraph builds indexes concurrently, which waits for every open
    statement, so a session that sat waiting for the lock would block the one holding it.
    """
    with psycopg.connect(psycopg_url(), **_OPTIONS) as connection:
        while (
            row := connection.execute("SELECT pg_try_advisory_lock(7203001) AS ok").fetchone()
        ) and not row["ok"]:
            time.sleep(0.5)
        connection.execute(f"CREATE SCHEMA IF NOT EXISTS {SCHEMA}")
        PostgresSaver(connection).setup()
