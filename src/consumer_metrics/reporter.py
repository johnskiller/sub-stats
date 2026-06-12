"""
Output formatting for latency reports.
Supports: terminal (term), CSV, JSON, Markdown (md).
"""

from __future__ import annotations

import csv
import json
import os
import sys
from datetime import datetime, timezone
from typing import Any, TextIO

from consumer_metrics.metrics import WindowLatencyStats, EventWindowReport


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
        "loss_rate": f"{stats.loss_rate*100:.2f}%",
        "ooo": str(stats.out_of_order_count),
    }


# ── Terminal ──────────────────────────────────────────────────────────


def report_terminal(stats: WindowLatencyStats, metadata: dict | None = None) -> str:
    """Format report as terminal-friendly table."""
    lines: list[str] = []
    sep = "─" * 55

    lines.append(f"\n{'═' * 55}")
    lines.append("  MQTT End-to-End Latency Report")
    lines.append(f"{'═' * 55}")

    if metadata:
        for k, v in metadata.items():
            lines.append(f"  {k}: {v}")

    lines.append(f"{'─' * 55}")
    r = _stats_row(stats)
    lines.append(f"  Sent:      {metadata.get('sent', '?')}" if metadata else "")
    lines.append(f"  Received:  {stats.count}")
    if stats.loss_rate > 0:
        lines.append(f"  Dropped:   {stats.loss_rate*100:.2f}%")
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
    sep = "─" * 70
    lines.append(f"\n{'═' * 70}")
    lines.append("  MQTT Latency — Event Window Analysis")
    lines.append(f"{'═' * 70}")
    if metadata:
        for k, v in metadata.items():
            lines.append(f"  {k}: {v}")
    lines.append(f"  Event: {datetime.fromtimestamp(report.event_time_ns / 1e9, tz=timezone.utc).isoformat()}")
    lines.append(f"{sep}")
    lines.append(f"  {'':>10}  {'Before':>10}  {'During':>10}  {'After':>10}  {'Δ(D-B)':>10}")
    lines.append(f"  {'──':>10}  {'────────':>10}  {'────────':>10}  {'────────':>10}  {'────────':>10}")
    lines.append(f"  {'Count':>10}  {report.before.count:>10}  {report.during.count:>10}  {report.after.count:>10}")
    lines.append(f"  {'P50':>10}  {report.before.p50_ms:>10.3f}  {report.during.p50_ms:>10.3f}  {report.after.p50_ms:>10.3f}  {report.delta_p50_ms:>+9.3f}")
    lines.append(f"  {'P95':>10}  {report.before.p95_ms:>10.3f}  {report.during.p95_ms:>10.3f}  {report.after.p95_ms:>10.3f}  {report.delta_p95_ms:>+9.3f}")
    lines.append(f"  {'P99':>10}  {report.before.p99_ms:>10.3f}  {report.during.p99_ms:>10.3f}  {report.after.p99_ms:>10.3f}  {report.delta_p99_ms:>+9.3f}")
    lines.append(f"  {'Avg':>10}  {report.before.avg_ms:>10.3f}  {report.during.avg_ms:>10.3f}  {report.after.avg_ms:>10.3f}  {report.delta_avg_ms:>+9.3f}")
    lines.append(f"  {'Stddev':>10}  {report.before.stddev_ms:>10.3f}  {report.during.stddev_ms:>10.3f}  {report.after.stddev_ms:>10.3f}  {report.delta_stddev_ms:>+9.3f}")
    lines.append(f"{'═' * 70}\n")
    return "\n".join(lines)


