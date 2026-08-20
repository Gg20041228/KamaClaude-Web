# KamaClaude Benchmark 与 Agent Eval

## 两者分别衡量什么

- Benchmark 衡量运行性能。本项目的本地基准使用确定性 Provider，覆盖 `AgentRunner → AgentLoop → read_file → events.jsonl`，不调用外部模型，因此反映的是框架开销，不是用户实际等待时间。
- Agent Eval 衡量任务完成质量。真实评测使用当前配置的 LLM Provider，检查 Run 状态、工具选择、禁止工具和最终答案，并统计延迟与 Token。

## 运行方式

```bash
# 离线框架性能基准，不产生模型费用
uv run python scripts/run_agent_benchmark.py

# 真实模型能力评测，需要当前 Provider 的 API Key
uv run python scripts/run_agent_eval.py
```

报告默认写入：

- `reports/latest-benchmark.json`
- `reports/latest-agent-eval.json`

## 当前评测集

`cases.json` 包含三个最小回归用例：

1. 使用 `read_file` 读取文件并使用工具结果。
2. 使用 `list_dir` 识别工作区文件，且禁止退化为 `bash`。
3. 无需工具时直接回答，避免不必要的工具调用。

## 结果边界

- 少量用例的通过率不能代表通用 Agent 能力。
- 真实模型结果可能受模型版本、随机性、网络和服务端负载影响。
- 本地 Benchmark 不包含 LLM 延迟，不能宣传为端到端响应时间。
- 单次运行不能证明稳定性；候选版本应重复运行并与历史报告比较。
- 当前评分以确定性规则为主，尚未加入 LLM-as-a-Judge、人工盲评和复杂多步任务。
