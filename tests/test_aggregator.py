"""Tests for the consumer_metrics.aggregator module.

Covers:
  - resolve_report_paths: file, directory, glob, error cases
  - load_report: with/without raw samples
  - ReportGroup: merged latencies, merged stats, has_raw_samples
  - load_reports: end-to-end loading from directory
  - compute_dynamic_threshold: basic, single run, floor
"""

from __future__ import annotations

import json
import math

import numpy as np
import pytest

from consumer_metrics.aggregator import (
    ReportGroup,
    compute_dynamic_threshold,
    load_report,
    load_reports,
    resolve_report_paths,
)

# ---------------------------------------------------------------------------
# Helpers: build fake JSON reports on disk
# ---------------------------------------------------------------------------


def _make_report_json(
    latencies_ns: list[int] | None = None,
    **summary_overrides: float,
) -> str:
    """Generate a JSON report string matching the subscriber output format."""
    has_raw = latencies_ns is not None
    n = len(latencies_ns) if has_raw else 100
    if has_raw and n > 0:
        arr = np.asarray(latencies_ns, dtype=np.float64)
    elif has_raw:
        # Empty list: produce a report with count 0
        arr = np.empty(0, dtype=np.float64)
    else:
        arr = np.random.default_rng(42).normal(5_000_000, 500_000, size=n)

    p = {50: 0, 90: 0, 95: 0, 99: 0, 99.9: 0}
    if len(arr) > 0:
        ps = np.percentile(arr, list(p.keys()), method="linear")
        p = dict(zip(p.keys(), ps))

    summary = {
        "count": len(arr) if has_raw else n,
        "min_ms": round(float(arr.min()) / 1e6, 3) if len(arr) > 0 else 0,
        "max_ms": round(float(arr.max()) / 1e6, 3) if len(arr) > 0 else 0,
        "avg_ms": round(float(arr.mean()) / 1e6, 3) if len(arr) > 0 else 0,
        "stddev_ms": round(float(arr.std(ddof=1)) / 1e6, 3) if len(arr) > 1 else 0,
        "p50_ms": round(float(p[50]) / 1e6, 3),
        "p90_ms": round(float(p[90]) / 1e6, 3),
        "p95_ms": round(float(p[95]) / 1e6, 3),
        "p99_ms": round(float(p[99]) / 1e6, 3),
        "p999_ms": round(float(p[99.9]) / 1e6, 3),
        "throughput": 1000.0,
    }
    summary.update(summary_overrides)

    data: dict = {"metadata": {}, "summary": summary}
    if latencies_ns is not None:
        data["samples"] = {"latencies_ns": latencies_ns}
    return json.dumps(data)


def _create_report(
    tmp_path,
    name: str,
    latencies_ns: list[int] | None = None,
    **summary_overrides: float,
) -> str:
    """Create a JSON report file in tmp_path and return its path."""
    path = tmp_path / name
    path.write_text(_make_report_json(latencies_ns=latencies_ns, **summary_overrides))
    return str(path)


# ---------------------------------------------------------------------------
# resolve_report_paths
# ---------------------------------------------------------------------------


class TestResolveReportPaths:
    def test_single_file(self, tmp_path):
        p = _create_report(tmp_path, "report.json")
        assert resolve_report_paths(p) == [p]

    def test_file_not_found(self):
        with pytest.raises(FileNotFoundError, match="not found"):
            resolve_report_paths("/nonexistent/report.json")

    def test_directory(self, tmp_path):
        _create_report(tmp_path, "a.json")
        _create_report(tmp_path, "b.json")
        _create_report(tmp_path, "c.json")
        files = resolve_report_paths(str(tmp_path))
        assert len(files) == 3
        # Must be sorted
        assert all(f.endswith(".json") for f in files)
        assert files[0].endswith("a.json")
        assert files[2].endswith("c.json")

    def test_directory_filters_non_json(self, tmp_path):
        _create_report(tmp_path, "r1.json")
        (tmp_path / "notes.txt").write_text("not a report")
        files = resolve_report_paths(str(tmp_path))
        assert len(files) == 1

    def test_directory_empty(self, tmp_path):
        with pytest.raises(FileNotFoundError, match="No JSON"):
            resolve_report_paths(str(tmp_path))

    def test_directory_not_found(self):
        with pytest.raises(FileNotFoundError):
            resolve_report_paths("/nonexistent/dir/")

    def test_glob_pattern(self, tmp_path):
        _create_report(tmp_path, "baseline-001.json")
        _create_report(tmp_path, "baseline-002.json")
        _create_report(tmp_path, "experiment-001.json")
        pattern = str(tmp_path / "baseline-*.json")
        files = resolve_report_paths(pattern)
        assert len(files) == 2
        assert all("baseline" in f for f in files)

    def test_glob_no_match(self, tmp_path):
        pattern = str(tmp_path / "nonexistent-*.json")
        with pytest.raises(FileNotFoundError, match="No files matched"):
            resolve_report_paths(pattern)


