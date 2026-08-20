from __future__ import annotations

import argparse
import asyncio
import json
import os
import tempfile
import time
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path

from kama_claude.core.config import KamaConfig
from kama_claude.core.events.bus import EventBus
from kama_claude.core.llm.types import LlmResponse, ToolCallBlock
from kama_claude.core.runner import AgentRunner
from kama_claude.quality.benchmark import summarize_latencies


class DeterministicToolProvider:
    # 初始化两步确定性响应，第一步读文件、第二步结束 Run
    def __init__(self) -> None:
        self._step = 0

    # 返回固定工具调用和最终答案，使基准测试不受外部模型网络影响
    async def chat(
        self,
        messages: list[dict[str, object]],
        tool_schemas: list[dict[str, object]],
        bus: EventBus,
        run_id: str,
        *,
        step: int = 0,
        system: str | None = None,
    ) -> LlmResponse:
        self._step += 1
        if self._step == 1:
            return LlmResponse(
                stop_reason="tool_use",
                tool_calls=[ToolCallBlock(id="benchmark-tool", name="read_file", input={"path": "sample.txt"})],
            )
        return LlmResponse(stop_reason="end_turn", text="benchmark complete")


# 执行一次包含事件落盘、AgentLoop 和真实 read_file 的本地基准 Run
async def benchmark_once(workspace: Path, run_number: int) -> tuple[float, bool]:
    config = KamaConfig()
    config.agent.max_steps = 3
    runner = AgentRunner(
        config,
        provider=DeterministicToolProvider(),
        runs_dir=workspace / "runs" / str(run_number),
    )
    started = time.perf_counter()
    outcome = await runner.run_and_capture("read sample.txt")
    return (time.perf_counter() - started) * 1000, outcome.status == "success"


# 完成预热后顺序执行基准测试并收集每次延迟
async def benchmark(iterations: int, warmup: int) -> tuple[list[float], int]:
    with tempfile.TemporaryDirectory(prefix="kama-benchmark-") as raw_dir:
        workspace = Path(raw_dir)
        (workspace / "sample.txt").write_text("benchmark\n", encoding="utf-8")
        previous_cwd = Path.cwd()
        os.chdir(workspace)
        try:
            for index in range(warmup):
                await benchmark_once(workspace, -index - 1)
            results = [await benchmark_once(workspace, index) for index in range(iterations)]
        finally:
            os.chdir(previous_cwd)
    return [latency for latency, _ in results], sum(success for _, success in results)


# 解析参数、执行本地框架基准并写出 JSON 报告
def main() -> None:
    parser = argparse.ArgumentParser(description="Benchmark local KamaClaude Agent runtime")
    parser.add_argument("--iterations", type=int, default=30)
    parser.add_argument("--warmup", type=int, default=5)
    parser.add_argument("--output", type=Path, default=Path("reports/latest-benchmark.json"))
    args = parser.parse_args()
    if args.iterations <= 0 or args.warmup < 0:
        parser.error("iterations must be > 0 and warmup must be >= 0")
    latencies, successes = asyncio.run(benchmark(args.iterations, args.warmup))
    summary = summarize_latencies(latencies, successes)
    report = {
        "generated_at": datetime.now(UTC).isoformat(),
        "scope": "local framework only; deterministic provider; includes event I/O and read_file",
        **asdict(summary),
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    print(f"report: {args.output}")


if __name__ == "__main__":
    main()
