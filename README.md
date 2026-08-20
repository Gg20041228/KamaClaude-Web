# KamaClaude Web

一个面向开发者的多客户端 AI Agent 工作台。在课程版 KamaClaude Core 的基础上，项目完成了
React/TypeScript Web 控制台、FastAPI WebSocket 网关、PostgreSQL 会话持久化、Docker Compose、
可观测性与安全受限部署等全栈扩展。

> 本仓库是基于 [KamaClaude](https://github.com/youngyangyang04/KamaClaude) 的学习与二次开发项目，
> 不是 Claude Code 的官方实现。原始 Agent Core 的归属与许可证见
> [上游仓库](https://github.com/youngyangyang04/KamaClaude) 和本仓库 [LICENSE](./LICENSE)。

## 架构

```mermaid
flowchart LR
    Browser[React / TypeScript] <-->|WebSocket| Gateway[FastAPI Web Gateway]
    Gateway <-->|JSON-RPC 2.0 + NDJSON/TCP| Core[Python Agent Core]
    Core --> LLM[DeepSeek / Anthropic]
    Core --> Tools[ToolRegistry + PermissionManager]
    Core --> DB[(PostgreSQL)]
    Core --> Events[EventBus / Trace / Metrics]
```

- **Web UI**：负责工作区选择、Session 管理、流式消息、工具卡片和权限审批。
- **Web Gateway**：校验浏览器命令，桥接 WebSocket 与 Core IPC，并转发 Core 事件。
- **Agent Core**：运行 Agent Loop，调用模型与工具，处理权限、上下文、Session 和子 Agent。
- **PostgreSQL**：持久化 Session、Run 与消息；文件目录继续保存事件和运行产物。

## 已实现能力

### Web 全栈链路

- React + TypeScript 单页控制台
- WebSocket 长连接、断线重连和请求 ID 映射
- LLM 流式输出与回复结束状态
- Session 创建、恢复、自动标题和最近工作区
- 工具调用生命周期卡片与权限审批
- 长对话自动滚动和“回到最新消息”交互

### Agent Core

- ReAct 风格 Agent Loop 与多步工具调用
- Pydantic 参数校验、ToolRegistry 和人工权限决策
- 工作区路径隔离与 Session 级并发锁
- Thread、Notes、上下文截断与压缩
- Skills、Subagents 和 MCP 工具接入
- JSON-RPC 2.0、NDJSON/TCP 与事件订阅

### 工程化

- PostgreSQL + SQLAlchemy Async + Alembic
- Docker 多阶段构建与 Docker Compose 三服务编排
- 结构化日志和 Prometheus 指标
- Benchmark 与 Agent Eval 脚本
- Restricted Mode：固定工作区，仅开放 `read_file`、`list_dir`，禁用 MCP
- Render Blueprint 部署配置（公网部署仍需配置域名和 Cloudflare Access）

## 快速启动

### 前置条件

- Docker Desktop 与 Docker Compose
- DeepSeek API Key

### 1. 配置环境变量

```bash
cp .env.example .env
```

在 `.env` 中填写：

```dotenv
DEEPSEEK_API_KEY=your_deepseek_api_key
```

不要提交 `.env`。项目只提交不含真实密钥的 `.env.example`。

### 2. 准备工作区并启动

```bash
mkdir -p workspace
docker compose up -d --build
docker compose ps
```

服务正常后访问：<http://127.0.0.1:8000>

查看日志：

```bash
docker compose logs -f core web
```

停止服务：

```bash
docker compose down
```

PostgreSQL 数据和 Core 数据分别保存在 Docker named volume 中，普通 `down` 不会删除它们。

## 本地源码开发

要求 Python 3.12、Node.js 22，并安装 [uv](https://docs.astral.sh/uv/)。

```bash
uv sync
cd web
npm ci
npm run build
cd ..
```

分别启动 Core 和 Web Gateway：

```bash
uv run kama-core
uv run kama-web
```

前端热更新模式：

```bash
cd web
npm run dev
```

Vite 会把 `/api` 和 `/ws` 代理到本地 FastAPI 网关。

## Restricted Mode

Restricted Mode 面向受控在线演示，在 Agent 执行层强制收窄能力：

- 所有 Session 使用服务端固定工作区
- 只向模型注册 `read_file` 与 `list_dir`
- Skill 白名单不能扩大部署白名单
- 拒绝绝对路径、`..` 越界及目录符号链接递归
- 禁用 MCP Server
- Docker 工作区只读，并限制 capabilities、进程数、CPU 和内存

本地验证受限配置：

```bash
docker compose -f compose.yaml -f compose.restricted.yaml up -d --build
```

Restricted Mode 不等于完整的生产安全系统。公网开放前仍需配置身份认证、Session 所有权、限流、
HTTPS 和账单保护。本项目的 Render 方案计划使用 Cloudflare Access 作为公网认证入口。

## 测试与质量检查

```bash
uv run pytest -q
uv run ruff check src tests scripts
uv run mypy src
```

PostgreSQL 集成测试需要可访问的测试数据库：

```bash
KAMA_DATABASE_URL=postgresql+asyncpg://user:password@127.0.0.1:5432/kamacloud \
  uv run pytest tests/integration/test_postgres_persistence.py -q
```

Benchmark 和 Agent Eval：

```bash
uv run python scripts/run_agent_benchmark.py
uv run python scripts/run_agent_eval.py
```

## 主要目录

```text
src/kama_claude/core/     Agent Core、Session、工具、权限与持久化
src/kama_claude/web/      FastAPI WebSocket 网关与 Prometheus 指标
web/                      React + TypeScript 前端
alembic/                  PostgreSQL 数据库迁移
tests/                    单元测试与集成测试
evals/                    Agent Eval 用例
compose.yaml              本地完整服务编排
compose.restricted.yaml   受限演示覆盖配置
render.yaml               Render 多服务部署 Blueprint
```

协议说明见 [WIRE_PROTOCOL.md](./WIRE_PROTOCOL.md)，运行与排障说明见
[RUNBOOK.md](./RUNBOOK.md)。

## 项目来源与贡献边界

课程原项目提供了 KamaClaude Agent Core 的主要学习骨架，包括 CLI/TUI、Agent Loop、工具系统、
权限审批、上下文管理、Skills、Subagents 与 MCP 等能力。

本仓库重点完成并维护以下二次开发：

- React/TypeScript Web UI
- FastAPI WebSocket–JSON-RPC 网关
- Session 工作区隔离和 Web 会话体验
- PostgreSQL 会话持久化与 Alembic 迁移
- Docker Compose、日志、指标、Benchmark 和 Eval
- Restricted Mode 与 Render 部署配置

该说明用于明确学习来源和实际贡献，不将课程 Core 包装为个人独立原创。

## License

本项目基于 MIT License 开源。原项目版权及本仓库二次开发版权均保留，详见
[LICENSE](./LICENSE)。
