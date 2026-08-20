from __future__ import annotations

import math
import statistics
from dataclasses import dataclass


@dataclass(frozen=True)
class BenchmarkSummary:
    iterations: int
    successes: int
    min_ms: float
    median_ms: float
    p95_ms: float
    max_ms: float
    throughput_per_second: float


# 返回 nearest-rank 百分位数，避免依赖额外统计库
def percentile(values: list[float], fraction: float) -> float:
    if not values:
        raise ValueError("values must not be empty")
    ordered = sorted(values)
    index = max(0, math.ceil(len(ordered) * fraction) - 1)
    return ordered[index]


# 汇总多次本地 Agent Run 的延迟、成功率和吞吐量
def summarize_latencies(latencies_ms: list[float], successes: int) -> BenchmarkSummary:
    if not latencies_ms:
        raise ValueError("latencies_ms must not be empty")
    total_seconds = sum(latencies_ms) / 1000
    return BenchmarkSummary(
        iterations=len(latencies_ms),
        successes=successes,
        min_ms=round(min(latencies_ms), 2),
        median_ms=round(statistics.median(latencies_ms), 2),
        p95_ms=round(percentile(latencies_ms, 0.95), 2),
        max_ms=round(max(latencies_ms), 2),
        throughput_per_second=round(len(latencies_ms) / total_seconds, 2),
    )
