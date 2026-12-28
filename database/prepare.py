"""Creates the database if it does not exist, and brings its tables up to date."""

from __future__ import annotations

from pathlib import Path

import psycopg
from alembic import command
from alembic.config import Config
from psycopg import sql
from sqlalchemy.engine import make_url

from backend.config import get_settings


def main() -> None:
    url = make_url(get_settings().database_url)
    maintenance = url.set(drivername="postgresql", database="postgres").render_as_string(hide_password=False)
    with psycopg.connect(maintenance, autocommit=True) as connection:
        if not connection.execute("SELECT 1 FROM pg_database WHERE datname = %s", (url.database,)).fetchone():
            connection.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(url.database or "")))
    # Only Phase 1. The tables of later phases are a separate branch, called "extensions".
    command.upgrade(Config(str(Path(__file__).parent.parent / "alembic.ini")), "core@head")


if __name__ == "__main__":
    main()
