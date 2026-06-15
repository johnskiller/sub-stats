"""
Multi-run report aggregation.

Merges multiple JSON latency reports into groups (baseline / experiment),
providing aggregate statistics and dynamic noise thresholds.

Key design principles (P2):
  1. Merge ``samples.latencies_ns`` arrays — not just summary averages —
     so subsequent KS / Mann-Whitney / bootstrap CI have raw data to work with.
  2. Dynamic noise threshold from multiple baselines:
     ``max(3 × stddev(baseline_P95s), 1.0 ms)``
  3. Memory-efficient concatenation via ``numpy.concatenate``.
  4. Support directories, glob patterns, or single files as input.
"""

from __future__ import annotations

import dataclasses
import glob
import json
import os

import numpy as np

from consumer_metrics.metrics import WindowLatencyStats, compute

# ── Path resolution ────────────────────────────────────────────────────


def resolve_report_paths(path_or_pattern: str) -> list[str]:
    """Resolve *path_or_pattern* to a sorted list of JSON report file paths.

    Resolution order:
      1. If it is a directory → list ``*.json`` files inside (sorted).
      2. If it contains glob wildcards (``*?[``) → expand via ``glob.glob``.
      3. Otherwise → treat as a single file path.

    Raises ``FileNotFoundError`` when nothing matches.
    """
    if os.path.isdir(path_or_pattern):
        files = sorted(
            os.path.join(path_or_pattern, f)
            for f in os.listdir(path_or_pattern)
            if f.endswith(".json")
        )
        if not files:
            raise FileNotFoundError(f"No JSON report files found in directory: {path_or_pattern}")
        return files

    if any(c in path_or_pattern for c in "*?["):
        files = sorted(glob.glob(path_or_pattern))
        if not files:
            raise FileNotFoundError(f"No files matched pattern: {path_or_pattern}")
        return files

    if not os.path.exists(path_or_pattern):
        raise FileNotFoundError(f"Report file not found: {path_or_pattern}")
    return [path_or_pattern]


# ── Single report loading ──────────────────────────────────────────────


def load_report(path: str) -> tuple[WindowLatencyStats, list[int] | None]:
    """Load a single JSON report into (WindowLatencyStats, raw_latencies_ns)."""
    with open(path) as f:
        data = json.load(f)
    s = data["summary"]
    stats = WindowLatencyStats(
        window_name="all",
        count=s["count"],
        min_ns=s["min_ms"] * 1_000_000,
        max_ns=s["max_ms"] * 1_000_000,
        avg_ns=s["avg_ms"] * 1_000_000,
        stddev_ns=s["stddev_ms"] * 1_000_000,
        p50_ns=s["p50_ms"] * 1_000_000,
        p90_ns=s["p90_ms"] * 1_000_000,
        p95_ns=s["p95_ms"] * 1_000_000,
        p99_ns=s["p99_ms"] * 1_000_000,
        p999_ns=s["p999_ms"] * 1_000_000,
        throughput=s["throughput"],
        loss_rate=s.get("loss_rate_pct", 0) / 100,
        out_of_order_count=s.get("out_of_order", 0),
    )
    raw = None
    if "samples" in data and "latencies_ns" in data["samples"]:
        raw = list(data["samples"]["latencies_ns"])
    return stats, raw


# ── Group loading ──────────────────────────────────────────────────────


@dataclasses.dataclass
class ReportGroup:
    """A group of reports loaded from multiple JSON files.

    Attributes:
        name: Human-readable group label (e.g. ``"baseline"``).
        paths: All resolved file paths in this group.
        stats_list: One ``WindowLatencyStats`` per source file.
        latencies_list: One raw-latency list per source file
            (``None`` entries mean the file lacks raw samples).
        individual_p95s_ms: P95 latency (ms) for each source file.
    """

    name: str
    paths: list[str]
    stats_list: list[WindowLatencyStats]
    latencies_list: list[list[int] | None]
    individual_p95s_ms: list[float]

    @property
    def count(self) -> int:
        """Number of source reports."""
        return len(self.paths)

    @property
    def has_raw_samples(self) -> bool:
        """True if **all** reports carry raw latency samples."""
        return all(arr is not None for arr in self.latencies_list)

    @property
    def merged_latencies(self) -> list[int] | None:
        """Concatenated raw latency array across all reports.

        Returns ``None`` when no report has raw samples.
        Uses ``numpy.concatenate`` for O(n) memory-efficient merge.
        """
        non_empty: list[np.ndarray] = []
        for arr in self.latencies_list:
            if arr is not None and len(arr) > 0:
                non_empty.append(np.asarray(arr, dtype=np.int64))
        if not non_empty:
            return None
        return np.concatenate(non_empty).tolist()

    @property
    def merged_stats(self) -> WindowLatencyStats:
        """Aggregate ``WindowLatencyStats`` computed from merged raw latencies.

        Falls back to mean-of-summary-stats when raw samples are unavailable.
        """
        merged = self.merged_latencies
        if merged is not None:
            merged_ns_float = [float(x) for x in merged]
            return compute(merged_ns_float, expected_count=len(merged), warmup_count=0)
        # Fallback: average summary statistics across all source reports
        return _average_stats(self.stats_list)