def comparison_terminal(comparison: dict, baseline: WindowLatencyStats,
                         experiment: WindowLatencyStats, metadata: dict | None = None) -> str:
    """Format baseline vs experiment comparison."""
    lines: list[str] = []
    lines.append(f"\n{'═' * 55}")
    lines.append("  MQTT Latency — Baseline vs Experiment")
    lines.append(f"{'═' * 55}")
    if metadata:
        for k, v in metadata.items():
            lines.append(f"  {k}: {v}")
    lines.append(f"{'─' * 55}")
    lines.append(f"  {'':>10}  {'Baseline':>10}  {'Exp':>10}  {'Δ':>10}")
    lines.append(f"  {'──':>10}  {'────────':>10}  {'───':>10}  {'──':>10}")
    lines.append(f"  {'Count':>10}  {baseline.count:>10}  {experiment.count:>10}")
    lines.append(f"  {'P50':>10}  {baseline.p50_ms:>10.3f}  {experiment.p50_ms:>10.3f}  {comparison['delta_p50_ms']:>+9.3f}")
    lines.append(f"  {'P95':>10}  {baseline.p95_ms:>10.3f}  {experiment.p95_ms:>10.3f}  {comparison['delta_p95_ms']:>+9.3f}")
    lines.append(f"  {'P99':>10}  {baseline.p99_ms:>10.3f}  {experiment.p99_ms:>10.3f}  {comparison['delta_p99_ms']:>+9.3f}")
    lines.append(f"  {'Avg':>10}  {baseline.avg_ms:>10.3f}  {experiment.avg_ms:>10.3f}  {comparison['delta_avg_ms']:>+9.3f}")
    lines.append(f"  {'Stddev':>10}  {baseline.stddev_ms:>10.3f}  {experiment.stddev_ms:>10.3f}  {comparison['delta_stddev_ms']:>+9.3f}")
    lines.append(f"{'─' * 55}")
    lines.append(f"  Noise Threshold: {comparison['noise_threshold_ms']:.3f} ms")
    lines.append(f"  ΔP95 within threshold: {'✓' if comparison['within_threshold'] else '✗'}")
    lines.append(f"  Conclusion: {comparison['conclusion']}")
    lines.append(f"{'═' * 55}\n")
    return "\n".join(lines)


# ── CSV ───────────────────────────────────────────────────────────────


def report_csv(stats: WindowLatencyStats, path: str,
               metadata: dict | None = None) -> str:
    """Write CSV report and return as string."""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", newline="") as f:
        if metadata:
            f.write(f"# broker={metadata.get('broker','')}\n")
            f.write(f"# topic={metadata.get('topic','')}\n")
            f.write(f"# qos={metadata.get('qos','')}\n")
            f.write(f"# sent={metadata.get('sent','')},received={stats.count}\n")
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


def report_json(stats: WindowLatencyStats, path: str,
                metadata: dict | None = None) -> str:
    """Write JSON report."""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    data: dict[str, Any] = {
        "metadata": metadata or {},
        "summary": _stats_json(stats),
    }
    with open(path, "w") as f:
        json.dump(data, f, indent=2)
    return f"JSON written to {path}"


# ── Markdown ──────────────────────────────────────────────────────────


def report_markdown(stats: WindowLatencyStats, path: str,
                    metadata: dict | None = None) -> str:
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
    lines.append(f"**丢包率**: {stats.loss_rate*100:.2f}%")
    lines.append(f"**乱序数**: {stats.out_of_order_count}")

    content = "\n".join(lines)
    with open(path, "w") as f:
        f.write(content)
    return f"Markdown written to {path}"


# ── Dispatcher ────────────────────────────────────────────────────────


def output(stats: WindowLatencyStats, mode: str = "term",
           path: str | None = None, metadata: dict | None = None) -> None:
    """Dispatch to the appropriate output format."""
    if mode == "term":
        print(report_terminal(stats, metadata))
    elif mode == "csv":
        p = path or "results/latencies.csv"
        print(report_csv(stats, p, metadata))
    elif mode == "json":
        p = path or "results/report.json"
        print(report_json(stats, p, metadata))
    elif mode == "md":
        p = path or "results/report.md"
        print(report_markdown(stats, p, metadata))
    else:
        print(report_terminal(stats, metadata))