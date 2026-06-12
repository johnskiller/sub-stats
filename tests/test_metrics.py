"""Tests for the consumer_metrics.metrics module."""

import math

import numpy as np
import pytest

from consumer_metrics.metrics import (
    EventWindowReport,
    WindowLatencyStats,
    compute,
    compute_windows,
    compare_runs,
)


# ---------------------------------------------------------------------------
# test_compute_basic
# ---------------------------------------------------------------------------

def test_compute_basic():
    """Known input data: verify P50/P95/P99 match manual calculation."""
    # 10 evenly spaced values, no warmup, no seq_nums, no timestamps
    latencies = [10.0, 20.0, 30.0, 40.0, 50.0, 60.0, 70.0, 80.0, 90.0, 100.0]
    result = compute(latencies, expected_count=10, warmup_count=0)

    assert result.window_name == "all"
    assert result.count == 10
    assert result.min_ns == 10.0
    assert result.max_ns == 100.0
    assert result.avg_ns == 55.0

    # Percentiles (linear method) for [10..100] length 10:
    #   P50: index 4.5 → 55
    #   P90: index 8.1 → 91
    #   P95: index 8.55 → 95.5
    #   P99: index 8.91 → 99.1
    #   P99.9: index 8.991 → 99.91
    assert math.isclose(result.p50_ns, 55.0, rel_tol=1e-12)
    assert math.isclose(result.p90_ns, 91.0, rel_tol=1e-12)
    assert math.isclose(result.p95_ns, 95.5, rel_tol=1e-12)
    assert math.isclose(result.p99_ns, 99.1, rel_tol=1e-12)
    assert math.isclose(result.p999_ns, 99.91, rel_tol=1e-12)

    # No timestamps → throughput is 0
    assert result.throughput == 0.0
    # No seq_nums → loss_rate is 0
    assert result.loss_rate == 0.0
    assert result.out_of_order_count == 0

    # Stddev (ddof=1)
    expected_stddev = float(np.std(latencies, ddof=1))
    assert math.isclose(result.stddev_ns, expected_stddev, rel_tol=1e-12)


# ---------------------------------------------------------------------------
# test_compute_warmup
# ---------------------------------------------------------------------------

def test_compute_warmup():
    """Verify warmup_count correctly discards first N values."""
    # First 3 values are small (warmup), the rest are large
    latencies = [1.0, 2.0, 3.0, 100.0, 200.0, 300.0, 400.0, 500.0]
    # With warmup=3, only [100, 200, 300, 400, 500] remain
    result = compute(latencies, expected_count=8, warmup_count=3)

    assert result.count == 5
    assert result.min_ns == 100.0
    assert result.max_ns == 500.0
    assert result.avg_ns == 300.0  # (100+200+300+400+500) / 5
    assert math.isclose(result.p50_ns, 300.0, rel_tol=1e-12)


# ---------------------------------------------------------------------------
# test_compute_empty
# ---------------------------------------------------------------------------

def test_compute_empty():
    """Edge case: empty input returns zeroed stats."""
    result = compute([], expected_count=0, warmup_count=0)

    assert result.count == 0
    assert result.min_ns == 0
    assert result.max_ns == 0
    assert result.avg_ns == 0
    assert result.stddev_ns == 0
    assert result.p50_ns == 0
    assert result.p95_ns == 0
    assert result.p99_ns == 0
    assert result.p999_ns == 0
    assert result.throughput == 0
    assert result.loss_rate == 0
    assert result.out_of_order_count == 0


def test_compute_empty_after_warmup():
    """When warmup consumes everything, result should be zeroed."""
    result = compute([1.0, 2.0], expected_count=2, warmup_count=5)
    assert result.count == 0
    assert result.p50_ns == 0


# ---------------------------------------------------------------------------
# test_compute_loss_detection
# ---------------------------------------------------------------------------

