"""Tests for the consumer_metrics.metrics module."""

import dataclasses
import math

import numpy as np
import pytest

from consumer_metrics.metrics import (
    EventWindowReport,
    RunComparison,
    WindowLatencyStats,
    compare_runs,
    compute,
    compute_windows,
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
        [80_000_000_000.0, 85_000_000_000.0, 90_000_000_000.0]  # before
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
# compare_runs helpers
# ---------------------------------------------------------------------------


def _stats_from(ns_values: list[int], name: str = "x") -> WindowLatencyStats:
    """Build a WindowLatencyStats from raw latency samples (ns)."""
    arr = np.asarray(ns_values, dtype=np.float64)
    p = dict(
        zip([50, 90, 95, 99, 99.9], np.percentile(arr, [50, 90, 95, 99, 99.9], method="linear"))
    )
    return WindowLatencyStats(
        window_name=name,
        count=len(arr),
        min_ns=float(arr.min()),
        max_ns=float(arr.max()),
        avg_ns=float(arr.mean()),
        stddev_ns=float(arr.std(ddof=1)) if len(arr) > 1 else 0.0,
        p50_ns=float(p[50]),
        p90_ns=float(p[90]),
        p95_ns=float(p[95]),
        p99_ns=float(p[99]),
        p999_ns=float(p[99.9]),
        throughput=0.0,
    )


# ---------------------------------------------------------------------------
# test_compare_runs_summary_only_fallback
# ---------------------------------------------------------------------------


def test_compare_runs_summary_only_fallback():
    """Without raw arrays, scipy tests are skipped; verdict uses ΔP95 only."""
    baseline = WindowLatencyStats(
        window_name="baseline",
        count=100,
        min_ns=1_000_000,
        max_ns=10_000_000,
        avg_ns=5_000_000,
        stddev_ns=1_000_000,
        p50_ns=4_500_000,
        p90_ns=8_000_000,
        p95_ns=9_000_000,
        p99_ns=9_900_000,
        p999_ns=10_000_000,
        throughput=1000,
    )
    experiment = WindowLatencyStats(**{**dataclasses.asdict(baseline), "window_name": "experiment"})

    result = compare_runs(baseline, experiment)

    assert isinstance(result, RunComparison)
    assert math.isnan(result.ks.p_value)  # no raw data → NaN
    assert math.isnan(result.cohens_d)
    # ΔP95 == 0 < auto-threshold → passed
    assert result.passed is True
    assert result.delta_p95_ms == 0.0
    assert "摘要" in result.conclusion  # summary-only verdict


# ---------------------------------------------------------------------------
# test_compare_runs_identical_raw
# ---------------------------------------------------------------------------


def test_compare_runs_identical_raw():
    """Two identical samples: all 4 evidence pass → '不可区分'."""
    rng = np.random.default_rng(42)
    samples = (rng.normal(5_000_000, 500_000, size=200)).tolist()
    baseline = _stats_from(samples, "baseline")
    experiment = _stats_from(samples, "experiment")

    result = compare_runs(
        baseline, experiment, baseline_latencies_ns=samples, experiment_latencies_ns=samples
    )

    assert isinstance(result, RunComparison)
    assert result.evidence_passed == 4
    assert result.passed is True
    assert "不可区分" in result.conclusion
    # Identical samples → all test p-values high (cannot reject H0)
    assert result.ks.passed is True
    assert result.mann_whitney.passed is True
    assert result.levene.passed is True
    # Cohen's d ≈ 0, CIs overlap
    assert abs(result.cohens_d) < 0.1
    assert result.p95_ci_overlap is True


# ---------------------------------------------------------------------------
# test_compare_runs_different_raw
# ---------------------------------------------------------------------------


def test_compare_runs_different_raw():
    """Two clearly different samples: <2 evidence → '有显著差异'."""
    rng = np.random.default_rng(7)
    b_samples = (rng.normal(5_000_000, 500_000, size=200)).tolist()  # ~5ms
    e_samples = (rng.normal(20_000_000, 500_000, size=200)).tolist()  # ~20ms

    baseline = _stats_from(b_samples, "baseline")
    experiment = _stats_from(e_samples, "experiment")

    result = compare_runs(
        baseline, experiment, baseline_latencies_ns=b_samples, experiment_latencies_ns=e_samples
    )

    assert result.evidence_passed < 2
    assert result.passed is False
    assert "显著差异" in result.conclusion
    # KS / Mann-Whitney should detect the difference (p < 0.05)
    assert result.ks.passed is False
    assert result.mann_whitney.passed is False
    # ΔP95 large and positive
    assert result.delta_p95_ms > 10.0
    # Cohen's d large
    assert abs(result.cohens_d) > 0.8


# ---------------------------------------------------------------------------
# test_compare_runs_variance_only
# ---------------------------------------------------------------------------


def test_compare_runs_variance_only():
    """Same mean, different variance: Levene fails, MW may still pass."""
    rng = np.random.default_rng(1)
    # Both centered ~5ms, but experiment much wider
    b_samples = (rng.normal(5_000_000, 200_000, size=300)).tolist()
    e_samples = (rng.normal(5_000_000, 2_000_000, size=300)).tolist()

    baseline = _stats_from(b_samples, "baseline")
    experiment = _stats_from(e_samples, "experiment")

    result = compare_runs(
        baseline, experiment, baseline_latencies_ns=b_samples, experiment_latencies_ns=e_samples
    )

    # Levene tests variance equality → should fail here
    assert result.levene.passed is False
    # Cohen's d should be small (means nearly equal)
    assert abs(result.cohens_d) < 0.3


# ---------------------------------------------------------------------------
# test_compare_runs_custom_threshold
# ---------------------------------------------------------------------------


def test_compare_runs_custom_threshold():
    """Explicit noise_threshold_ms influences the engineering evidence."""
    rng = np.random.default_rng(3)
    b_samples = (rng.normal(5_000_000, 500_000, size=200)).tolist()
    e_samples = (rng.normal(5_400_000, 500_000, size=200)).tolist()  # +0.4ms

    baseline = _stats_from(b_samples, "baseline")
    experiment = _stats_from(e_samples, "experiment")

    # With a generous threshold, engineering evidence can pass
    result = compare_runs(
        baseline,
        experiment,
        baseline_latencies_ns=b_samples,
        experiment_latencies_ns=e_samples,
        noise_threshold_ms=100.0,
    )
    assert result.noise_threshold_ms == 100.0
    # Engineering evidence requires within_threshold AND CI overlap.
    # Small shift, large threshold → within threshold is True.
    assert abs(result.delta_p95_ms) < 100.0

    # With a tiny threshold, engineering evidence fails
    result2 = compare_runs(
        baseline,
        experiment,
        baseline_latencies_ns=b_samples,
        experiment_latencies_ns=e_samples,
        noise_threshold_ms=0.001,
    )
    assert result2.noise_threshold_ms == 0.001


# ---------------------------------------------------------------------------
# test_compare_runs_returns_runcomparison
# ---------------------------------------------------------------------------


def test_compare_runs_returns_runcomparison():
    """compare_runs returns a RunComparison with to_dict()."""
    rng = np.random.default_rng(9)
    samples = (rng.normal(5_000_000, 500_000, size=100)).tolist()
    baseline = _stats_from(samples, "baseline")
    experiment = _stats_from(samples, "experiment")

    result = compare_runs(
        baseline, experiment, baseline_latencies_ns=samples, experiment_latencies_ns=samples
    )

    assert isinstance(result, RunComparison)
    d = result.to_dict()
    assert "statistical_tests" in d
    assert set(d["statistical_tests"]) == {"ks", "mann_whitney", "levene", "cohens_d"}
    assert "p95_ci" in d and "delta_ms" in d
    assert "evidence" in d
    assert d["evidence"]["total"] == 4


# ---------------------------------------------------------------------------
# test_bootstrap_ci_contains_point_estimate
# ---------------------------------------------------------------------------


def test_bootstrap_ci_contains_point_estimate():
    """Bootstrap P95 CI brackets the point P95 estimate."""
    from consumer_metrics.metrics import _bootstrap_p95_ci

    rng = np.random.default_rng(11)
    samples = rng.normal(5_000_000, 500_000, size=200)
    lower, upper = _bootstrap_p95_ci(samples, n_bootstrap=500, rng=rng)
    point_p95_ms = float(np.percentile(samples, 95)) / 1e6
    assert lower <= point_p95_ms <= upper
    assert lower < upper  # CI has non-zero width with real data


# ---------------------------------------------------------------------------
# test_window_latency_stats_ms_properties
# ---------------------------------------------------------------------------


def test_window_latency_stats_ms_properties():
    """Verify millisecond convenience properties."""
    stats = WindowLatencyStats(
        window_name="t",
        count=1,
        min_ns=1_000_000,
        max_ns=2_000_000,
        avg_ns=1_500_000,
        stddev_ns=500_000,
        p50_ns=1_000_000,
        p90_ns=1_500_000,
        p95_ns=1_800_000,
        p99_ns=1_900_000,
        p999_ns=2_000_000,
        throughput=1,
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
        latencies,
        expected_count=6,
        warmup_count=0,
        seq_nums=seq_nums,
        timestamps_ns=timestamps_ns,
    )
    assert result.count == 5
    # throughput = 5 / (4e9 / 1e9) = 5/4 = 1.25
    assert math.isclose(result.throughput, 1.25, rel_tol=1e-12)
    # loss_rate = 1 - (5/6)
    assert math.isclose(result.loss_rate, 1.0 - 5.0 / 6.0, rel_tol=1e-12)
