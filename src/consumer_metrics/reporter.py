"""
Output formatting for latency reports.
Supports: terminal (term), CSV, JSON, Markdown (md), aggregation comparisons.
"""

from __future__ import annotations

import csv
import json
import math
import os
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

from consumer_metrics.metrics import (
    EventWindowReport,
    RunComparison,
    StatTest,
    WindowLatencyStats,
)


def _ns_to_ms(ns: float) -> float:
    return ns / 1_000_000


def _fmt_ms(ms: float) -> str:
    return f"{ms:.3f}"


def _stats_row(stats: WindowLatencyStats) -> dict[str, str]:
    return {
        "count": str(stats.count),
        "min": _fmt_ms(stats.min_ms),
        "p50": _fmt_ms(stats.p50_ms),
        "p90": _fmt_ms(stats.p90_ms),
        "p95": _fmt_ms(stats.p95_ms),
        "p99": _fmt_ms(stats.p99_ms),
        "p999": _fmt_ms(stats.p999_ms),
        "max": _fmt_ms(stats.max_ms),
        "avg": _fmt_ms(stats.avg_ms),
        "stddev": _fmt_ms(stats.stddev_ms),
        "throughput": f"{stats.throughput:.1f}",
        "loss_rate": f"{stats.loss_rate * 100:.2f}%",
        "ooo": str(stats.out_of_order_count),
    }


# ── Terminal ──────────────────────────────────────────────────────────


def report_terminal(stats: WindowLatencyStats, metadata: dict | None = None) -> str:
    """Format report as terminal-friendly table."""
    lines: list[str] = []

    lines.append(f"\n{'═' * 55}")
    lines.append("  MQTT End-to-End Latency Report")
    lines.append(f"{'═' * 55}")

    if metadata:
        for k, v in metadata.items():
            lines.append(f"  {k}: {v}")

    lines.append(f"{'─' * 55}")
    lines.append(f"  Sent:      {metadata.get('sent', '?')}" if metadata else "")
    lines.append(f"  Received:  {stats.count}")
    if stats.loss_rate > 0:
        lines.append(f"  Dropped:   {stats.loss_rate * 100:.2f}%")
    lines.append(f"{'─' * 55}")
    lines.append(f"  {'':>8}  {'ms':>8}  {'ns':>12}")
    lines.append(f"  {'──':>8}  {'──':>8}  {'──':>12}")
    lines.append(f"  {'Min':>8}  {stats.min_ms:>8.3f}  {stats.min_ns:>12.0f}")
    lines.append(f"  {'P50':>8}  {stats.p50_ms:>8.3f}  {stats.p50_ns:>12.0f}")
    lines.append(f"  {'P90':>8}  {stats.p90_ms:>8.3f}  {stats.p90_ns:>12.0f}")
    lines.append(f"  {'P95':>8}  {stats.p95_ms:>8.3f}  {stats.p95_ns:>12.0f}")
    lines.append(f"  {'P99':>8}  {stats.p99_ms:>8.3f}  {stats.p99_ns:>12.0f}")
    lines.append(f"  {'P99.9':>8}  {stats.p999_ms:>8.3f}  {stats.p999_ns:>12.0f}")
    lines.append(f"  {'Max':>8}  {stats.max_ms:>8.3f}  {stats.max_ns:>12.0f}")
    lines.append(f"  {'Avg':>8}  {stats.avg_ms:>8.3f}  {stats.avg_ns:>12.0f}")
    lines.append(f"  {'Stddev':>8}  {stats.stddev_ms:>8.3f}  {stats.stddev_ns:>12.0f}")
    lines.append(f"{'─' * 55}")
    lines.append(f"  Throughput:  {stats.throughput:.1f} msg/s")
    lines.append(f"{'═' * 55}\n")

    return "\n".join(lines)


