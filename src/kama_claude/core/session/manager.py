from __future__ import annotations

import asyncio
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from kama_claude.core.bus.envelope import HandlerError
from kama_claude.core.bus.events import (
    SessionClosedEvent,
    SessionCreatedEvent,
    SessionMessageReceivedEvent,
    SessionResumedEvent,
    SessionWaitingForInputEvent,
    SkillInvokedEvent,
)
from kama_claude.core.events.bus import EventBus
from kama_claude.core.persistence.service import (
    PersistedSession,
    SessionBusyError,
    SessionClosedError,
    SessionNotFoundError,
    SessionPersistenceService,
)
from kama_claude.core.runs import new_run_id
from kama_claude.core.session.model import Session, SessionMode
from kama_claude.core.session.store import SessionStore
from kama_claude.core.skills.loader import SkillLoader

if TYPE_CHECKING:
    from kama_claude.core.llm.base import LLMProvider
    from kama_claude.core.runner import AgentRunner

SESSION_NOT_FOUND = -32010
SESSION_CLOSED = -32011
SESSION_BUSY = -32012
INVALID_WORKSPACE = -32013


# 返回当前 UTC 时间的 ISO 8601 字符串
def _now() -> str:
    return datetime.now(UTC).isoformat()


class SessionManager:
    # 初始化会话管理器，接入文件存储、runner 工厂、事件总线和可选的 LLM provider（用于手动压缩）
    def __init__(
        self,
        store: SessionStore,
        runner_factory: Callable[[], AgentRunner],
        bus: EventBus,
        provider: LLMProvider | None = None,
        persistence: SessionPersistenceService | None = None,
        fixed_workspace: str = "",
    ) -> None:
        self._store = store
        self._runner_factory = runner_factory
        self._bus = bus
        self._provider = provider
        self._persistence = persistence
        self._fixed_workspace = (
            Path(fixed_workspace).expanduser().resolve(strict=True)
            if fixed_workspace
            else None
        )
        self._sessions: dict[str, Session] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        self._skill_loader = SkillLoader()

    # 创建新 session 并写入 meta.json
    async def create(
        self, mode: SessionMode, title: str = "", workspace_path: str = ""
    ) -> Session:
        requested = workspace_path.strip()
        workspace = (
            Path(requested).expanduser()
            if requested
            else self._fixed_workspace or Path.cwd()
        )
        try:
            workspace = workspace.resolve(strict=True)
        except OSError as exc:
            raise HandlerError(INVALID_WORKSPACE, f"workspace not found: {workspace}") from exc
        if not workspace.is_dir():
            raise HandlerError(INVALID_WORKSPACE, f"workspace is not a directory: {workspace}")
        if self._fixed_workspace is not None and workspace != self._fixed_workspace:
            raise HandlerError(
                INVALID_WORKSPACE,
                f"restricted deployment only allows workspace: {self._fixed_workspace}",
            )
        sid = f"sess-{uuid.uuid4().hex[:12]}"
        ts = _now()
        session = Session(
            id=sid,
            mode=mode,
            status="active",
            title=title,
            created_at=ts,
            updated_at=ts,
            workspace_path=str(workspace),
            run_ids=[],
        )
        self._sessions[sid] = session
        self._locks[sid] = asyncio.Lock()
        if self._persistence is None:
            self._store.write_meta(session)
        else:
            await self._persistence.create_session(session)
        await self._bus.publish(SessionCreatedEvent(session_id=sid, mode=mode, ts=ts))
        return session

    # 合并内存与磁盘状态后返回所有 session
    async def list_sessions(self) -> list[Session]:
        if self._persistence is not None:
            persisted_sessions = await self._persistence.list_sessions()
            db_sessions = [_from_persisted(item) for item in persisted_sessions]
            for session in db_sessions:
                self._sessions[session.id] = session
                self._locks.setdefault(session.id, asyncio.Lock())
            return db_sessions
        file_sessions = {item.id: item for item in self._store.list_sessions()}
        file_sessions.update(self._sessions)
        for session in file_sessions.values():
            self._repair_legacy_title(session)
        return sorted(file_sessions.values(), key=lambda item: item.updated_at, reverse=True)

    # 使用首条用户消息修复历史版本的默认会话标题
    def _repair_legacy_title(self, session: Session) -> None:
        if session.title != "New exploration":
            return
        for message in self._store.read_messages(session.id):
            content = message.get("content")
            if message.get("role") == "user" and isinstance(content, str) and content.strip():
                session.title = content.strip()[:40]
                self._store.write_meta(session)
                return

    # 处理用户消息，追加 thread 并启动一次 agent run
    async def send_message(self, sid: str, content: str, *, run_id: str | None = None) -> str:
        session = await self._get_session(sid)
        lock = self._locks[sid]
        if lock.locked():
            raise HandlerError(SESSION_BUSY, "session busy")

        async with lock:
            if session.status == "closed":
                raise HandlerError(SESSION_CLOSED, "session already closed")

            was_waiting = session.status == "waiting_for_input"

            if self._persistence is None:
                self._store.append_message(sid, "user", content)
            if not session.title or session.title == "New exploration":
                session.title = content[:40]

            run_id = run_id or new_run_id()
            if self._persistence is None:
                session.run_ids.append(run_id)
                session.updated_at = _now()
                self._store.write_meta(session)
            else:
                try:
                    await self._persistence.begin_run(
                        session_id=sid,
                        run_id=run_id,
                        goal=content,
                        user_content=content,
                        title_from_message=content,
                    )
                except SessionNotFoundError:
                    raise HandlerError(SESSION_NOT_FOUND, "session not found") from None
                except SessionClosedError:
                    raise HandlerError(SESSION_CLOSED, "session already closed") from None
                except SessionBusyError:
                    raise HandlerError(SESSION_BUSY, "session busy") from None
                session.run_ids.append(run_id)
                session.status = "active"
                session.updated_at = _now()

            if was_waiting:
                await self._bus.publish(SessionResumedEvent(session_id=sid, ts=_now()))
            await self._bus.publish(
                SessionMessageReceivedEvent(session_id=sid, content=content, ts=_now())
            )

            # Skill 解析：检测 "/" 前缀，展开为系统提示覆盖和工具白名单
            goal = content
            system_prompt_override: str | None = None
            tool_whitelist: list[str] | None = None
            if content.startswith("/"):
                parts = content[1:].split(None, 1)
                skill_name = parts[0]
                arguments = parts[1] if len(parts) > 1 else ""
                skill = self._skill_loader.resolve(skill_name)
                if skill is not None:
                    goal = self._skill_loader.render_prompt(skill, arguments)
                    system_prompt_override = skill.system_prompt_template
                    tool_whitelist = skill.allowed_tools or None
                    await self._bus.publish(
                        SkillInvokedEvent(
                            skill_name=skill_name,
                            arguments=arguments,
                            run_id=run_id,
                            ts=_now(),
                        )
                    )

            runner = self._runner_factory()
            history = (
                await self._persistence.get_messages(sid)
                if self._persistence is not None
                else None
            )
            try:
                if self._persistence is None:
                    outcome = await runner.run_and_capture(
                        goal,
                        run_id=run_id,
                        session=session,
                        store=self._store,
                        system_prompt_override=system_prompt_override,
                        tool_whitelist=tool_whitelist,
                    )
                else:
                    outcome = await runner.run_and_capture(
                        goal,
                        run_id=run_id,
                        session=session,
                        store=self._store,
                        history=history,
                        persist_messages=False,
                        system_prompt_override=system_prompt_override,
                        tool_whitelist=tool_whitelist,
                    )
            except asyncio.CancelledError:
                if self._persistence is not None:
                    await self._persistence.finish_run(
                        run_id=run_id,
                        status="failed",
                        result="",
                        reason="cancelled",
                        messages=[],
                    )
                raise

            session.updated_at = _now()
            if session.mode == "one_shot":
                session.status = "closed"
            else:
                session.status = "waiting_for_input"
            if self._persistence is None:
                self._store.write_meta(session)
            else:
                new_messages = [
                    (str(message["role"]), message["content"])
                    for message in outcome.new_messages
                ]
                await self._persistence.finish_run(
                    run_id=run_id,
                    status="success" if outcome.status == "success" else "failed",
                    result=outcome.result,
                    reason=outcome.reason,
                    messages=new_messages,  # type: ignore[arg-type]
                )
            if session.mode == "one_shot":
                await self._bus.publish(SessionClosedEvent(session_id=sid, ts=session.updated_at))
            else:
                await self._bus.publish(
                    SessionWaitingForInputEvent(
                        session_id=sid,
                        last_run_id=run_id,
                        ts=session.updated_at,
                    )
                )
            return run_id

    # 关闭指定 session 并更新 meta.json
    async def close(self, sid: str) -> None:
        session = await self._get_session(sid)
        lock = self._locks[sid]
        if lock.locked():
            raise HandlerError(SESSION_BUSY, "session busy")
        async with lock:
            session.status = "closed"
            session.updated_at = _now()
            if self._persistence is None:
                self._store.write_meta(session)
            else:
                try:
                    await self._persistence.close_session(sid)
                except SessionBusyError:
                    raise HandlerError(SESSION_BUSY, "session busy") from None
            await self._bus.publish(SessionClosedEvent(session_id=sid, ts=session.updated_at))

    # 手动压缩指定 session 的 thread，将摘要持久化写入 thread.jsonl
    async def compact(self, sid: str, focus: str = "") -> Any:
        await self._get_session(sid)
        lock = self._locks[sid]
        if lock.locked():
            raise HandlerError(SESSION_BUSY, "session busy")
        if self._provider is None:
            raise HandlerError(-32020, "provider not available for compaction")
        async with lock:
            from kama_claude.core.bus.commands import SessionCompactResult
            from kama_claude.core.compact.compactor import Compactor
            messages = (
                await self._persistence.get_messages(sid)
                if self._persistence is not None
                else self._store.read_messages(sid)
            )
            session_dir = self._store.session_dir(sid)
            compactor = Compactor(self._bus, session_dir, sid)
            result = await compactor.compact_messages(messages, self._provider, focus=focus)
            if result is None:
                raise HandlerError(-32021, "compaction failed or not beneficial")
            compacted_messages = [
                {"role": "user", "content": result.summary_text},
                {"role": "assistant", "content": "Understood, I'll continue from this summary."},
            ]
            if self._persistence is None:
                self._store.write_compacted(sid, compacted_messages)
            else:
                await self._persistence.replace_messages(
                    sid,
                    [(str(item["role"]), item["content"]) for item in compacted_messages],
                )
            return SessionCompactResult(
                summary_tokens=result.summary_tokens,
                saved_tokens=max(0, result.original_token_estimate - result.summary_tokens),
            )

    # 读取指定 session 的完整 thread 历史
    async def get_history(self, sid: str) -> list[dict[str, Any]]:
        await self._get_session(sid)
        if self._persistence is not None:
            return await self._persistence.get_messages(sid)
        return self._store.read_messages(sid)

    # 从内存索引取 session，不存在时抛 JSON-RPC 结构化错误
    async def _get_session(self, sid: str) -> Session:
        session = self._sessions.get(sid)
        if session is None:
            if self._persistence is not None:
                persisted = await self._persistence.get_session(sid)
                if persisted is None:
                    raise HandlerError(SESSION_NOT_FOUND, "session not found")
                session = _from_persisted(persisted)
            else:
                try:
                    session = self._store.read_meta(sid)
                except (OSError, ValueError, KeyError):
                    raise HandlerError(SESSION_NOT_FOUND, "session not found") from None
            self._sessions[sid] = session
            self._locks[sid] = asyncio.Lock()
        return session


def _from_persisted(item: PersistedSession) -> Session:
    return Session(
        id=item.id,
        mode=item.mode,  # type: ignore[arg-type]
        status=item.status,  # type: ignore[arg-type]
        title=item.title,
        workspace_path=item.workspace_path,
        created_at=item.created_at,
        updated_at=item.updated_at,
        run_ids=item.run_ids,
    )
