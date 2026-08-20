from __future__ import annotations

from types import TracebackType

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from kama_claude.core.persistence.repositories import (
    MessageRepository,
    RunRepository,
    SessionRepository,
)


class SqlAlchemyUnitOfWork:
    """Own one AsyncSession and one transaction boundary."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory
        self._db: AsyncSession | None = None
        self.sessions: SessionRepository
        self.runs: RunRepository
        self.messages: MessageRepository

    async def __aenter__(self) -> SqlAlchemyUnitOfWork:
        self._db = self._session_factory()
        self.sessions = SessionRepository(self._db)
        self.runs = RunRepository(self._db)
        self.messages = MessageRepository(self._db)
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        if self._db is None:
            return
        try:
            if self._db.in_transaction():
                await self._db.rollback()
        finally:
            await self._db.close()
            self._db = None

    async def flush(self) -> None:
        await self._require_db().flush()

    async def commit(self) -> None:
        await self._require_db().commit()

    async def rollback(self) -> None:
        await self._require_db().rollback()

    def _require_db(self) -> AsyncSession:
        if self._db is None:
            raise RuntimeError("unit of work has not been entered")
        return self._db