def test_compute_loss_detection():
    """With seq_nums having gaps, verify loss_rate > 0."""
    latencies = [10.0, 20.0, 30.0, 40.0, 50.0]
    # seq_nums with a gap: missing 2, 3
    seq_nums = [1, 4, 5, 6, 7]
    # expected_count = 7 (we expected 7 messages but only got 5 after warmup)
    result = compute(latencies, expected_count=7, warmup_count=0, seq_nums=seq_nums)

    # loss_rate = 1 - (n / expected_count_after_warmup)
    # n = 5, expected_count_after_warmup = 7
    # loss_rate = 1 - (5/7) ≈ 0.2857
    assert result.loss_rate > 0
    assert math.isclose(result.loss_rate, 1.0 - 5.0 / 7.0, rel_tol=1e-12)

    # out_of_order_count counts negative diffs in seq_nums
    # diffs: [3, 1, 1, 1] → none negative
    assert result.out_of_order_count == 0


def test_compute_loss_detection_with_warmup():
    """Loss calculation respects warmup_offset for expected count."""
    latencies = [10.0, 20.0, 30.0, 40.0, 50.0]  # 5 total
    seq_nums = [0, 1, 2, 3, 4]
    # expected_count = 10, warmup_count = 2
    # expected_count_after_warmup = 10 - 2 = 8
    # n = 5 - 2 = 3
    # loss_rate = 1 - 3/8 = 0.625
    result = compute(latencies, expected_count=10, warmup_count=2, seq_nums=seq_nums)
    assert math.isclose(result.loss_rate, 1.0 - 3.0 / 8.0, rel_tol=1e-12)


# ---------------------------------------------------------------------------
# test_compute_throughput
# ---------------------------------------------------------------------------

def test_compute_throughput():
    """Timestamps provided → throughput is computed correctly."""
    latencies = [10.0, 20.0, 30.0]
    # 3 timestamps spanning 2 seconds
    timestamps_ns = [0.0, 1_000_000_000.0, 2_000_000_000.0]
    result = compute(latencies, expected_count=3, warmup_count=0, timestamps_ns=timestamps_ns)
    # duration_s = (2e9 - 0) / 1e9 = 2
    # throughput = 3 / 2 = 1.5
    assert math.isclose(result.throughput, 1.5, rel_tol=1e-12)


# ---------------------------------------------------------------------------
# test_compute_out_of_order
# ---------------------------------------------------------------------------

def test_compute_out_of_order():
    """seq_nums with reversals → out_of_order_count > 0."""
    latencies = [10.0, 20.0, 30.0, 40.0, 50.0]
    seq_nums = [1, 3, 2, 4, 5]  # 3→2 is a reversal
    result = compute(latencies, expected_count=5, warmup_count=0, seq_nums=seq_nums)
    # diffs = [2, -1, 2, 1] → one negative → ooo = 1
    assert result.out_of_order_count == 1


# ---------------------------------------------------------------------------
# test_event_window_basic
# ---------------------------------------------------------------------------

def test_event_window_basic():
    """With simple timestamps, verify before/during/after partition correctly."""
    event_time_ns = 100_000_000_000  # 100 seconds

    # Build timestamps that clearly fall into each window
    # Default window durations are 30s each, buffer is 100ms
    # before: [70s, 99.9s)      → 70_000_000_000  …  99_899_999_999
    # during: [100.1s, 129.9s)  → 100_100_000_000 … 129_899_999_999
    # after:  [130.1s, 160s)    → 130_100_000_000 … 159_999_999_999

    before_ts = [80_000_000_000.0, 85_000_000_000.0, 90_000_000_000.0]
    during_ts = [110_000_000_000.0, 115_000_000_000.0, 120_000_000_000.0]
    after_ts = [140_000_000_000.0, 145_000_000_000.0]
    # Edge: exactly at event time — excluded by uncertainty buffer
    excluded_ts = [100_000_000_000.0, 99_950_000_000.0, 100_050_000_000.0]

    timestamps_ns = before_ts + during_ts + after_ts + excluded_ts
    latencies = [1.0] * len(timestamps_ns)  # all 1 ns

    report = compute_windows(timestamps_ns, latencies, event_time_ns)

    assert isinstance(report, EventWindowReport)
    assert report.event_time_ns == event_time_ns

    # before: 3 items
    assert report.before.count == 3
    assert report.before.window_name == "before"
    assert report.before.min_ns == 1.0

    # during: 3 items
    assert report.during.count == 3
    assert report.during.window_name == "during"

    # after: 2 items
    assert report.after.count == 2
    assert report.after.window_name == "after"

    # When all latencies are 1.0, deltas should be 0
    assert report.delta_p50_ms == 0.0
    assert report.delta_p95_ms == 0.0
    assert report.delta_p99_ms == 0.0
    assert report.delta_avg_ms == 0.0
    assert report.delta_stddev_ms == 0.0