def event_window_terminal(report: EventWindowReport, metadata: dict | None = None) -> str:
    """Format event window analysis as terminal table."""
    lines: list[str] = []
    lines.append(f"\n{'═' * 70}")
    lines.append("  MQTT Latency — Event Window Analysis")
    lines.append(f"{'═' * 70}")
    if metadata:
        for k, v in metadata.items():
            lines.append(f"  {k}: {v}")
    event_iso = datetime.fromtimestamp(report.event_time_ns / 1e9, tz=UTC).isoformat()
    lines.append(f"  Event: {event_iso}")
    lines.append(f"{'─' * 70}")
    lines.append(f"  {'':>10}  {'Before':>10}  {'During':>10}  {'After':>10}  {'Δ(D-B)':>10}")
    lines.append(
        f"  {'──':>10}  {'────────':>10}  {'────────':>10}  {'────────':>10}  {'────────':>10}"
    )
    lines.append(
        f"  {'Count':>10}  {report.before.count:>10}  "
        f"{report.during.count:>10}  {report.after.count:>10}"
    )

    def _wrow(label: str, b: float, d: float, a: float, delta: float) -> str:
        return f"  {label:>10}  {b:>10.3f}  {d:>10.3f}  {a:>10.3f}  {delta:>+9.3f}"

    lines.append(
        _wrow(
            "P50",
            report.before.p50_ms,
            report.during.p50_ms,
            report.after.p50_ms,
            report.delta_p50_ms,
        )
    )
    lines.append(
        _wrow(
            "P95",
            report.before.p95_ms,
            report.during.p95_ms,
            report.after.p95_ms,
            report.delta_p95_ms,
        )
    )
    lines.append(
        _wrow(
            "P99",
            report.before.p99_ms,
            report.during.p99_ms,
            report.after.p99_ms,
            report.delta_p99_ms,
        )
    )
    lines.append(
        _wrow(
            "Avg",
            report.before.avg_ms,
            report.during.avg_ms,
            report.after.avg_ms,
            report.delta_avg_ms,
        )
    )
    lines.append(
        _wrow(
            "Stddev",
            report.before.stddev_ms,
            report.during.stddev_ms,
            report.after.stddev_ms,
            report.delta_stddev_ms,
        )
    )
    lines.append(f"{'═' * 70}\n")
    return "\n".join(lines)


def comparison_terminal(
    comparison: RunComparison,
    baseline: WindowLatencyStats | None = None,
    experiment: WindowLatencyStats | None = None,
    metadata: dict | None = None,
) -> str:
    """Format a RunComparison as a terminal report.

    ``baseline``/``experiment`` are accepted for call-site compatibility but
    ignored — the RunComparison already carries them.
    """
    c = comparison
    cohens_d = c.cohens_d
    b_ci = c.baseline_p95_ci
    e_ci = c.experiment_p95_ci

    def _mark(ok: bool) -> str:
        return "✓" if ok else "✗"

    def _pval_line(label: str, test: StatTest | None) -> str:
        if test is None:
            return f"  {label:<14} {'n/a (no raw data)':>34}"
        return (
            f"  {label:<14} stat={test.statistic:>8.4f}  p={test.p_value:.4f}  {_mark(test.passed)}"
        )

    def _row(label: str, b_ms: float, e_ms: float, d_ms: float) -> str:
        return f"  {label:>10}  {b_ms:>12.3f}  {e_ms:>12.3f}  {d_ms:>+9.3f}"

    lines: list[str] = []
    lines.append(f"\n{'═' * 68}")
    lines.append("  MQTT Latency — Baseline vs Experiment Comparison")
    lines.append(f"{'═' * 68}")
    if metadata:
        for k, v in metadata.items():
            lines.append(f"  {k}: {v}")
    lines.append(f"{'─' * 68}")
    lines.append(f"  {'':>10}  {'Baseline':>12}  {'Experiment':>12}  {'Δ':>10}")
    lines.append(f"  {'──':>10}  {'────────':>12}  {'──────────':>12}  {'──':>10}")
    lines.append(f"  {'Count':>10}  {c.baseline.count:>12}  {c.experiment.count:>12}")
    lines.append(_row("P50", c.baseline.p50_ms, c.experiment.p50_ms, c.delta_p50_ms))
    lines.append(_row("P95", c.baseline.p95_ms, c.experiment.p95_ms, c.delta_p95_ms))
    lines.append(_row("P99", c.baseline.p99_ms, c.experiment.p99_ms, c.delta_p99_ms))
    lines.append(_row("Avg", c.baseline.avg_ms, c.experiment.avg_ms, c.delta_avg_ms))
    lines.append(_row("Stddev", c.baseline.stddev_ms, c.experiment.stddev_ms, c.delta_stddev_ms))
    lines.append(f"{'─' * 68}")
    lines.append("  Statistical Tests:")
    lines.append(_pval_line("KS test", c.ks))
    lines.append(_pval_line("Mann-Whitney", c.mann_whitney))
    lines.append(_pval_line("Levene", c.levene))
    if math.isnan(cohens_d):
        lines.append(f"  {'Cohen\u0027s d':<14} {'n/a (no raw data)':>34}")
    else:
        negligible = abs(cohens_d) < 0.2
        tag = "negligible" if negligible else "notable"
        lines.append(f"  {'Cohen\u0027s d':<14} {cohens_d:>8.4f}  ({tag})  {_mark(negligible)}")
    lines.append(f"{'─' * 68}")
    lines.append("  P95 Confidence Intervals (95% bootstrap):")
    lines.append(f"    Baseline:     ({b_ci[0]:.3f}, {b_ci[1]:.3f}) ms")
    lines.append(f"    Experiment:   ({e_ci[0]:.3f}, {e_ci[1]:.3f}) ms")
    ov = "Yes" if c.p95_ci_overlap else "No"
    lines.append(f"    Overlap:      {ov}  {_mark(c.p95_ci_overlap)}")
    lines.append(f"{'─' * 68}")
    lines.append(f"  Noise Threshold: {c.noise_threshold_ms:.3f} ms")
    lines.append(f"  Evidence ({c.evidence_passed}/4):")
    for line in c.evidence_details:
        lines.append(f"    {line}")
    lines.append(f"{'─' * 68}")
    lines.append(f"  ★ CONCLUSION: {c.conclusion}")
    lines.append(f"{'═' * 68}\n")
    return "\n".join(lines)


