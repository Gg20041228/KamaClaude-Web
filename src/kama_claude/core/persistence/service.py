from __future__ import annotations

import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Literal

from kama_claude.core.persistence.models import MessageRow, RunRow, SessionRow
from kama_claude.core.persistence.unit_of_work import SqlAlchemyUnitOfWork

if TYPE_CHECKING:
    from kama_claude.core.session.model import Session

RunFinalStatus = Literal["success", "failed"]
MessageInput = tuple[str, str | list[dict[str, Any]]]


class PersistenceError(RuntimeError):
    pass


class SessionNotFoundError(PersistenceError):
    pass


class SessionClosedError(PersistenceError):
    pass


class SessionBusyError(PersistenceError):
    pass


class RunNotFoundError(PersistenceError):
    pass


class RunAlreadyFinishedError(PersistenceError):
    pass


@dataclass(frozen=True)
class RunStart:
    session_id: str
    run_id: str
    user_message_id: str
    sequence: int


@dataclass(frozen=True)
class PersistedSession:
    id: str
    mode: str
    status: str
    title: str
    workspace_path: str
    created_at: str
    updated_at: str
    run_ids: list[str]


class SessionPersistenceService:
    """Application-level transaction boundaries for one agent run."""

    def __init__(self, uow_factory: Callable[[], SqlAlchemyUnitOfWork]) -> None:
        self._uow_factory = uow_factory

    async def create_session(self, session: Session) -> None:
        async with self._uow_factory() as uow:
            uow.sessions.add(
                SessionRow(
                    id=session.id,
                    mode=session.mode,
                    status=session.status,
                    title=session.title,
                    workspace_path=session.workspace_path,
                    created_at=datetime.fromisoformat(session.created_at),
                    updated_at=datetime.fromisoformat(session.updated_at),
                )
            )
            await uow.commit()

    async def get_session(self, session_id: str) -> PersistedSession | None:
        async with self._uow_factory() as uow:
            row = await uow.sessions.get(session_id)
            if row is None:
                return None
            run_ids = list(await uow.runs.list_ids(session_id))
            return _to_persisted_session(row, run_ids)

    async def list_sessions(self, *, limit: int = 100) -> list[PersistedSession]:
        async with self._uow_factory() as uow:
            rows = await uow.sessions.list_recent(limit=limit)
            result: list[PersistedSession] = []
            for row in rows:
                run_ids = list(await uow.runs.list_ids(row.id))
                result.append(_to_persisted_session(row, run_ids))
            return result

    async def get_messages(self, session_id: str) -> list[dict[str, Any]]:
        async with self._uow_factory() as uow:
            if await uow.sessions.get(session_id) is None:
                raise SessionNotFoundError(session_id)
            rows = await uow.messages.list_for_session(session_id)
            return [{"role": row.role, "content": row.content} for row in rows]

    async def close_session(self, session_id: str) -> None:
        async with self._uow_factory() as uow:
            session = await uow.sessions.get(session_id, for_update=True)
            if session is None:
                raise SessionNotFoundError(session_id)
            if await uow.runs.has_running(session_id):
                raise SessionBusyError(session_id)
            session.status = "closed"
            session.version += 1
            session.updated_at = datetime.now(UTC)
            await uow.commit()

    async def replace_messages(
        self,
        session_id: str,
        messages: Sequence[MessageInput],
    ) -> None:
        async with self._uow_factory() as uow:
            session = await uow.sessions.get(session_id, for_update=True)
            if session is None:
                raise SessionNotFoundError(session_id)
            if await uow.runs.has_running(session_id):
                raise SessionBusyError(session_id)
            await uow.messages.delete_for_session(session_id)
            now = datetime.now(UTC)
            rows = [
                MessageRow(
                    id=_new_message_id(),
                    session_id=session_id,
                    run_id=None,
                    sequence=index,
                    role=role,
                    content=content,
                    created_at=now,
                )
                for index, (role, content) in enumerate(messages, start=1)
            ]
            uow.messages.add_all(rows)
            session.next_message_sequence = len(rows) + 1
            session.version += 1
            session.updated_at = now
            await uow.commit()

    async def begin_run(
        self,
        *,
        session_id: str,
        run_id: str,
        goal: str,
        user_content: str,
        title_from_message: str | None = None,
    ) -> RunStart:
        async with self._uow_factory() as uow:
            session = await uow.sessions.get(session_id, for_update=True)
            if session is None:
                raise SessionNotFoundError(session_id)
            if session.status == "closed":
                raise SessionClosedError(session_id)
            if await uow.runs.has_running(session_id):
                raise SessionBusyError(session_id)

            sequence = session.next_message_sequence
            message_id = _new_message_id()
            now = datetime.now(UTC)

            session.next_message_sequence += 1
            session.status = "active"
            if title_from_message is not None and (
                not session.title or session.title == "New exploration"
            ):
                session.title = title_from_message[:40]
            session.version += 1
            session.updated_at = now
            run = RunRow(
                id=run_id,
                session_id=session_id,
                status="running",
                goal=goal,
                started_at=now,
                created_at=now,
                updated_at=now,
            )
            uow.runs.add(run)
            # MessageRow only carries the FK value and has no ORM relationship to RunRow.
            # Flush the parent explicitly so PostgreSQL can validate the message FK.
            await uow.flush()
            uow.messages.add(
                MessageRow(
                    id=message_id,
                    session_id=session_id,
                    run_id=run_id,
                    sequence=sequence,
                    role="user",
                    content=user_content,
                    created_at=now,
                )
            )
            await uow.flush()
            await uow.commit()
            return RunStart(session_id, run_id, message_id, sequence)

    async def finish_run(
        self,
        *,
        run_id: str,
        status: RunFinalStatus,
        result: str,
        reason: str | None,
        messages: Sequence[MessageInput],
    ) -> None:
        async with self._uow_factory() as uow:
            run_snapshot = await uow.runs.get(run_id)
            if run_snapshot is None:
                raise RunNotFoundError(run_id)

            session = await uow.sessions.get(run_snapshot.session_id, for_update=True)
            if session is None:
                raise SessionNotFoundError(run_snapshot.session_id)
            run = await uow.runs.get(run_id, for_update=True)
            if run is None:
                raise RunNotFoundError(run_id)
            if run.status != "running":
                raise RunAlreadyFinishedError(run_id)

            now = datetime.now(UTC)
            rows: list[MessageRow] = []
            for role, content in messages:
                rows.append(
                    MessageRow(
                        id=_new_message_id(),
                        session_id=session.id,
                        run_id=run.id,
                        sequence=session.next_message_sequence,
                        role=role,
                        content=content,
                        created_at=now,
                    )
                )
                session.next_message_sequence += 1

            uow.messages.add_all(rows)
            run.status = status
            run.result = result
            run.reason = reason
            run.finished_at = now
            run.updated_at = now
            session.status = "closed" if session.mode == "one_shot" else "waiting_for_input"
            session.version += 1
            session.updated_at = now
            await uow.flush()
            await uow.commit()


def _new_message_id() -> str:
    return f"msg-{uuid.uuid4().hex}"


def _to_persisted_session(row: SessionRow, run_ids: list[str]) -> PersistedSession:
    return PersistedSession(
        id=row.id,
        mode=row.mode,
        status=row.status,
        title=row.title,
        workspace_path=row.workspace_path,
        created_at=row.created_at.isoformat(),
        updated_at=row.updated_at.isoformat(),
        run_ids=run_ids,
    )