def load_reports(name: str, path_or_pattern: str) -> ReportGroup:
    """Load all JSON reports from *path_or_pattern* into a ``ReportGroup``.

    Args:
        name: Group label (``"baseline"`` or ``"experiment"``).
        path_or_pattern: File path, directory, or glob pattern.

    Returns:
        A ``ReportGroup`` with all loaded reports.
    """
    paths = resolve_report_paths(path_or_pattern)
    stats_list: list[WindowLatencyStats] = []
    latencies_list: list[list[int] | None] = []
    p95s: list[float] = []

    for p in paths:
        stats, raw = load_report(p)
        stats_list.append(stats)
        latencies_list.append(raw)
        if raw is not None and len(raw) > 0:
            arr = np.asarray(raw, dtype=np.float64)
            p95_ns = float(np.percentile(arr, 95))
            p95s.append(p95_ns / 1_000_000)
        else:
            p95s.append(stats.p95_ms)

    return ReportGroup(
        name=name,
        paths=paths,
        stats_list=stats_list,
        latencies_list=latencies_list,
        individual_p95s_ms=p95s,
    )


# ── Dynamic noise threshold ────────────────────────────────────────────


def compute_dynamic_threshold(
    report_group: ReportGroup,
    min_threshold_ms: float = 1.0,
) -> float:
    """Compute a dynamic noise threshold from multiple baseline runs.

    Algorithm:
        1. Collect P95 latency (ms) for each individual run in *report_group*.
        2. Compute sample stddev of those P95s (``ddof=1``).
        3. Return ``max(3 × stddev, min_threshold_ms)``.

    When fewer than 2 runs are available, returns ``0.0`` to signal
    "fall back to the default auto-threshold in ``compare_runs``".
    """
    if report_group.count < 2:
        return 0.0
    p95s = np.asarray(report_group.individual_p95s_ms, dtype=np.float64)
    stddev = float(np.std(p95s, ddof=1))
    return max(3.0 * stddev, min_threshold_ms)


# ── Fallback helpers ───────────────────────────────────────────────────


def _average_stats(stats_list: list[WindowLatencyStats]) -> WindowLatencyStats:
    """Compute mean-of-summary-stats when raw samples are unavailable."""
    n = len(stats_list)
    if n == 0:
        return WindowLatencyStats(
            window_name="aggregated", count=0,
            **{k: 0.0 for k in _ZERO_FLOAT_FIELDS},
            out_of_order_count=0,
        )
    total_count = sum(s.count for s in stats_list)
    return WindowLatencyStats(
        window_name="aggregated",
        count=total_count,
        min_ns=min(s.min_ns for s in stats_list),
        max_ns=max(s.max_ns for s in stats_list),
        avg_ns=sum(s.avg_ns * s.count for s in stats_list) / total_count if total_count else 0.0,
        stddev_ns=sum(s.stddev_ns for s in stats_list) / n,  # rough pooled approximation
        p50_ns=sum(s.p50_ns for s in stats_list) / n,
        p90_ns=sum(s.p90_ns for s in stats_list) / n,
        p95_ns=sum(s.p95_ns for s in stats_list) / n,
        p99_ns=sum(s.p99_ns for s in stats_list) / n,
        p999_ns=sum(s.p999_ns for s in stats_list) / n,
        throughput=sum(s.throughput for s in stats_list) / n,
        loss_rate=sum(s.loss_rate for s in stats_list) / n,
        out_of_order_count=int(sum(s.out_of_order_count for s in stats_list)),
    )


_ZERO_FLOAT_FIELDS = (
    "min_ns max_ns avg_ns stddev_ns p50_ns p90_ns p95_ns p99_ns p999_ns "
    "throughput loss_rate"
)
_ZERO_INT_FIELDS = ("out_of_order_count",)