def comparison_json(comparison: RunComparison, path: str, metadata: dict | None = None) -> str:
    """Write a RunComparison to JSON (dual-run verification report)."""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    data = {
        "metadata": metadata or {},
        "comparison": comparison.to_dict(),
    }
    with open(path, "w") as f:
        json.dump(data, f, indent=2)
    return f"JSON written to {path}"


# ── Aggregation-aware output ──────────────────────────────────────────


def _short_path(path: str, max_len: int = 50) -> str:
    """Truncate a long file path for display."""
    if len(path) <= max_len:
        return path
    return "…" + path[-(max_len - 1):]


def aggregation_terminal(
    baseline_group: Any,  # aggregator.ReportGroup (avoid circular import)
    experiment_group: Any,
    comparison: RunComparison | None = None,
    dynamic_threshold_ms: float | None = None,
    metadata: dict | None = None,
) -> str:
    """Format an aggregated comparison for the terminal.

    Shows per-run P95 breakdown, dynamic threshold info, and optionally
    appends the full comparison table.
    """
    lines: list[str] = []
    lines.append(f"\n{'═' * 68}")
    lines.append("  MQTT Latency — Aggregated Multi-Run Comparison")
    lines.append(f"{'═' * 68}")

    if metadata:
        for k, v in metadata.items():
            lines.append(f"  {k}: {v}")

    def _dump_group(group: Any) -> None:
        lines.append(f"{'─' * 68}")
        lines.append(f"  {group.name.title()} Group — {group.count} run(s)")
        for i, (p, p95) in enumerate(zip(group.paths, group.individual_p95s_ms, strict=True)):
            lines.append(f"    [{i + 1}] {_short_path(p)}  P95={p95:.3f} ms")
        merged = group.merged_latencies
        if merged is not None:
            lines.append("    ─────────────────────────────────────────")
            lines.append(
                f"    Merged: {len(merged):,} samples  "
                f"P95={group.merged_stats.p95_ms:.3f} ms"
            )
        else:
            lines.append("    ─────────────────────────────────────────")
            lines.append("    (no raw samples — summary stats averaged)")

    _dump_group(baseline_group)
    _dump_group(experiment_group)

    if dynamic_threshold_ms is not None and dynamic_threshold_ms > 0:
        p95s = baseline_group.individual_p95s_ms
        if len(p95s) >= 2:
            import numpy as np
            stddev = float(np.std(p95s, ddof=1))
            lines.append(f"{'─' * 68}")
            lines.append(f"  Dynamic Threshold: 3 × {stddev:.3f} ms (baseline P95 σ) = "
                         f"{3 * stddev:.3f} ms, floored at 1.000 ms")
            lines.append(f"  ─> noise_threshold = {dynamic_threshold_ms:.3f} ms")

    if comparison is not None:
        lines.append("")
        lines.append(comparison_terminal(comparison, metadata=None))

    return "\n".join(lines)


# ── CSV ───────────────────────────────────────────────────────────────


