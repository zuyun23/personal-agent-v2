"""The database: one engine, short transactions."""

import asyncio
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime
from uuid import UUID

from sqlalchemy import DateTime, Engine, MetaData, create_engine, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker


class Base(DeclarativeBase):
    metadata = MetaData(
        naming_convention={
            "ix": "ix_%(table_name)s_%(column_0_N_name)s",
            "uq": "uq_%(table_name)s_%(column_0_N_name)s",
            "ck": "ck_%(table_name)s_%(constraint_name)s",
            "fk": "fk_%(table_name)s_%(column_0_N_name)s",
            "pk": "pk_%(table_name)s",
        }
    )
    type_annotation_map = {datetime: DateTime(timezone=True)}


async def to_its_end[T](work: Callable[[], T]) -> T:
    """In a thread. If the caller is cancelled meanwhile, the work still ends before the
    cancellation goes on, so nothing is written, or held, after everyone believes it is over."""
    running = asyncio.ensure_future(asyncio.to_thread(work))
    try:
        return await asyncio.shield(running)
    except asyncio.CancelledError:
        await asyncio.wait([running])
        raise


class Database:
    def __init__(self, url: str) -> None:
        self.engine: Engine = create_engine(
            url,
            pool_pre_ping=True,
            pool_size=10,
            max_overflow=10,
            # Nothing here takes long. What does is stuck, and must not hold up the rest.
            connect_args={
                "connect_timeout": 10,
                "options": "-c statement_timeout=60000 -c lock_timeout=30000",
            },
        )
        self._sessions = sessionmaker(self.engine, expire_on_commit=False)

    @contextmanager
    def begin(self) -> Iterator[Session]:
        """One transaction: committed at the end, rolled back on an error."""
        with self._sessions() as session, session.begin():
            yield session

    async def run[T](self, work: Callable[[Session], T]) -> T:
        """One transaction, off the event loop."""

        def transaction() -> T:
            with self.begin() as session:
                return work(session)

        return await to_its_end(transaction)

    def close(self) -> None:
        self.engine.dispose()


def lock_user(session: Session, user_id: UUID) -> None:
    """One at a time for what is written for a user, to the end of the transaction. So numbers
    drawn from a sequence are committed in their order, and whoever reads on from the last
    number seen misses none.

    It has to be the first thing a transaction does: taken after a row, two could wait for
    each other. Nobody may ask the model while holding it."""
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:id, 0))"), {"id": str(user_id)}
    )
