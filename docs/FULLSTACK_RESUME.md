# KamaClaude Web 全栈简历定稿

## 项目定位

KamaClaude Web 是一个面向开发者的本地 AI Agent 协作平台。项目使用常驻 Core 执行 Agent 长任务，
同时提供 Web、TUI 和 CLI 多种客户端；Web 端通过 FastAPI WebSocket 网关连接 Core，实时展示
LLM 输出、工具调用、权限审批、上下文占用和子 Agent 状态。

## 简历正式版

**KamaClaude Web —— 多客户端 AI Agent 协作平台**

**项目角色：全栈开发（课程项目复现与二次开发）**

**技术栈：React、TypeScript、FastAPI、WebSocket、Python asyncio、Pydantic v2、JSON-RPC 2.0、NDJSON/TCP、Textual、MCP**

- 在原有 TUI Agent 运行时上完成 Web 全栈化改造：使用 React + TypeScript 实现会话管理、历史恢复、
  LLM 流式渲染、工具调用折叠卡片、权限审批和子 Agent 状态可视化。
- 设计 FastAPI WebSocket–JSON-RPC 协议网关，将浏览器命令转换为 NDJSON/TCP 请求并将 Core 事件实时推送
  至前端，使 Web、TUI 和 CLI 复用同一 Agent 内核。
- 基于 asyncio Task 并发转发长时间 Agent 请求与权限审批命令，并使用连接级异步锁串行化
  WebSocket 写入，避免流式事件和 RPC 响应并发发送导致消息竞争。
- 扩展 `session.list` 类型化协议与文件持久化读取，支持按更新时间恢复历史会话；前端实现
  WebSocket 断线自动重连与请求失败收敛。
- 实现 ReAct Agent Loop、插件式 ToolRegistry 与分层权限决策，支持工具参数校验、人工审批、
  session/持久化策略、上下文自动摘要压缩、子 Agent 编排及 MCP 外部工具接入。

## 简历精简版

**KamaClaude Web —— 多客户端 AI Agent 协作平台**

- 使用 React + TypeScript 实现 Agent Web 控制台，支持会话恢复、流式输出、工具调用、权限审批与子 Agent 可视化。
- 设计 FastAPI WebSocket–JSON-RPC 网关，将浏览器命令与事件流桥接至常驻 Python Agent Core，支持 Web/TUI/CLI 多客户端复用。
- 通过 asyncio 并发任务与连接级写锁同时处理 Agent 长任务、实时事件和权限回复，并实现断线自动重连。
- 实现 Agent Loop、工具权限管理、上下文压缩、子 Agent 编排与 MCP 工具接入，支持 Agent 多轮自主执行。

## 使用边界

- 投全栈岗时优先使用正式版前四条，第五条可按简历空间删减。
- 面试时明确说明 Core 来自课程项目，Web 网关、React 控制台和 `session.list` 是二次开发。
- 不写尚未实现的 JWT、PostgreSQL、Docker、多租户和服务器集群能力。
