from __future__ import annotations

from pathlib import Path

import pytest

from kama_claude.core.bus.envelope import HandlerError
from kama_claude.core.events.bus import EventBus
from kama_claude.core.runner import RunOutcome
from kama_claude.core.session.manager import (
    INVALID_WORKSPACE,
    SESSION_CLOSED,
    SESSION_NOT_FOUND,
    SessionManager,
)
from kama_claude.core.session.model import Session
from kama_claude.core.session.store import SessionStore


class _Runner:
    # 模拟 AgentRunner，将 run 新消息写入 thread 后返回成功
    async def run_and_capture(
        self,
        goal: str,
        *,
        run_id: str | None = None,
        session: Session | None = None,
        store: SessionStore | None = None,
        system_prompt_override: str | None = None,
        tool_whitelist: list[str] | None = None,
    ) -> RunOutcome:
        assert run_id is not None
        assert session is not None
        assert store is not None
        store.append_messages(
            session.id,
            [{"role": "assistant", "content": [{"type": "text", "text": f"done {goal}"}]}],
            run_id,
        )
        return RunOutcome(status="success", result="done", reason=None)


# 功能：验证 create 会创建 active session、写入 meta 并发布 session.created 事件
# 设计：用真实 SessionStore + EventBus 收集事件，覆盖 manager 与 store/bus 的协作边界
async def test_create_session_writes_meta_and_event(tmp_path: Path) -> None:
    events: list[object] = []
    bus = EventBus()

    async def collect(event: object) -> None:
        events.append(event)

    bus.subscribe(collect)
    store = SessionStore(tmp_path)
    manager = SessionManager(store, lambda: _Runner(), bus)  # type: ignore[arg-type]

    session = await manager.create("chat", "title")

    assert session.status == "active"
    assert store.read_meta(session.id).title == "title"
    assert [e.type for e in events] == ["session.created"]  # type: ignore[attr-defined]


# 功能：验证创建 session 时会解析并持久化工作区路径
# 设计：使用真实临时目录，同时断言内存对象和 meta.json 保持一致
async def test_create_session_persists_workspace(tmp_path: Path) -> None:
    store = SessionStore(tmp_path / "sessions")
    workspace = tmp_path / "project"
    workspace.mkdir()
    manager = SessionManager(store, lambda: _Runner(), EventBus())  # type: ignore[arg-type]

    session = await manager.create("chat", workspace_path=str(workspace))

    assert session.workspace_path == str(workspace.resolve())
    assert store.read_meta(session.id).workspace_path == str(workspace.resolve())


# 功能：验证空标题 session 在首条消息后自动更新标题
# 设计：创建无标题会话并发送长消息，断言持久化标题取前 40 个字符
async def test_first_message_updates_empty_title(tmp_path: Path) -> None:
    store = SessionStore(tmp_path)
    manager = SessionManager(store, lambda: _Runner(), EventBus())  # type: ignore[arg-type]
    session = await manager.create("chat", title="")
    content = "请帮我实现一个自动更新标题的完整项目，并且这句话需要超过四十个字符"

    await manager.send_message(session.id, content)

    assert store.read_meta(session.id).title == content[:40]


# 功能：验证历史 New exploration 会话会从首条用户消息修复标题
# 设计：直接构造旧元数据与 thread，调用列表时验证兼容迁移与落盘
async def test_list_sessions_repairs_legacy_default_title(tmp_path: Path) -> None:
    store = SessionStore(tmp_path)
    manager = SessionManager(store, lambda: _Runner(), EventBus())  # type: ignore[arg-type]
    session = await manager.create("chat", title="New exploration")
    store.append_message(session.id, "user", "写一个贪吃蛇小游戏")

    listed = await manager.list_sessions()

    assert listed[0].title == "写一个贪吃蛇小游戏"
    assert store.read_meta(session.id).title == "写一个贪吃蛇小游戏"


# 功能：验证 session 创建拒绝不存在的工作区
# 设计：传入临时目录下未创建的子路径，断言返回独立协议错误码
async def test_create_session_rejects_missing_workspace(tmp_path: Path) -> None:
    manager = SessionManager(SessionStore(tmp_path), lambda: _Runner(), EventBus())  # type: ignore[arg-type]

    with pytest.raises(HandlerError) as exc:
        await manager.create("chat", workspace_path=str(tmp_path / "missing"))

    assert exc.value.code == INVALID_WORKSPACE


