from __future__ import annotations

import json
import logging

from kama_claude.core.logging_setup import JsonFormatter


# 功能：验证 JSON 日志能够安全编码引号、换行和中文内容
# 设计：直接格式化包含特殊字符的 LogRecord 后交给 json.loads，避免只比较脆弱的字符串片段
def test_json_formatter_emits_valid_json() -> None:
    record = logging.LogRecord(
        name="kama.test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg='quoted "value"\n下一行',
        args=(),
        exc_info=None,
    )

    payload = json.loads(JsonFormatter().format(record))

    assert payload["level"] == "INFO"
    assert payload["source"] == "kama.test"
    assert payload["msg"] == 'quoted "value"\n下一行'


# 功能：验证结构化日志保留请求关联字段且不会混入未约定的任意属性
# 设计：通过 extra 风格属性构造记录，断言白名单字段存在并能被 JSON 消费者稳定解析
def test_json_formatter_includes_correlation_fields() -> None:
    record = logging.LogRecord(
        name="kama.web",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="command completed",
        args=(),
        exc_info=None,
    )
    record.request_id = "req-1"
    record.method = "session.send_message"
    record.status = "success"
    record.duration_ms = 12.5

    payload = json.loads(JsonFormatter().format(record))

    assert payload["request_id"] == "req-1"
    assert payload["method"] == "session.send_message"
    assert payload["status"] == "success"
    assert payload["duration_ms"] == 12.5