# ---------------------------------------------------------------------------
# load_report
# ---------------------------------------------------------------------------


class TestLoadReport:
    def test_with_raw_samples(self, tmp_path):
        latencies = [1_000_000, 2_000_000, 3_000_000]
        path = _create_report(tmp_path, "report.json", latencies_ns=latencies)
        stats, raw = load_report(path)
        assert stats.count == 3
        assert stats.min_ms == 1.0
        assert stats.max_ms == 3.0
        assert raw == latencies

    def test_without_raw_samples(self, tmp_path):
        path = _create_report(tmp_path, "report.json", latencies_ns=None)
        stats, raw = load_report(path)
        assert stats.count == 100  # default from _make_report_json
        assert raw is None

    def test_empty_latencies(self, tmp_path):
        path = _create_report(tmp_path, "report.json", latencies_ns=[])
        stats, raw = load_report(path)
        assert stats.count == 0
        assert raw == []

    def test_custom_metadata_fields(self, tmp_path):
        """loss_rate_pct and out_of_order are parsed correctly."""
        content = json.dumps({
            "metadata": {},
            "summary": {
                "count": 10, "min_ms": 1.0, "max_ms": 10.0,
                "avg_ms": 5.0, "stddev_ms": 2.0,
                "p50_ms": 4.5, "p90_ms": 8.0, "p95_ms": 9.0,
                "p99_ms": 9.5, "p999_ms": 10.0,
                "throughput": 100.0,
                "loss_rate_pct": 3.5,
                "out_of_order": 2,
            },
        })
        path = tmp_path / "meta.json"
        path.write_text(content)
        stats, raw = load_report(str(path))
        assert raw is None
        assert stats.loss_rate == 0.035  # 3.5% / 100
        assert stats.out_of_order_count == 2


# ---------------------------------------------------------------------------
# ReportGroup
# ---------------------------------------------------------------------------


