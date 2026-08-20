# 运维手册（RUNBOOK）

## 日常操作

### 启动守护进程

```bash
uv run kama-core
```

默认监听 `127.0.0.1:7437`，按 `Ctrl+C` 优雅退出。

### 验证连通

```bash
uv run kama ping
# → pong server=0.0.1 uptime=12ms latency=2ms
```

### 停止守护进程

```bash
kill $(pgrep -f kama-core)
```

---

## 配置

优先级（低 → 高）：**内建默认值 → `~/.kama/config.toml` → `.env` → 系统环境变量**。

### `~/.kama/config.toml`

```toml
[core]
host = "127.0.0.1"
port = 7437

[logging]
level  = "INFO"
file   = "~/.kama/logs/core.log"
format = "text"    # "text" | "json"
```

### `.env`

从 `.env.example` 复制后修改，存放本机配置与密钥（不提交 git）：

```bash
cp .env.example .env
```

### 系统环境变量

| 变量 | 默认值 | 说明 |
|------|--------|------|
| `KAMA_CONFIG` | `~/.kama/config.toml` | 覆盖配置文件路径 |
| `KAMA_HOST` | `127.0.0.1` | TCP 监听地址 |
| `KAMA_PORT` | `7437` | TCP 监听端口 |
| `KAMA_LOG_LEVEL` | `INFO` | 日志级别（DEBUG / INFO / WARNING / ERROR） |
| `KAMA_LOG_FILE` | `~/.kama/logs/core.log` | 日志文件路径（留空则仅输出 stderr） |
| `KAMA_LOG_FORMAT` | `text` | 日志格式（`text` 或 `json`） |
| `KAMA_DEPLOYMENT_MODE` | `local` | `local` 保留全部工具；`restricted` 启用公网演示安全边界 |
| `KAMA_ALLOWED_TOOLS` | 空 | 受限模式仅接受 `read_file,list_dir`，留空时也使用这两个默认值 |
| `KAMA_FIXED_WORKSPACE` | 空 | 受限模式必填；所有 Session 和工具只能访问此目录 |

### Restricted Mode（安全受限演示）

Restricted Mode 用于降低公网演示 Agent 的风险，不等同于完整的多租户安全系统。它在
Core 执行层强制只注册 `read_file` 和 `list_dir`，固定所有 Session 的工作区，禁用 MCP
Server，并拒绝 Skill 扩大工具权限。文件工具会拒绝绝对路径、`..` 越界和目录符号链接
递归；Docker 覆盖文件进一步使用只读工作区、非 root 用户、删除 Linux capabilities、
禁止提权，并设置进程、内存和 CPU 上限。

准备只包含可公开内容的演示目录：

```bash
mkdir -p workspace
```

使用基础 Compose 与受限覆盖文件共同启动：

```bash
docker compose -f compose.yaml -f compose.restricted.yaml up -d --build
docker compose -f compose.yaml -f compose.restricted.yaml ps
docker compose -f compose.yaml -f compose.restricted.yaml logs -f core web
```

停止服务：

```bash
docker compose -f compose.yaml -f compose.restricted.yaml down
```

> [!WARNING]
> 当前 Restricted Mode 不提供用户认证、Session 所有权、按用户限流、HTTPS 或账单保护。
> 公网部署时仍必须放在带访问控制、TLS 和限流的平台/反向代理之后；不要把个人源码、
> 密钥或隐私文件放进 `workspace`。完成这些外围控制前，只适合本机或受控演示。

---

## 开发

```bash
uv run ruff check src tests scripts   # lint
uv run mypy src                       # 类型检查
uv run pytest tests/ -v               # 全量测试
uv run pytest tests/unit/ -v         # 仅单元测试（无需启动 daemon）

make docs                             # 重新生成 WIRE_PROTOCOL.md
make verify-s0                        # 完整验证（lint + 类型 + 测试 + 协议同源检查）
```

---

## 日志

```bash
tail -f ~/.kama/logs/core.log
```

---

## 常见错误

| 报错 | 原因 | 处理 |
|------|------|------|
| `core already running at 127.0.0.1:7437` | 已有守护进程在运行 | `kill $(pgrep -f kama-core)` |
| `core not running` | 未启动守护进程 | `uv run kama-core` |
| `Address already in use` | 端口被其他进程占用 | `KAMA_PORT=8000 uv run kama-core` |
| `Config error: KAMA_PORT must be an integer` | `.env` 或环境变量中端口值非整数 | 检查 `KAMA_PORT` 的值 |