def test_event_window_empty_windows():
    """Some windows may have no records => stats are zeroed."""
    timestamps_ns = [80_000_000_000.0, 85_000_000_000.0]
    latencies = [5.0, 10.0]
    event_time_ns = 100_000_000_000

    report = compute_windows(timestamps_ns, latencies, event_time_ns)
    # Only before has data; during and after are empty
    assert report.before.count == 2
    assert report.during.count == 0
    assert report.after.count == 0

    # Zeroed fields on empty windows
    assert report.during.p50_ns == 0
    assert report.after.max_ns == 0


# ---------------------------------------------------------------------------
# test_event_window_latency_values
# ---------------------------------------------------------------------------

def test_event_window_latency_values():
    """Verify percentiles are computed per-window, not globally."""
    event_time_ns = 100_000_000_000
    # Before: latencies [10, 20, 30]
    # During: latencies [100, 200, 300]
    timestamps = (
        [80_000_000_000.0, 85_000_000_000.0, 90_000_000_000.0]   # before
        + [110_000_000_000.0, 115_000_000_000.0, 120_000_000_000.0]  # during
    )
    lats = [10.0, 20.0, 30.0, 100.0, 200.0, 300.0]

    report = compute_windows(timestamps, lats, event_time_ns)

    assert report.before.count == 3
    assert report.before.avg_ns == 20.0

    assert report.during.count == 3
    assert report.during.avg_ns == 200.0

    # Deltas should be non-zero
    # (200 - 20) ns / 1_000_000 = 0.00018 ms
    assert report.delta_avg_ms == pytest.approx(0.00018, rel=1e-3)


# ---------------------------------------------------------------------------
# test_compare_runs_identical
# ---------------------------------------------------------------------------

def test_compare_runs_identical():
    """Two identical distributions should pass (within_threshold=True)."""
    baseline = WindowLatencyStats(
        window_name="baseline", count=100, min_ns=1_000_000, max_ns=10_000_000,
        avg_ns=5_000_000, stddev_ns=1_000_000,
        p50_ns=4_500_000, p90_ns=8_000_000, p95_ns=9_000_000, p99_ns=9_900_000,
        p999_ns=10_000_000, throughput=1000,
    )
    # Experiment identical to baseline
    experiment = WindowLatencyStats(**{**dataclasses.asdict(baseline), "window_name": "experiment"})

    result = compare_runs(baseline, experiment)

    assert result["within_threshold"] is True
    assert result["passed"] is True
    assert result["delta_p95_ms"] == 0.0
    assert result["delta_p99_ms"] == 0.0
    assert result["delta_avg_ms"] == 0.0


# ---------------------------------------------------------------------------
# test_compare_runs_different
# ---------------------------------------------------------------------------

