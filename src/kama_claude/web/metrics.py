from __future__ import annotations

from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram


class GatewayMetrics:
    # 创建独立注册表，避免测试和多应用实例之间发生指标名冲突
    def __init__(self) -> None:
        self.registry = CollectorRegistry()
        self.http_requests = Counter(
            "kamaclaude_http_requests_total",
            "HTTP requests handled by the Web gateway.",
            ("method", "path", "status"),
            registry=self.registry,
        )
        self.http_duration = Histogram(
            "kamaclaude_http_request_duration_seconds",
            "HTTP request latency in the Web gateway.",
            ("method", "path"),
            registry=self.registry,
        )
        self.websocket_connections = Counter(
            "kamaclaude_websocket_connections_total",
            "WebSocket connections accepted by the Web gateway.",
            registry=self.registry,
        )
        self.websocket_active = Gauge(
            "kamaclaude_websocket_connections_active",
            "Currently active WebSocket connections.",
            registry=self.registry,
        )
        self.commands = Counter(
            "kamaclaude_gateway_commands_total",
            "Commands forwarded from WebSocket clients to Core.",
            ("method", "status"),
            registry=self.registry,
        )
        self.command_duration = Histogram(
            "kamaclaude_gateway_command_duration_seconds",
            "Core command round-trip latency observed by the Web gateway.",
            ("method",),
            registry=self.registry,
        )
        self.events = Counter(
            "kamaclaude_core_events_forwarded_total",
            "Core events forwarded to WebSocket clients.",
            ("event_type",),
            registry=self.registry,
        )
        self.runs = Counter(
            "kamaclaude_runs_forwarded_total",
            "Completed runs observed by the Web gateway.",
            ("status",),
            registry=self.registry,
        )
        self.tools = Counter(
            "kamaclaude_tool_calls_forwarded_total",
            "Completed tool calls observed by the Web gateway.",
            ("tool_name", "status"),
            registry=self.registry,
        )
        self.llm_tokens = Counter(
            "kamaclaude_llm_tokens_forwarded_total",
            "LLM token usage observed by the Web gateway.",
            ("direction",),
            registry=self.registry,
        )

    # 记录一个 Core 事件，并提取 Run、工具和 Token 业务指标
    def observe_event(self, event: dict[str, object]) -> None:
        event_type = str(event.get("type", "unknown"))
        self.events.labels(event_type=event_type).inc()
        if event_type == "run.finished":
            self.runs.labels(status=str(event.get("status", "unknown"))).inc()
        elif event_type in {"tool.call_finished", "tool.call_failed"}:
            status = "success" if event_type == "tool.call_finished" else "failed"
            self.tools.labels(
                tool_name=str(event.get("tool_name", "unknown")), status=status
            ).inc()
        elif event_type == "llm.usage":
            input_tokens = event.get("input_tokens", 0)
            output_tokens = event.get("output_tokens", 0)
            self.llm_tokens.labels(direction="input").inc(
                int(input_tokens) if isinstance(input_tokens, (int, float, str)) else 0
            )
            self.llm_tokens.labels(direction="output").inc(
                int(output_tokens) if isinstance(output_tokens, (int, float, str)) else 0
            )


# 将任意前端资源路径归一化，避免 Prometheus 产生无限 path 标签
def normalized_http_path(path: str) -> str:
    if path in {"/api/health", "/metrics"}:
        return path
    if path.startswith("/assets/"):
        return "/assets/*"
    return "/frontend"
