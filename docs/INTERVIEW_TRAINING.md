# KamaClaude Web 项目培训路线

## 培训目标

培训与简历五条内容一一对应。完成后需要做到：能独立运行项目，能画出三层架构与时序图，
能从页面一直追踪到 Agent Loop，能解释并发、异常和安全边界，能在不查资料的情况下完成小型改造。

## 项目 90 秒介绍

> KamaClaude Web 是我基于课程 Agent 运行时完成的全栈二次开发项目。原系统由常驻 Python Core 和
> Textual TUI 组成，我增加了 React Web 控制台和 FastAPI WebSocket 网关。浏览器将会话命令发送给网关，
> 网关再把它转换成 JSON-RPC 2.0 over NDJSON/TCP 请求发给 Core；Core 产生的 token、工具调用、权限审批和
> 子 Agent 事件再由同一连接反向推送给页面。
>
> 这次改造最重要的问题是，`session.send_message` 是长请求，但 Agent 执行期间浏览器还必须能回复权限审批。
> 因此网关为每条命令创建独立 asyncio Task，同时用连接级 Lock 保护 WebSocket 写入，在支持并发的同时避免响应和事件争用写通道。

## 模块一：React 客户端

### 必读代码

- `web/src/App.tsx`：连接状态、RPC Promise 映射、事件归并、会话历史和权限交互。
- `web/src/styles.css`：双栏布局、响应式布局、流式状态和工具卡片。
- `web/vite.config.ts`：本地开发的 HTTP/WebSocket 代理。

### 必会问题

1. 为什么不用普通 HTTP 轮询？
   - Agent 会连续产生 token 和工具事件，权限审批又要求双向通信，WebSocket 更匹配该交互模型。
2. 前端如何匹配并发 RPC 响应？
   - 生成请求 ID，使用 `Map<id, {resolve, reject}>` 保存 Promise，收到 response 后按 ID 完成对应 Promise。
3. 断线时如何处理？
   - 更新连接状态，reject 所有 pending Promise，清空映射并延迟重连。
4. 当前重连有什么局限？
   - 会恢复连接和会话列表，但还没有基于事件序号的精确增量补偿；这是可继续改造点。

### 实操训练

- 不看源码，增加一个“关闭会话”按钮并调用 `session.close`。
- 为重连增加指数退避和最大等待时间。
- 说明为什么不能只把所有事件直接 append 到数组。

## 模块二：FastAPI WebSocket 网关

### 必读代码

- `src/kama_claude/web/app.py`：`WebCommand`、`CoreBridge`、异步任务集合、发送锁和资源清理。
- `src/kama_claude/core/transport/socket_client.py`：JSON-RPC 请求 ID、pending Future 与事件分发。

### 必会问题

1. 为什么网关命令必须并发执行？
   - 如果 receive loop `await session.send_message`，Agent 等待权限时同一连接无法再接收 `permission.respond`，形成死等。
2. 为什么 WebSocket 写入需要 Lock？
   - Core 事件转发和多个 RPC 响应来自不同 Task，应保证每次发送在应用层串行化。
3. 客户端断开时会发生什么？
   - 取消未完成 command task、等待它们收敛、取消 IPC reader，最后关闭 TCP 连接。
4. 一个网关连接对应几个 Core 连接？
   - 当前是一对一，边界简单、隔离性好；大规模时可改为共享连接和多路复用，但要增加订阅与客户端路由。

### 实操训练

- 为 `CoreBridge._execute` 增加单命令超时。
- 模拟两条并发命令，证明响应顺序不影响 ID 匹配。
- 解释 Task 取消为什么要 `gather(..., return_exceptions=True)`。

## 模块三：类型化协议与会话持久化

### 必读代码

- `src/kama_claude/core/bus/commands.py`：`SessionListCommand/Result/Summary`。
- `src/kama_claude/core/app.py`：`_session_list_handler`和 Core 方法注册。
- `src/kama_claude/core/session/store.py`：磁盘列表、损坏数据隔离和倒序排列。
- `src/kama_claude/core/session/manager.py`：磁盘与内存会话合并。