def report_csv(stats: WindowLatencyStats, path: str, metadata: dict | None = None) -> str:
    """Write CSV report and return as string."""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", newline="") as f:
        if metadata:
            f.write(f"# broker={metadata.get('broker', '')}\n")
            f.write(f"# topic={metadata.get('topic', '')}\n")
            f.write(f"# qos={metadata.get('qos', '')}\n")
            f.write(f"# sent={metadata.get('sent', '')},received={stats.count}\n")
        writer = csv.writer(f)
        writer.writerow(["metric", "value_ms", "value_ns"])
        for field in ["min", "p50", "p90", "p95", "p99", "p999", "max", "avg", "stddev"]:
            ms = getattr(stats, f"{field}_ms", 0)
            ns = getattr(stats, f"{field}_ns", 0)
            writer.writerow([field, round(ms, 3), round(ns, 0)])
        writer.writerow(["throughput", round(stats.throughput, 1), 0])
        writer.writerow(["loss_rate", round(stats.loss_rate * 100, 2), 0])
    return f"CSV written to {path}"


# ── JSON ──────────────────────────────────────────────────────────────


def _stats_json(stats: WindowLatencyStats) -> dict[str, Any]:
    return {
        "count": stats.count,
        "min_ms": round(stats.min_ms, 3),
        "p50_ms": round(stats.p50_ms, 3),
        "p90_ms": round(stats.p90_ms, 3),
        "p95_ms": round(stats.p95_ms, 3),
        "p99_ms": round(stats.p99_ms, 3),
        "p999_ms": round(stats.p999_ms, 3),
        "max_ms": round(stats.max_ms, 3),
        "avg_ms": round(stats.avg_ms, 3),
        "stddev_ms": round(stats.stddev_ms, 3),
        "throughput": round(stats.throughput, 1),
        "loss_rate_pct": round(stats.loss_rate * 100, 2),
        "out_of_order": stats.out_of_order_count,
    }


def report_json(
    stats: WindowLatencyStats,
    path: str,
    metadata: dict | None = None,
    latencies_ns: Sequence[float] | None = None,
) -> str:
    """Write JSON report.

    When ``latencies_ns`` is supplied the raw latency samples are embedded
    under ``samples.latencies_ns`` so that the dual-run comparison can feed
    them to scipy (KS / Mann-Whitney / Levene / bootstrap CI) — summary
    stats alone are not enough to run those tests.
    """
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    data: dict[str, Any] = {
        "metadata": metadata or {},
        "summary": _stats_json(stats),
    }
    if latencies_ns is not None:
        data["samples"] = {"latencies_ns": [int(x) for x in latencies_ns]}
    with open(path, "w") as f:
        json.dump(data, f, indent=2)
    return f"JSON written to {path}"


# ── Markdown ──────────────────────────────────────────────────────────


def report_markdown(stats: WindowLatencyStats, path: str, metadata: dict | None = None) -> str:
    """Write Markdown report."""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)

    lines = ["# MQTT 延迟测试报告\n"]
    if metadata:
        lines.append("## 测试信息\n")
        for k, v in metadata.items():
            lines.append(f"- **{k}**: {v}")
        lines.append("")

    lines.append("## 延迟统计\n")
    lines.append("| 指标 | 值 (ms) | 值 (ns) |")
    lines.append("|------|---------|---------|")
    for field in ["min", "p50", "p90", "p95", "p99", "p999", "max", "avg", "stddev"]:
        ms = getattr(stats, f"{field}_ms", 0)
        ns = getattr(stats, f"{field}_ns", 0)
        lines.append(f"| {field} | {ms:.3f} | {ns:.0f} |")

    lines.append(f"\n**Throughput**: {stats.throughput:.1f} msg/s")
    lines.append(f"**丢包率**: {stats.loss_rate * 100:.2f}%")
    lines.append(f"**乱序数**: {stats.out_of_order_count}")

    content = "\n".join(lines)
    with open(path, "w") as f:
        f.write(content)
    return f"Markdown written to {path}"


# ── Dispatcher ────────────────────────────────────────────────────────


def output(
    stats: WindowLatencyStats,
    mode: str = "term",
    path: str | None = None,
    metadata: dict | None = None,
    latencies_ns: Sequence[float] | None = None,
) -> None:
    """Dispatch to the appropriate output format."""
    if mode == "term":
        print(report_terminal(stats, metadata))
    elif mode == "csv":
        p = path or "results/latencies.csv"
        print(report_csv(stats, p, metadata))
    elif mode == "json":
        p = path or "results/report.json"
        print(report_json(stats, p, metadata, latencies_ns=latencies_ns))
    elif mode == "md":
        p = path or "results/report.md"
        print(report_markdown(stats, p, metadata))
    else:
        print(report_terminal(stats, metadata))
