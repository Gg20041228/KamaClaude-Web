from __future__ import annotations

import asyncio
import logging
import os
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal

import uvicorn
from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from pydantic import BaseModel, Field, ValidationError

from kama_claude.core.config import get_config
from kama_claude.core.logging_setup import setup_logging
from kama_claude.core.transport.socket_client import IpcError, SocketClient
from kama_claude.web.metrics import GatewayMetrics, normalized_http_path

logger = logging.getLogger(__name__)


class WebCommand(BaseModel):
    kind: Literal["command"] = "command"
    id: str = Field(min_length=1, max_length=128)
    method: str = Field(min_length=1, max_length=128)
    params: dict[str, Any] = Field(default_factory=dict)


class CoreBridge:
    # 初始化面向单个 WebSocket 客户端的 Core 连接桥
    def __init__(self, websocket: WebSocket, host: str, port: int, metrics: GatewayMetrics) -> None:
        self._websocket = websocket
        self._client = SocketClient(host, port)
        self._reader_task: asyncio.Task[None] | None = None
        self._command_tasks: set[asyncio.Task[None]] = set()
        self._send_lock = asyncio.Lock()
        self._metrics = metrics

    # 连接 Core 并启动 IPC 读循环
    async def connect(self) -> None:
        await self._client.connect()
        self._client.on_event(self._forward_event)
        self._reader_task = asyncio.create_task(self._client.run_event_loop())

    # 将 Core 事件转发给浏览器
    async def _forward_event(self, event: dict[str, Any]) -> None:
        self._metrics.observe_event(event)
        await self._send_json({"kind": "event", "event": event})

    # 串行化 WebSocket 写入以避免多任务并发发送
    async def _send_json(self, payload: dict[str, Any]) -> None:
        async with self._send_lock:
            await self._websocket.send_json(payload)

    # 并发执行命令，使长任务期间仍能处理权限审批
    def dispatch(self, command: WebCommand) -> None:
        task = asyncio.create_task(self._execute(command))
        self._command_tasks.add(task)
        task.add_done_callback(self._command_tasks.discard)

    # 将一条 Web 命令转为 IPC 请求并返回结构化结果
    async def _execute(self, command: WebCommand) -> None:
        started = time.perf_counter()
        status = "success"
        try:
            result = await self._client.send_command(command.method, command.params)
            await self._send_json({"kind": "response", "id": command.id, "result": result})
        except IpcError as exc:
            status = "ipc_error"
            await self._send_json(
                {
                    "kind": "response",
                    "id": command.id,
                    "error": {"code": exc.code, "message": str(exc)},
                }
            )
        except (ConnectionError, RuntimeError) as exc:
            status = "core_unavailable"
            await self._send_json(
                {
                    "kind": "response",
                    "id": command.id,
                    "error": {"code": -32000, "message": str(exc)},
                }
            )
        except Exception:
            status = "internal_error"
            logger.exception(
                "web command failed",
                extra={"request_id": command.id, "method": command.method, "status": status},
            )
            await self._send_json(
                {
                    "kind": "response",
                    "id": command.id,
                    "error": {"code": -32603, "message": "Internal gateway error"},
                }
            )
        finally:
            duration = time.perf_counter() - started
            self._metrics.commands.labels(method=command.method, status=status).inc()
            self._metrics.command_duration.labels(method=command.method).observe(duration)
            logger.info(
                "web command completed",
                extra={
                    "request_id": command.id,
                    "method": command.method,
                    "status": status,
                    "duration_ms": round(duration * 1000, 2),
                },
            )

    # 取消未完成命令并关闭 Core 连接
    async def close(self) -> None:
        for task in list(self._command_tasks):
            task.cancel()
        if self._command_tasks:
            await asyncio.gather(*self._command_tasks, return_exceptions=True)
        if self._reader_task is not None:
            self._reader_task.cancel()
            await asyncio.gather(self._reader_task, return_exceptions=True)
        await self._client.close()


# 构建 FastAPI 应用并挂载可用的前端静态资源
def create_app() -> FastAPI:
    config = get_config()
    metrics = GatewayMetrics()

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        yield

    app = FastAPI(title="KamaClaude Web", version="0.1.0", lifespan=lifespan)
    app.state.metrics = metrics
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def observe_http(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        started = time.perf_counter()
        path = normalized_http_path(request.url.path)
        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
            return response
        finally:
            duration = time.perf_counter() - started
            metrics.http_requests.labels(method=request.method, path=path, status=str(status)).inc()
            metrics.http_duration.labels(method=request.method, path=path).observe(duration)

    @app.get("/metrics", include_in_schema=False)
    def prometheus_metrics() -> Response:
        return Response(generate_latest(metrics.registry), media_type=CONTENT_TYPE_LATEST)

    @app.get("/api/health")
    async def health() -> dict[str, Any]:
        client = SocketClient(config.host, config.port)
        try:
            await client.connect()
            reader = asyncio.create_task(client.run_event_loop())
            result = await asyncio.wait_for(
                client.send_command("core.ping", {"client": "kama-web"}), timeout=2.0
            )
            return {"status": "ok", "core": result}
        except (OSError, TimeoutError):
            return {"status": "degraded", "core": None}
        finally:
            await client.close()
            if "reader" in locals():
                await asyncio.gather(reader, return_exceptions=True)

    @app.websocket("/ws")
    async def websocket_endpoint(websocket: WebSocket) -> None:
        await websocket.accept()
        metrics.websocket_connections.inc()
        metrics.websocket_active.inc()
        bridge = CoreBridge(websocket, config.host, config.port, metrics)
        try:
            await bridge.connect()
            await websocket.send_json({"kind": "ready"})
            while True:
                raw = await websocket.receive_json()
                try:
                    command = WebCommand.model_validate(raw)
                except ValidationError as exc:
                    await websocket.send_json(
                        {
                            "kind": "protocol_error",
                            "message": "Invalid command",
                            "details": exc.errors(),
                        }
                    )
                    continue
                bridge.dispatch(command)
        except WebSocketDisconnect:
            pass
        except OSError as exc:
            await websocket.send_json({"kind": "core_unavailable", "message": str(exc)})
        finally:
            await bridge.close()
            metrics.websocket_active.dec()

    repo_root = Path(__file__).resolve().parents[3]
    dist_dir = Path(os.getenv("KAMA_WEB_DIST", repo_root / "web" / "dist"))
    assets_dir = dist_dir / "assets"
    if assets_dir.exists():
        app.mount("/assets", StaticFiles(directory=assets_dir), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    async def spa(path: str) -> FileResponse:
        requested = dist_dir / path
        if path and requested.is_file() and requested.is_relative_to(dist_dir):
            return FileResponse(requested)
        return FileResponse(dist_dir / "index.html")

    return app


app = create_app()


# 启动 Web 网关和前端静态服务
def run() -> None:
    setup_logging(get_config())
    uvicorn.run(
        "kama_claude.web.app:app",
        host=os.getenv("KAMA_WEB_HOST", "127.0.0.1"),
        port=int(os.getenv("PORT", os.getenv("KAMA_WEB_PORT", "8000"))),
        reload=False,
        log_config=None,
    )
