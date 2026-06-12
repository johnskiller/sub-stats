"""
Statistical analysis for latency measurements.

Provides:
  - compute(): basic latency report (percentiles, throughput)
  - compute_windows(): event window analysis (before/during/after)
  - compare_runs(): baseline vs experiment statistical comparison
"""

from __future__ import annotations

import dataclasses
import math
from typing import Sequence

import numpy as np


# Dataclasses ############################################################

@dataclasses.dataclass
class WindowLatencyStats:
    window_name: str
    count: int
    min_ns: float
    max_ns: float
    avg_ns: float
    stddev_ns: float
    p50_ns: float
    p90_ns: float
    p95_ns: float
    p99_ns: float
    p999_ns: float
    throughput: float
    loss_rate: float = 0.0
    out_of_order_count: int = 0

    @property
    def min_ms(self) -> float:
        return self.min_ns / 1_000_000

    @property
    def avg_ms(self) -> float:
        return self.avg_ns / 1_000_000

    @property
    def p50_ms(self) -> float:
        return self.p50_ns / 1_000_000

    @property
    def p90_ms(self) -> float:
        return self.p90_ns / 1_000_000

    @property
    def p95_ms(self) -> float:
        return self.p95_ns / 1_000_000

    @property
    def p99_ms(self) -> float:
        return self.p99_ns / 1_000_000

    @property
    def p999_ms(self) -> float:
        return self.p999_ns / 1_000_000

    @property
    def max_ms(self) -> float:
        return self.max_ns / 1_000_000

    @property
    def stddev_ms(self) -> float:
        return self.stddev_ns / 1_000_000


@dataclasses.dataclass
class EventWindowReport:
    event_time_ns: int
    before: WindowLatencyStats
    during: WindowLatencyStats
    after: WindowLatencyStats
    delta_p50_ms: float = 0.0
    delta_p95_ms: float = 0.0
    delta_p99_ms: float = 0.0
    delta_avg_ms: float = 0.0
    delta_stddev_ms: float = 0.0


# Core computation #######################################################

def _percentiles(arr: np.ndarray) -> dict[float, float]:
    ps = [50, 90, 95, 99, 99.9]
    values = np.percentile(arr, ps, method="linear")
    return dict(zip(ps, values))


def compute(
    latencies: Sequence[float],
    expected_count: int,
    warmup_count: int = 0,
    seq_nums: Sequence[int] | None = None,
    timestamps_ns: Sequence[float] | None = None,
) -> WindowLatencyStats:
    """
    Compute latency statistics from a list of latency values (ns).
    If warmup_count > 0, the first N values are discarded.
    timestamps_ns: receive_monotonic_ns, used for throughput calculation.
    """
    data = np.array(latencies[warmup_count:], dtype=np.float64)
    if len(data) == 0:
        return WindowLatencyStats(
            window_name="all", count=0, min_ns=0, max_ns=0,
            avg_ns=0, stddev_ns=0, p50_ns=0, p90_ns=0, p95_ns=0,
            p99_ns=0, p999_ns=0, throughput=0,
        )

    n = len(data)
    p = _percentiles(data)

    # Throughput based on timestamps, not latencies
    if timestamps_ns is not None and len(timestamps_ns) > warmup_count + 1:
        ts = np.array(timestamps_ns[warmup_count:], dtype=np.float64)
        duration_s = (ts[-1] - ts[0]) / 1e9
        throughput = n / duration_s if duration_s > 0 else 0.0
    else:
        throughput = 0.0

    # Loss & out-of-order
    loss_rate = 0.0
    ooo = 0
    if seq_nums is not None and len(seq_nums) > 1:
        s = np.array(seq_nums[warmup_count:], dtype=np.int64)
        diffs = np.diff(s)
        expected_count_after_warmup = expected_count - warmup_count
        if expected_count_after_warmup > 0:
            loss_rate = 1.0 - (n / expected_count_after_warmup)
        ooo = int(np.sum(diffs < 0))

    return WindowLatencyStats(
        window_name="all",
        count=n,
        min_ns=float(np.min(data)),
        max_ns=float(np.max(data)),
        avg_ns=float(np.mean(data)),
        stddev_ns=float(np.std(data, ddof=1)),
        p50_ns=float(p[50]),
        p90_ns=float(p[90]),
        p95_ns=float(p[95]),
        p99_ns=float(p[99]),
        p999_ns=float(p[99.9]) if 99.9 in p else float(np.max(data)),
        throughput=throughput,
        loss_rate=loss_rate,
        out_of_order_count=ooo,
    )


