from kama_claude.quality.benchmark import percentile, summarize_latencies
from kama_claude.quality.evaluation import EvalCase, score_case


# 功能：验证 Eval 同时检查状态、必需工具、禁止工具和答案内容
# 设计：构造包含三类错误的单个结果，确认失败原因不是只有一个布尔值而是可诊断列表
def test_score_case_reports_quality_failures() -> None:
    case = EvalCase(
        name="read",
        goal="read",
        expected_tools=("read_file",),
        forbidden_tools=("bash",),
        expected_answer_contains=("7391",),
    )
    result = score_case(
        case,
        status="failed",
        answer="unknown",
        tool_calls=["bash"],
        latency_ms=10,
    )

    assert result.passed is False
    assert len(result.failures) == 4


# 功能：验证满足全部断言的 Agent Eval 用例通过并保留测量数据
# 设计：使用工具和答案均匹配的输入，确认评分器不会因额外无关工具而误判
def test_score_case_passes_when_contract_is_met() -> None:
    case = EvalCase(
        name="read",
        goal="read",
        expected_tools=("read_file",),
        expected_answer_contains=("7391",),
    )
    result = score_case(
        case,
        status="success",
        answer="The number is 7391.",
        tool_calls=["read_file"],
        latency_ms=12.345,
        input_tokens=100,
        output_tokens=20,
    )

    assert result.passed is True
    assert result.latency_ms == 12.35
    assert result.input_tokens == 100


# 功能：验证 Benchmark 使用 nearest-rank 计算 P95 并正确汇总吞吐量
# 设计：选择 1 到 20 的确定性延迟，使 P95 应为第 19 个值且结果容易人工复算
def test_benchmark_summary_uses_nearest_rank_p95() -> None:
    values = [float(value) for value in range(1, 21)]
    summary = summarize_latencies(values, successes=19)

    assert percentile(values, 0.95) == 19
    assert summary.p95_ms == 19
    assert summary.median_ms == 10.5
    assert summary.successes == 19
