from sqlalchemy import create_engine

from alembic import context
from app.accounts import models as accounts  # noqa: F401
from app.chat import models as chat  # noqa: F401
from app.config import get_settings
from app.db import Base


def run() -> None:
    url = context.config.attributes.get("url") or get_settings().database_url
    engine = create_engine(url)
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=Base.metadata)
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


run()
