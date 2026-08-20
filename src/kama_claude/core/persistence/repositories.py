from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy import Select, delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from kama_claude.core.persistence.models import MessageRow, RunRow, SessionRow


class SessionRepository:
    def __init__(self, db: AsyncSession) -> None:
        self._db = db

    def add(self, row: SessionRow) -> None:
        self._db.add(row)

    async def get(self, session_id: str, *, for_update: bool = False) -> SessionRow | None:
        stmt: Select[tuple[SessionRow]] = select(SessionRow).where(SessionRow.id == session_id)
        if for_update:
            stmt = stmt.with_for_update()
        result = await self._db.execute(stmt)
        return result.scalar_one_or_none()

    async def list_recent(self, *, limit: int = 100) -> Sequence[SessionRow]:
        stmt = select(SessionRow).order_by(SessionRow.updated_at.desc()).limit(limit)
        return (await self._db.scalars(stmt)).all()


class RunRepository:
    def __init__(self, db: AsyncSession) -> None:
        self._db = db

    def add(self, row: RunRow) -> None:
        self._db.add(row)

    async def get(self, run_id: str, *, for_update: bool = False) -> RunRow | None:
        stmt: Select[tuple[RunRow]] = select(RunRow).where(RunRow.id == run_id)
        if for_update:
            stmt = stmt.with_for_update()
        result = await self._db.execute(stmt)
        return result.scalar_one_or_none()

    async def has_running(self, session_id: str) -> bool:
        stmt = (
            select(RunRow.id)
            .where(RunRow.session_id == session_id, RunRow.status == "running")
            .limit(1)
        )
        return await self._db.scalar(stmt) is not None

    async def list_ids(self, session_id: str) -> Sequence[str]:
        stmt = (
            select(RunRow.id)
            .where(RunRow.session_id == session_id)
            .order_by(RunRow.created_at)
        )
        return (await self._db.scalars(stmt)).all()


class MessageRepository:
    def __init__(self, db: AsyncSession) -> None:
        self._db = db

    def add(self, row: MessageRow) -> None:
        self._db.add(row)

    def add_all(self, rows: Sequence[MessageRow]) -> None:
        self._db.add_all(rows)

    async def list_for_session(self, session_id: str) -> Sequence[MessageRow]:
        stmt = (
            select(MessageRow)
            .where(MessageRow.session_id == session_id)
            .order_by(MessageRow.sequence)
        )
        return (await self._db.scalars(stmt)).all()

    async def delete_for_session(self, session_id: str) -> None:
        await self._db.execute(delete(MessageRow).where(MessageRow.session_id == session_id))