### 必会问题

1. 为什么不让 Web 网关直接读 `~/.kama/sessions`？
   - 会话数据属于 Core 边界，网关直接读会造成多个真实来源，并且无法看到尚未完全持久化的内存状态。
2. 为什么返回 Summary，而不是完整会话内容？
   - 列表只需要元数据，减少 IO 和协议体积；点击后再调用 `session.get_history`。
3. 为什么跳过单个损坏的 `meta.json`？
   - 单会话损坏不应导致整个列表不可用，但需要留下 warning 用于排查。

## 模块四：Agent Loop、工具与权限

### 必读代码

- `src/kama_claude/core/loop.py`：LLM 调用、tool result 回填、终止和压缩触发。
- `src/kama_claude/core/tools/invocation.py`：参数校验、权限检查、重试和事件。
- `src/kama_claude/core/permissions/manager.py`：规则、session 缓存、持久化策略、Future 审批。

### 必会问题

1. 工具失败为什么要回填模型？
   - 使模型能根据失败原因调整下一步，保留 Agent 的自我纠错能力。
2. 如何防止 Agent 无限执行？
   - 当前有 max steps、end turn、异常中止和取消；可进一步增加时间、token 成本和重复工具调用预算。
3. 字符串正则是否能完全保护 Shell？
   - 不能。它是应用层防护，还应结合命令结构化解析、工作目录约束、资源限制和系统级沙箱。

## 模块五：上下文、子 Agent 与 MCP

### 必读代码

- `src/kama_claude/core/compact/compactor.py`：结构化摘要与有损压缩。
- `src/kama_claude/core/subagent/tool.py`：父子 EventBus 桥接、前台/后台任务和深度限制。
- `src/kama_claude/core/mcp/client.py`：initialize、tools/list、tools/call 和 stdio/TCP 生命周期。

### 必会问题

1. 上下文压缩的主要风险是什么？
   - 摘要有损，可能丢失精确参数和约束；重要状态应结构化保留而不是全部依赖自然语言。
2. 子 Agent 为什么需要独立 EventBus？
   - 保持执行边界和可测试性，再通过明确桥接将需要的事件透传给父级。
3. MCP 解决了什么问题？
   - 把 Agent 内核与外部工具的语言、进程和部署方式解耦，通过统一协议完成工具发现和调用。

## 两周训练安排

### 第一周：讲清链路

- Day 1：独立启动 Core/Web，用浏览器完成会话、工具调用和审批。
- Day 2：画架构图和用户发送消息的时序图。
- Day 3：逐行讲解 `App.tsx` 中的 RPC 映射和事件归并。
- Day 4：逐行讲解 `CoreBridge`，重点演示长请求与权限回复。
- Day 5：从 `session.list` 跟踪到磁盘 `meta.json`，再反向讲回前端列表。
- Day 6：跟踪完整 Agent Loop 和工具权限链路。
- Day 7：不看稿完成 90 秒介绍和 15 分钟项目深挖。

### 第二周：证明是你做的

- Day 8：实现关闭会话交互。
- Day 9：为网关命令增加 timeout 与错误码映射。
- Day 10：为重连实现指数退避。
- Day 11：为新功能写单元测试和一条 WebSocket 集成测试。
- Day 12：分析慢客户端、事件背压和消息补偿方案。
- Day 13：模拟两轮技术面，每个简历要点连续追问五层。
- Day 14：重写一次项目介绍，确保所有表述都能对应到代码、测试和取舍。

## 验收标准

- 5 分钟内画完架构图。
- 3 分钟内讲清一条消息的端到端路径。
- 能解释为什么需要 command Task 和 send lock。
- 能说出当前断线重连、权限安全和上下文压缩的局限。
- 能独立修改一个前端交互和一个 Core 协议。
- 被问及项目来源时，能坦然区分课程 Core 与个人二次开发贡献。
