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
from typing import Any

from dotenv import load_dotenv

from kama_claude.core.config import get_config
from kama_claude.core.runner import AgentRunner
from kama_claude.quality.evaluation import EvalCase, EvalResult, score_case


# 从 JSON 文件加载可版本控制的 Agent Eval 用例
def load_cases(path: Path) -> list[EvalCase]:
    raw: list[dict[str, Any]] = json.loads(path.read_text(encoding="utf-8"))
    return [
        EvalCase(
            name=str(item["name"]),
            goal=str(item["goal"]),
            files={str(k): str(v) for k, v in item.get("files", {}).items()},
            expected_tools=tuple(str(v) for v in item.get("expected_tools", [])),
            forbidden_tools=tuple(str(v) for v in item.get("forbidden_tools", [])),
            expected_answer_contains=tuple(
                str(v) for v in item.get("expected_answer_contains", [])
            ),
        )
        for item in raw
    ]


# 从 events.jsonl 提取工具调用与 Token 使用量
def read_run_facts(runs_dir: Path) -> tuple[list[str], int, int]:
    event_files = list(runs_dir.rglob("events.jsonl"))
    if len(event_files) != 1:
        raise RuntimeError(f"expected one events.jsonl, found {len(event_files)}")
    events = [json.loads(line) for line in event_files[0].read_text().splitlines() if line]
    tools = [str(event["tool_name"]) for event in events if event["type"] == "tool.call_started"]
    usage = [event for event in events if event["type"] == "llm.usage"]
    return (
        tools,
        sum(int(event["input_tokens"]) for event in usage),
        sum(int(event["output_tokens"]) for event in usage),
    )


# 在隔离临时工作区执行一个真实模型用例并返回评分结果
async def run_case(case: EvalCase) -> EvalResult:
    config = get_config()
    config.agent.max_steps = 5
    with tempfile.TemporaryDirectory(prefix=f"kama-eval-{case.name}-") as raw_dir:
        workspace = Path(raw_dir)
        for relative, content in case.files.items():
            target = workspace / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
        runs_dir = workspace / ".runs"
        previous_cwd = Path.cwd()
        os.chdir(workspace)
        started = time.perf_counter()
        try:
            outcome = await AgentRunner(config, runs_dir=runs_dir).run_and_capture(case.goal)
        finally:
            latency_ms = (time.perf_counter() - started) * 1000
            os.chdir(previous_cwd)
        tools, input_tokens, output_tokens = read_run_facts(runs_dir)
        return score_case(
            case,
            status=outcome.status,
            answer=outcome.result,
            tool_calls=tools,
            latency_ms=latency_ms,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
        )


# 顺序执行真实模型评测，避免并发请求影响稳定性和费用判断
async def evaluate(cases: list[EvalCase]) -> list[EvalResult]:
    results: list[EvalResult] = []
    for case in cases:
        result = await run_case(case)
        results.append(result)
        mark = "PASS" if result.passed else "FAIL"
        print(f"[{mark}] {result.name}  {result.latency_ms:.2f} ms")
        for failure in result.failures:
            print(f"  - {failure}")
    return results


# 解析参数、运行评测并写出机器可读报告
def main() -> None:
    parser = argparse.ArgumentParser(description="Run KamaClaude real-model Agent Eval")
    parser.add_argument("--cases", type=Path, default=Path("evals/cases.json"))
    parser.add_argument("--output", type=Path, default=Path("reports/latest-agent-eval.json"))
    args = parser.parse_args()
    load_dotenv(".env", override=False)
    config = get_config()
    results = asyncio.run(evaluate(load_cases(args.cases)))
    report = {
        "generated_at": datetime.now(UTC).isoformat(),
        "provider": config.llm.provider,
        "model": config.llm.default_model,
        "passed": sum(result.passed for result in results),
        "total": len(results),
        "pass_rate": sum(result.passed for result in results) / len(results),
        "input_tokens": sum(result.input_tokens for result in results),
        "output_tokens": sum(result.output_tokens for result in results),
        "cases": [asdict(result) for result in results],
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(f"pass rate: {report['passed']}/{report['total']} ({report['pass_rate']:.0%})")
    print(f"report: {args.output}")
    raise SystemExit(0 if report["passed"] == report["total"] else 1)


if __name__ == "__main__":
    main()