def compute_windows(
    timestamps_ns: Sequence[float],
    latencies: Sequence[float],
    event_time_ns: float,
    before_duration_s: float = 30.0,
    during_duration_s: float = 30.0,
    after_duration_s: float = 30.0,
    uncertainty_buffer_ms: float = 100.0,
    warmup_count: int = 0,
) -> EventWindowReport:
    """
    Split records into before/during/after windows based on timestamps.
    timestamps_ns: receive_monotonic_ns values for each record.
    latencies: corresponding latency_ns values.
    """
    times = np.array(timestamps_ns, dtype=np.float64)
    lats = np.array(latencies, dtype=np.float64)
    buf_ns = uncertainty_buffer_ms * 1_000_000
    t_event = float(event_time_ns)

    before_start = t_event - before_duration_s * 1e9
    during_end = t_event + during_duration_s * 1e9
    after_end = during_end + after_duration_s * 1e9

    before_mask = (times >= before_start) & (times < t_event - buf_ns)
    during_mask = (times >= t_event + buf_ns) & (times < during_end - buf_ns)
    after_mask = (times >= during_end + buf_ns) & (times < after_end)

    def _stats(name: str, mask: np.ndarray) -> WindowLatencyStats:
        subset = lats[mask]
        if len(subset) == 0:
            return WindowLatencyStats(
                window_name=name, count=0, min_ns=0, max_ns=0,
                avg_ns=0, stddev_ns=0, p50_ns=0, p90_ns=0, p95_ns=0,
                p99_ns=0, p999_ns=0, throughput=0,
            )
        s = subset  # alias
        dur = (s[-1] - s[0]) / 1e9 if len(s) > 1 else 1.0
        p = _percentiles(s)
        return WindowLatencyStats(
            window_name=name, count=len(s),
            min_ns=float(np.min(s)), max_ns=float(np.max(s)),
            avg_ns=float(np.mean(s)), stddev_ns=float(np.std(s, ddof=1)),
            p50_ns=float(p[50]), p90_ns=float(p[90]),
            p95_ns=float(p[95]), p99_ns=float(p[99]),
            p999_ns=float(p[99.9]) if 99.9 in p else float(np.max(s)),
            throughput=len(s) / dur if dur > 0 else 0,
        )

    before = _stats("before", before_mask)
    during = _stats("during", during_mask)
    after = _stats("after", after_mask)

    return EventWindowReport(
        event_time_ns=int(t_event),
        before=before,
        during=during,
        after=after,
        delta_p50_ms=during.p50_ms - before.p50_ms,
        delta_p95_ms=during.p95_ms - before.p95_ms,
        delta_p99_ms=during.p99_ms - before.p99_ms,
        delta_avg_ms=during.avg_ms - before.avg_ms,
        delta_stddev_ms=during.stddev_ms - before.stddev_ms,
    )


def compare_runs(
    baseline: WindowLatencyStats,
    experiment: WindowLatencyStats,
    noise_threshold_ms: float = 0.0,
) -> dict:
    """
    Compare two independent runs (baseline vs experiment).
    Returns a dict with delta, statistical test results, and conclusion.
    """
    delta_p95_ms = experiment.p95_ms - baseline.p95_ms
    delta_p99_ms = experiment.p99_ms - baseline.p99_ms
    delta_avg_ms = experiment.avg_ms - baseline.avg_ms
    delta_stddev_ms = experiment.stddev_ms - baseline.stddev_ms

    # Determine noise threshold
    if noise_threshold_ms <= 0:
        # Auto: use 2x baseline stddev as threshold
        noise_threshold_ms = max(2.0 * baseline.stddev_ms, 0.5)

    within_threshold = abs(delta_p95_ms) < noise_threshold_ms

    # Simple verdict
    if within_threshold:
        conclusion = "不可区分 — 验证通过"
        passed = True
    elif abs(delta_p95_ms) < noise_threshold_ms * 3:
        conclusion = "有轻微差异，工程可接受"
        passed = True
    else:
        conclusion = "有显著差异 — 未通过"
        passed = False

    return {
        "delta_p50_ms": experiment.p50_ms - baseline.p50_ms,
        "delta_p95_ms": delta_p95_ms,
        "delta_p99_ms": delta_p99_ms,
        "delta_avg_ms": delta_avg_ms,
        "delta_stddev_ms": delta_stddev_ms,
        "noise_threshold_ms": noise_threshold_ms,
        "within_threshold": within_threshold,
        "conclusion": conclusion,
        "passed": passed,
    }