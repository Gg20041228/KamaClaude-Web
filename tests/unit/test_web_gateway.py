import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from kama_claude.web.app import WebCommand, create_app
from kama_claude.web.metrics import GatewayMetrics, normalized_http_path


# 功能：验证 WebSocket 命令协议保留请求 ID、方法和参数
# 设计：直接校验网关边界模型，使测试不需要启动真实 Core 或端口
def test_web_command_validates_protocol_message() -> None:
    command = WebCommand.model_validate(
        {"kind": "command", "id": "req-1", "method": "session.list", "params": {}}
    )

    assert command.id == "req-1"
    assert command.method == "session.list"


# 功能：验证 WebSocket 协议拒绝空方法名
# 设计：仅改变 method 边界值，确认非法命令在进入 IPC 前就被拦截
def test_web_command_rejects_empty_method() -> None:
    with pytest.raises(ValidationError):
        WebCommand.model_validate(
            {"kind": "command", "id": "req-1", "method": "", "params": {}}
        )


# 功能：验证 FastAPI 暴露 Prometheus 文本端点并记录自身 HTTP 请求
# 设计：使用 TestClient 请求两次 metrics，第二次响应应包含第一次请求产生的计数样本
def test_metrics_endpoint_exposes_prometheus_text() -> None:
    with TestClient(create_app()) as client:
        first = client.get("/metrics")
        second = client.get("/metrics")

    assert first.status_code == 200
    assert "text/plain" in first.headers["content-type"]
    assert "kamaclaude_http_requests_total" in second.text
    assert 'path="/metrics"' in second.text


# 功能：验证 Core 事件能够转换为低基数的 Run、工具和 Token 指标
# 设计：直接向独立注册表喂入三种事件，再抓取文本断言标签和值，避免依赖真实 WebSocket
def test_gateway_metrics_observes_business_events() -> None:
    metrics = GatewayMetrics()
    metrics.observe_event({"type": "run.finished", "status": "success", "run_id": "r-1"})
    metrics.observe_event(
        {"type": "tool.call_finished", "tool_name": "read_file", "run_id": "r-1"}
    )
    metrics.observe_event(
        {"type": "llm.usage", "input_tokens": 120, "output_tokens": 30, "run_id": "r-1"}
    )

    from prometheus_client import generate_latest

    output = generate_latest(metrics.registry).decode()
    assert 'kamaclaude_runs_forwarded_total{status="success"} 1.0' in output
    assert (
        'kamaclaude_tool_calls_forwarded_total{status="success",tool_name="read_file"} 1.0'
        in output
    )
    assert 'kamaclaude_llm_tokens_forwarded_total{direction="input"} 120.0' in output
    assert "run_id" not in output


# 功能：验证任意前端路径会被归一化而不会成为高基数 Prometheus 标签
# 设计：覆盖 API、静态资源和 SPA 动态路径，防止用户输入进入 path 标签
def test_normalized_http_path_bounds_label_cardinality() -> None:
    assert normalized_http_path("/api/health") == "/api/health"
    assert normalized_http_path("/assets/index.js") == "/assets/*"
    assert normalized_http_path("/session/user-controlled-value") == "/frontend"