class TestReportGroup:
    def test_merged_latencies_all_present(self, tmp_path):
        _create_report(tmp_path, "r1.json", latencies_ns=[1, 2, 3])
        _create_report(tmp_path, "r2.json", latencies_ns=[4, 5])
        _create_report(tmp_path, "r3.json", latencies_ns=[6])
        group = load_reports("baseline", str(tmp_path))
        assert group.count == 3
        merged = group.merged_latencies
        assert merged == [1, 2, 3, 4, 5, 6]

    def test_merged_latencies_some_none(self, tmp_path):
        _create_report(tmp_path, "r1.json", latencies_ns=[1, 2])
        _create_report(tmp_path, "r2.json", latencies_ns=None)  # no raw samples
        _create_report(tmp_path, "r3.json", latencies_ns=[3])

        # Can't use load_reports since one file lacks samples key.
        # Manually load.
        stats1, raw1 = load_report(str(tmp_path / "r1.json"))
        stats2, raw2 = load_report(str(tmp_path / "r2.json"))
        stats3, raw3 = load_report(str(tmp_path / "r3.json"))
        group = ReportGroup(
            name="test",
            paths=[str(tmp_path / "r1.json"), str(tmp_path / "r2.json"), str(tmp_path / "r3.json")],
            stats_list=[stats1, stats2, stats3],
            latencies_list=[raw1, raw2, raw3],
            individual_p95s_ms=[stats1.p95_ms, stats2.p95_ms, stats3.p95_ms],
        )
        merged = group.merged_latencies
        assert merged == [1, 2, 3]  # skips None
        assert not group.has_raw_samples  # r2 has None

    def test_merged_latencies_all_none(self, tmp_path):
        paths = [
            _create_report(tmp_path, "r1.json", latencies_ns=None),
            _create_report(tmp_path, "r2.json", latencies_ns=None),
        ]
        stats1, raw1 = load_report(paths[0])
        stats2, raw2 = load_report(paths[1])
        group = ReportGroup(
            name="test", paths=paths,
            stats_list=[stats1, stats2],
            latencies_list=[raw1, raw2],
            individual_p95s_ms=[stats1.p95_ms, stats2.p95_ms],
        )
        assert group.merged_latencies is None

    def test_merged_stats_from_raw(self, tmp_path):
        """merged_stats recomputes from concatenated latencies."""
        _create_report(tmp_path, "r1.json", latencies_ns=[1_000_000, 2_000_000, 3_000_000])
        _create_report(tmp_path, "r2.json", latencies_ns=[4_000_000, 5_000_000])
        group = load_reports("test", str(tmp_path))
        stats = group.merged_stats
        # Merged: [1,2,3,4,5] million ns → avg = 3ms
        assert stats.count == 5
        assert stats.min_ns == 1_000_000
        assert stats.max_ns == 5_000_000
        assert stats.avg_ns == 3_000_000
        assert math.isclose(stats.p50_ns, 3_000_000, rel_tol=1e-2)

    def test_merged_stats_fallback_average(self, tmp_path):
        """Without raw samples, merged_stats averages summary stats."""
        _create_report(tmp_path, "r1.json", latencies_ns=None, p95_ms=5.0)
        _create_report(tmp_path, "r2.json", latencies_ns=None, p95_ms=7.0)
        group = load_reports("test", str(tmp_path))
        stats = group.merged_stats
        assert stats.count > 0
        assert not group.has_raw_samples
        # p95_ms should be average of 5.0 and 7.0
        assert math.isclose(stats.p95_ns, 6_000_000, rel_tol=0.1)

    def test_has_raw_samples(self, tmp_path):
        _create_report(tmp_path, "r1.json", latencies_ns=[1])
        _create_report(tmp_path, "r2.json", latencies_ns=[2])
        group = load_reports("test", str(tmp_path))
        assert group.has_raw_samples

    def test_individual_p95s_ms(self, tmp_path):
        _create_report(tmp_path, "r1.json", latencies_ns=[1_000_000] * 100)
        _create_report(tmp_path, "r2.json", latencies_ns=[2_000_000] * 100)
        group = load_reports("test", str(tmp_path))
        assert len(group.individual_p95s_ms) == 2
        # P95 of constant array = the value itself (in ms)
        assert math.isclose(group.individual_p95s_ms[0], 1.0, rel_tol=1e-2)
        assert math.isclose(group.individual_p95s_ms[1], 2.0, rel_tol=1e-2)


# ---------------------------------------------------------------------------
# load_reports
# ---------------------------------------------------------------------------


class TestLoadReports:
    def test_load_directory(self, tmp_path):
        _create_report(tmp_path, "a.json", latencies_ns=[1])
        _create_report(tmp_path, "b.json", latencies_ns=[2])
        group = load_reports("baseline", str(tmp_path))
        assert group.name == "baseline"
        assert group.count == 2
        assert group.has_raw_samples

    def test_load_single_file(self, tmp_path):
        path = _create_report(tmp_path, "single.json", latencies_ns=[10])
        group = load_reports("experiment", path)
        assert group.count == 1
        assert group.name == "experiment"
        assert group.merged_latencies == [10]

    def test_load_with_missing_field_raises(self, tmp_path):
        """Missing 'summary' key should raise KeyError."""
        p = tmp_path / "bad.json"
        p.write_text('{"metadata": {}}')
        with pytest.raises(KeyError):
            load_reports("test", str(p))


# ---------------------------------------------------------------------------
# compute_dynamic_threshold
# ---------------------------------------------------------------------------


