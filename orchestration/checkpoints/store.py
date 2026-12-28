"""Where LangGraph keeps its progress: the same PostgreSQL, in a schema of its own."""

from __future__ import annotations

from functools import lru_cache

import psycopg
from langgraph.checkpoint.postgres import PostgresSaver
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from database.session import psycopg_url

SCHEMA = "checkpoints"


@lru_cache
def get_checkpointer() -> PostgresSaver:
    with psycopg.connect(psycopg_url(), autocommit=True) as connection:
        connection.execute(f"CREATE SCHEMA IF NOT EXISTS {SCHEMA}")
    options = {
        "autocommit": True, "prepare_threshold": 0, "row_factory": dict_row, "options": f"-c search_path={SCHEMA}",
    }  # fmt: skip
    pool = ConnectionPool(psycopg_url(), min_size=1, max_size=12, kwargs=options, open=True)
    saver = PostgresSaver(pool)
    # Several workers may start together, and creating the tables is not safe to do twice at once.
    with pool.connection() as connection:
        connection.execute("SELECT pg_advisory_lock(7203001)")
        try:
            saver.setup()
        finally:
            connection.execute("SELECT pg_advisory_unlock(7203001)")
    return saver
