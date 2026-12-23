from sqlalchemy import create_engine

from alembic import context
from app import main  # noqa: F401  # Knows every module that has tables.
from app.core.config import get_settings
from app.core.db import Base


def run() -> None:
    url = context.config.attributes.get("url") or get_settings().database_url
    engine = create_engine(url)
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=Base.metadata)
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


run()