class TestComputeDynamicThreshold:
    def test_two_runs_varied(self, tmp_path):
        """Two runs with different P95s → threshold = max(3*σ, 1.0)."""
        _create_report(tmp_path, "r1.json", latencies_ns=[1_000_000] * 100)
        _create_report(tmp_path, "r2.json", latencies_ns=[2_000_000] * 100)
        group = load_reports("baseline", str(tmp_path))
        threshold = compute_dynamic_threshold(group)
        # P95s = [1.0, 2.0]; stddev ≈ 0.707; 3*σ ≈ 2.121
        assert threshold >= 1.0
        assert threshold > 2.0  # 3 * 0.707 ≈ 2.12

    def test_single_run(self, tmp_path):
        """Fewer than 2 runs → returns 0.0 (use compare_runs auto)."""
        path = _create_report(tmp_path, "r1.json", latencies_ns=[1_000_000] * 100)
        group = load_reports("baseline", path)
        threshold = compute_dynamic_threshold(group)
        assert threshold == 0.0

    def test_identical_runs_floored(self, tmp_path):
        """Runs with identical P95s → σ=0 → threshold = min_threshold_ms (1.0)."""
        _create_report(tmp_path, "r1.json", latencies_ns=[5_000_000] * 200)
        _create_report(tmp_path, "r2.json", latencies_ns=[5_000_000] * 200)
        group = load_reports("baseline", str(tmp_path))
        threshold = compute_dynamic_threshold(group)
        # stddev ≈ 0 → max(0, 1.0) = 1.0
        assert math.isclose(threshold, 1.0, rel_tol=0.01)

    def test_three_runs(self, tmp_path):
        """Three runs → correct stddev with ddof=1."""
        _create_report(tmp_path, "r1.json", latencies_ns=[3_000_000] * 100)
        _create_report(tmp_path, "r2.json", latencies_ns=[5_000_000] * 100)
        _create_report(tmp_path, "r3.json", latencies_ns=[7_000_000] * 100)
        group = load_reports("baseline", str(tmp_path))
        threshold = compute_dynamic_threshold(group)
        # P95s ≈ [3.0, 5.0, 7.0]; stddev ≈ 2.0; 3*σ = 6.0
        assert threshold >= 5.0


# ---------------------------------------------------------------------------
# Integration: aggregation + comparison flow
# ---------------------------------------------------------------------------


class TestAggregationIntegration:
    """End-to-end: load multiple baselines → merge → compare with experiment."""

    def test_merged_compare_identical_distributions(self, tmp_path):
        """Two baseline runs + one experiment run with same distribution → passed."""
        from consumer_metrics.metrics import compare_runs

        rng = np.random.default_rng(42)
        shared = rng.normal(5_000_000, 500_000, size=300).tolist()

        # Split into 3 batches: 2 baselines + 1 experiment
        b1 = shared[:100]
        b2 = shared[100:200]
        e1 = shared[200:300]

        _create_report(tmp_path, "baseline-1.json", latencies_ns=b1)
        _create_report(tmp_path, "baseline-2.json", latencies_ns=b2)
        _create_report(tmp_path, "experiment-1.json", latencies_ns=e1)

        baseline_group = load_reports("baseline", str(tmp_path))
        experiment_group = load_reports("experiment", str(tmp_path / "experiment-1.json"))

        result = compare_runs(
            baseline_group.merged_stats,
            experiment_group.merged_stats,
            noise_threshold_ms=compute_dynamic_threshold(baseline_group),
            baseline_latencies_ns=baseline_group.merged_latencies,
            experiment_latencies_ns=experiment_group.merged_latencies,
        )
        # Same distribution → likely passed
        assert result.passed is True
        assert result.evidence_passed >= 2

    def test_merged_compare_shifted_distributions(self, tmp_path):
        """Two baseline runs + shifted experiment → failed."""
        from consumer_metrics.metrics import compare_runs

        rng = np.random.default_rng(7)
        b1 = rng.normal(5_000_000, 500_000, size=150).tolist()
        b2 = rng.normal(5_000_000, 500_000, size=150).tolist()
        e1 = rng.normal(20_000_000, 500_000, size=150).tolist()  # ~20ms, way different

        _create_report(tmp_path, "baseline-1.json", latencies_ns=b1)
        _create_report(tmp_path, "baseline-2.json", latencies_ns=b2)
        _create_report(tmp_path, "experiment-1.json", latencies_ns=e1)

        baseline_group = load_reports("baseline", str(tmp_path))
        experiment_group = load_reports("experiment", str(tmp_path / "experiment-1.json"))

        result = compare_runs(
            baseline_group.merged_stats,
            experiment_group.merged_stats,
            noise_threshold_ms=compute_dynamic_threshold(baseline_group),
            baseline_latencies_ns=baseline_group.merged_latencies,
            experiment_latencies_ns=experiment_group.merged_latencies,
        )
        assert result.passed is False
        assert result.evidence_passed < 2
