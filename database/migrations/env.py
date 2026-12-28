from alembic import context
from sqlalchemy import create_engine

import database.models  # noqa: F401
from backend.config import get_settings
from database.models.base import Base
from integrations.models import ExtensionBase

branch = context.get_x_argument(as_dictionary=True).get("branch", "core")
target_metadata = ExtensionBase.metadata if branch == "extensions" else Base.metadata


def include_object(obj, name, type_, reflected, compare_to):
    # Tables of the other branch and of LangGraph are not ours to compare.
    return not (type_ == "table" and reflected and compare_to is None)


def run() -> None:
    engine = create_engine(get_settings().database_url)
    with engine.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            include_object=include_object,
            compare_type=True,
        )
        with context.begin_transaction():
            context.run_migrations()


run()