def test_compare_runs_different():
    """Two very different distributions should fail (passed=False)."""
    baseline = WindowLatencyStats(
        window_name="baseline", count=100, min_ns=1_000_000, max_ns=10_000_000,
        avg_ns=5_000_000, stddev_ns=500_000,  # low stddev → tight auto-threshold
        p50_ns=4_500_000, p90_ns=8_000_000, p95_ns=9_000_000, p99_ns=9_900_000,
        p999_ns=10_000_000, throughput=1000,
    )
    # Experiment has p95 50ms higher → well beyond auto-threshold
    experiment = WindowLatencyStats(
        window_name="experiment", count=100, min_ns=1_000_000, max_ns=60_000_000,
        avg_ns=55_000_000, stddev_ns=5_000_000,
        p50_ns=54_500_000, p90_ns=58_000_000, p95_ns=59_000_000, p99_ns=59_900_000,
        p999_ns=60_000_000, throughput=1000,
    )

    result = compare_runs(baseline, experiment)

    # Auto noise_threshold = max(2 * 0.5, 0.5) = 1.0ms
    # delta_p95_ms = 59 - 9 = 50ms >> 1.0ms → not within threshold
    assert result["within_threshold"] is False
    assert result["passed"] is False
    assert "未通过" in result["conclusion"]


# ---------------------------------------------------------------------------
# test_compare_runs_custom_threshold
# ---------------------------------------------------------------------------

def test_compare_runs_custom_threshold():
    """Explicit noise_threshold_ms can make a large delta acceptable."""
    baseline = WindowLatencyStats(
        window_name="baseline", count=100, min_ns=1_000_000, max_ns=10_000_000,
        avg_ns=5_000_000, stddev_ns=500_000,
        p50_ns=4_500_000, p90_ns=8_000_000, p95_ns=9_000_000, p99_ns=9_900_000,
        p999_ns=10_000_000, throughput=1000,
    )
    experiment = WindowLatencyStats(
        window_name="experiment", count=100, min_ns=1_000_000, max_ns=60_000_000,
        avg_ns=55_000_000, stddev_ns=5_000_000,
        p50_ns=54_500_000, p90_ns=58_000_000, p95_ns=59_000_000, p99_ns=59_900_000,
        p999_ns=60_000_000, throughput=1000,
    )
    # delta_p95 = 50ms, threshold = 100ms → acceptable
    result = compare_runs(baseline, experiment, noise_threshold_ms=100.0)
    assert result["within_threshold"] is True
    assert result["passed"] is True


# ---------------------------------------------------------------------------
# test_window_latency_stats_ms_properties
# ---------------------------------------------------------------------------

def test_window_latency_stats_ms_properties():
    """Verify millisecond convenience properties."""
    stats = WindowLatencyStats(
        window_name="t", count=1, min_ns=1_000_000, max_ns=2_000_000,
        avg_ns=1_500_000, stddev_ns=500_000,
        p50_ns=1_000_000, p90_ns=1_500_000, p95_ns=1_800_000, p99_ns=1_900_000,
        p999_ns=2_000_000, throughput=1,
    )
    assert stats.min_ms == 1.0
    assert stats.max_ms == 2.0
    assert stats.avg_ms == 1.5
    assert stats.stddev_ms == 0.5
    assert stats.p50_ms == 1.0
    assert stats.p90_ms == 1.5
    assert stats.p95_ms == 1.8
    assert stats.p99_ms == 1.9
    assert stats.p999_ms == 2.0


# ---------------------------------------------------------------------------
# test_compute_with_timestamps_and_seq_nums
# ---------------------------------------------------------------------------

def test_compute_with_timestamps_and_seq_nums():
    """All optional parameters used together."""
    latencies = [10.0, 20.0, 30.0, 40.0, 50.0]
    timestamps_ns = [0.0, 1_000_000_000.0, 2_000_000_000.0, 3_000_000_000.0, 4_000_000_000.0]
    seq_nums = [0, 1, 3, 4, 5]  # missing seq 2 → gap
    result = compute(
        latencies, expected_count=6, warmup_count=0,
        seq_nums=seq_nums, timestamps_ns=timestamps_ns,
    )
    assert result.count == 5
    # throughput = 5 / (4e9 / 1e9) = 5/4 = 1.25
    assert math.isclose(result.throughput, 1.25, rel_tol=1e-12)
    # loss_rate = 1 - (5/6)
    assert math.isclose(result.loss_rate, 1.0 - 5.0 / 6.0, rel_tol=1e-12)


import dataclasses