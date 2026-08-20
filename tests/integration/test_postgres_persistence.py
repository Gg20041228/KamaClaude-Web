from __future__ import annotations

import asyncio
import os
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from kama_claude.core.events.bus import EventBus
from kama_claude.core.persistence.engine import create_engine, create_session_factory
from kama_claude.core.persistence.models import MessageRow, RunRow, SessionRow
from kama_claude.core.persistence.service import (
    SessionBusyError,
    SessionPersistenceService,
)
from kama_claude.core.persistence.unit_of_work import SqlAlchemyUnitOfWork
from kama_claude.core.runner import RunOutcome
from kama_claude.core.session.manager import SessionManager
from kama_claude.core.session.store import SessionStore

pytestmark = pytest.mark.integration


@pytest_asyncio.fixture
async def database() -> AsyncIterator[
    tuple[AsyncEngine, async_sessionmaker[AsyncSession], SessionPersistenceService]
]:
    url = os.environ.get("KAMA_DATABASE_URL")
    if not url:
        pytest.skip("KAMA_DATABASE_URL is required")
    engine = create_engine(url)
    factory = create_session_factory(engine)
    service = SessionPersistenceService(lambda: SqlAlchemyUnitOfWork(factory))
    try:
        yield engine, factory, service
    finally:
        await engine.dispose()


async def _create_session(
    factory: async_sessionmaker[AsyncSession], session_id: str
) -> None:
    now = datetime.now(UTC)
    async with factory.begin() as db:
        db.add(
            SessionRow(
                id=session_id,
                mode="chat",
                status="active",
                title="PostgreSQL integration test",
                workspace_path="/tmp",
                created_at=now,
                updated_at=now,
            )
        )


async def _cleanup(factory: async_sessionmaker[AsyncSession], session_id: str) -> None:
    async with factory.begin() as db:
        await db.execute(delete(SessionRow).where(SessionRow.id == session_id))


async def test_begin_and_finish_run_are_persisted(
    database: tuple[AsyncEngine, async_sessionmaker[AsyncSession], SessionPersistenceService],
) -> None:
    _, factory, service = database
    session_id = f"test-session-{uuid.uuid4().hex}"
    run_id = f"test-run-{uuid.uuid4().hex}"
    await _create_session(factory, session_id)
    try:
        started = await service.begin_run(
            session_id=session_id,
            run_id=run_id,
            goal="read the repository",
            user_content="请分析项目",
        )
        assert started.sequence == 1

        await service.finish_run(
            run_id=run_id,
            status="success",
            result="分析完成",
            reason=None,
            messages=[("assistant", "分析完成")],
        )

        async with factory() as db:
            session = await db.get(SessionRow, session_id)
            run = await db.get(RunRow, run_id)
            message_rows = (
                await db.scalars(
                    select(MessageRow)
                    .where(MessageRow.session_id == session_id)
                    .order_by(MessageRow.sequence)
                )
            ).all()
            assert session is not None
            assert session.status == "waiting_for_input"
            assert session.next_message_sequence == 3
            assert run is not None
            assert run.status == "success"
            assert len(message_rows) == 2
    finally:
        await _cleanup(factory, session_id)


async def test_concurrent_begin_run_allows_only_one_running_run(
    database: tuple[AsyncEngine, async_sessionmaker[AsyncSession], SessionPersistenceService],
) -> None:
    _, factory, service = database
    session_id = f"test-session-{uuid.uuid4().hex}"
    run_ids = [f"test-run-{uuid.uuid4().hex}" for _ in range(2)]
    await _create_session(factory, session_id)
    try:
        results = await asyncio.gather(
            *[
                service.begin_run(
                    session_id=session_id,
                    run_id=run_id,
                    goal="concurrent test",
                    user_content="hello",
                )
                for run_id in run_ids
            ],
            return_exceptions=True,
        )
        successes = [result for result in results if not isinstance(result, BaseException)]
        busy_errors = [result for result in results if isinstance(result, SessionBusyError)]
        assert len(successes) == 1
        assert len(busy_errors) == 1
    finally:
        await _cleanup(factory, session_id)


async def test_session_manager_uses_postgres_for_session_and_messages(
    database: tuple[AsyncEngine, async_sessionmaker[AsyncSession], SessionPersistenceService],
    tmp_path: Path,
) -> None:
    _, factory, service = database

    class CapturingRunner:
        def __init__(self) -> None:
            self.history: list[dict[str, object]] | None = None

        async def run_and_capture(
            self,
            goal: str,
            **kwargs: Any,
        ) -> RunOutcome:
            self.history = kwargs["history"]
            assert kwargs["persist_messages"] is False
            return RunOutcome(
                status="success",
                result="done",
                reason=None,
                new_messages=[{"role": "assistant", "content": "done"}],
            )

    runner = CapturingRunner()
    artifact_store = SessionStore(tmp_path / "artifacts")
    manager = SessionManager(
        artifact_store,
        lambda: runner,  # type: ignore[arg-type]
        EventBus(),
        persistence=service,
    )
    session = await manager.create("chat", title="", workspace_path=str(tmp_path))
    try:
        run_id = await manager.send_message(session.id, "hello postgres")
        history = await manager.get_history(session.id)
        listed = await manager.list_sessions()

        assert runner.history == [{"role": "user", "content": "hello postgres"}]
        assert history == [
            {"role": "user", "content": "hello postgres"},
            {"role": "assistant", "content": "done"},
        ]
        assert listed[0].run_ids == [run_id]
        assert listed[0].title == "hello postgres"
        assert not (artifact_store.session_dir(session.id) / "meta.json").exists()
        assert not (artifact_store.session_dir(session.id) / "thread.jsonl").exists()
    finally:
        await _cleanup(factory, session.id)
