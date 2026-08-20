from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class EvalCase:
    name: str
    goal: str
    files: dict[str, str] = field(default_factory=dict)
    expected_tools: tuple[str, ...] = ()
    forbidden_tools: tuple[str, ...] = ()
    expected_answer_contains: tuple[str, ...] = ()


@dataclass(frozen=True)
class EvalResult:
    name: str
    passed: bool
    status: str
    latency_ms: float
    answer: str
    tool_calls: tuple[str, ...]
    failures: tuple[str, ...]
    input_tokens: int = 0
    output_tokens: int = 0


# 根据 Run 状态、工具选择和最终文本对单个 Agent 用例评分
def score_case(
    case: EvalCase,
    *,
    status: str,
    answer: str,
    tool_calls: list[str],
    latency_ms: float,
    input_tokens: int = 0,
    output_tokens: int = 0,
) -> EvalResult:
    failures: list[str] = []
    if status != "success":
        failures.append(f"run status is {status!r}")
    for tool in case.expected_tools:
        if tool not in tool_calls:
            failures.append(f"missing expected tool: {tool}")
    for tool in case.forbidden_tools:
        if tool in tool_calls:
            failures.append(f"used forbidden tool: {tool}")
    answer_lower = answer.lower()
    for expected in case.expected_answer_contains:
        if expected.lower() not in answer_lower:
            failures.append(f"answer missing: {expected}")
    return EvalResult(
        name=case.name,
        passed=not failures,
        status=status,
        latency_ms=round(latency_ms, 2),
        answer=answer,
        tool_calls=tuple(tool_calls),
        failures=tuple(failures),
        input_tokens=input_tokens,
        output_tokens=output_tokens,
    )
