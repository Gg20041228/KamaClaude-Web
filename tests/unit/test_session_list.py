from pathlib import Path

from kama_claude.core.session.model import Session
from kama_claude.core.session.store import SessionStore


# 功能：验证 session 列表按 updated_at 倒序返回
# 设计：在临时目录写入两个不同时间的元数据，避免依赖真实用户会话
def test_list_sessions_orders_by_updated_at(tmp_path: Path) -> None:
    store = SessionStore(tmp_path)
    older = Session("sess-old", "chat", "active", "Old", "2026-01-01", "2026-01-02")
    newer = Session("sess-new", "chat", "waiting_for_input", "New", "2026-01-01", "2026-01-03")
    store.write_meta(older)
    store.write_meta(newer)

    assert [item.id for item in store.list_sessions()] == ["sess-new", "sess-old"]


# 功能：验证损坏的 session 元数据不会导致整个列表接口失败
# 设计：将合法与非法 meta.json 放在同一根目录，断言存储层仅返回可解析数据
def test_list_sessions_skips_broken_metadata(tmp_path: Path) -> None:
    store = SessionStore(tmp_path)
    store.write_meta(Session("sess-ok", "chat", "active", "OK", "2026-01-01", "2026-01-01"))
    broken = tmp_path / "sess-broken"
    broken.mkdir()
    (broken / "meta.json").write_text("not-json", encoding="utf-8")

    assert [item.id for item in store.list_sessions()] == ["sess-ok"]