# 功能：验证 restricted SessionManager 忽略空请求并固定使用配置工作区
# 设计：不传 workspace_path，确认服务端配置而非浏览器决定最终工作区
async def test_restricted_session_defaults_to_fixed_workspace(tmp_path: Path) -> None:
    workspace = tmp_path / "restricted"
    workspace.mkdir()
    manager = SessionManager(
        SessionStore(tmp_path / "sessions"),
        lambda: _Runner(),
        EventBus(),
        fixed_workspace=str(workspace),
    )  # type: ignore[arg-type]

    session = await manager.create("chat")

    assert session.workspace_path == str(workspace.resolve())


# 功能：验证 restricted SessionManager 拒绝浏览器指定其他真实目录
# 设计：同时创建允许目录和攻击者请求目录，证明校验不是简单的路径存在性检查
async def test_restricted_session_rejects_other_workspace(tmp_path: Path) -> None:
    workspace = tmp_path / "restricted"
    other = tmp_path / "other"
    workspace.mkdir()
    other.mkdir()
    manager = SessionManager(
        SessionStore(tmp_path / "sessions"),
        lambda: _Runner(),
        EventBus(),
        fixed_workspace=str(workspace),
    )  # type: ignore[arg-type]

    with pytest.raises(HandlerError) as exc:
        await manager.create("chat", workspace_path=str(other))

    assert exc.value.code == INVALID_WORKSPACE
    assert "restricted deployment" in str(exc.value)


# 功能：验证 chat session 处理一条消息后进入 waiting_for_input，并保留 user/assistant thread
# 设计：mock runner 主动追加 assistant 消息，确认 send_message 负责 user 消息、状态流转和 run_id 记录
async def test_send_message_chat_enters_waiting_and_writes_thread(tmp_path: Path) -> None:
    store = SessionStore(tmp_path)
    manager = SessionManager(store, lambda: _Runner(), EventBus())  # type: ignore[arg-type]
    session = await manager.create("chat")

    run_id = await manager.send_message(session.id, "hello")

    loaded = store.read_meta(session.id)
    assert loaded.status == "waiting_for_input"
    assert loaded.run_ids == [run_id]
    messages = store.read_messages(session.id)
    assert messages[0] == {"role": "user", "content": "hello"}
    assert messages[1]["role"] == "assistant"


# 功能：验证 one_shot session 在单次消息完成后自动 closed
# 设计：复用 mock runner 的成功路径，聚焦 mode 对最终状态的影响，保证 kama run 的统一路径正确
async def test_one_shot_auto_closes(tmp_path: Path) -> None:
    store = SessionStore(tmp_path)
    manager = SessionManager(store, lambda: _Runner(), EventBus())  # type: ignore[arg-type]
    session = await manager.create("one_shot")

    await manager.send_message(session.id, "hello")

    assert store.read_meta(session.id).status == "closed"


# 功能：验证不存在的 session_id 返回 session_not_found 错误码
# 设计：直接调用 get_history 的查找路径，断言 HandlerError code，覆盖 IPC handler 可结构化返回错误
async def test_missing_session_raises_handler_error(tmp_path: Path) -> None:
    manager = SessionManager(SessionStore(tmp_path), lambda: _Runner(), EventBus())  # type: ignore[arg-type]
    with pytest.raises(HandlerError) as exc:
        await manager.get_history("missing")
    assert exc.value.code == SESSION_NOT_FOUND


# 功能：验证 closed session 不能继续 send_message
# 设计：先显式 close，再发送消息，断言 session_closed 错误码，覆盖状态机拒绝路径
async def test_closed_session_rejects_message(tmp_path: Path) -> None:
    store = SessionStore(tmp_path)
    manager = SessionManager(store, lambda: _Runner(), EventBus())  # type: ignore[arg-type]
    session = await manager.create("chat")
    await manager.close(session.id)

    with pytest.raises(HandlerError) as exc:
        await manager.send_message(session.id, "again")
    assert exc.value.code == SESSION_CLOSED
