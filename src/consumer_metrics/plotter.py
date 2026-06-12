"""
Visualization module for MQTT latency reports.

Generates PNG/SVG plots and Markdown reports from CSV/JSON data.
Usage: uv run mqtt-plot --input results/latencies.csv --event TIME
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

import matplotlib
matplotlib.use("Agg")  # headless, no GUI needed

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import seaborn as sns

# ── Global style ──────────────────────────────────────────────────────

sns.set_theme(style="whitegrid", palette="muted", font_scale=1.1)
plt.rcParams.update({
    "figure.dpi": 150,
    "figure.figsize": (10, 6),
    "font.family": "sans-serif",
    "axes.titlesize": 14,
    "axes.labelsize": 11,
})

WINDOW_COLORS = {
    "before": "#4C72B0",   # blue
    "during": "#DD8452",   # orange-red
    "after":  "#55A868",   # green
    "transition": "#CCCCCC",
}

# ── Data loading ──────────────────────────────────────────────────────


def load_csv(path: str) -> pd.DataFrame:
    """Load latency CSV. Skip comment rows."""
    df = pd.read_csv(path, comment="#")
    df["latency_ms"] = df["latency_ns"] / 1_000_000
    if "receive_monotonic_ns" in df.columns:
        df["t_sec"] = (df["receive_monotonic_ns"] - df["receive_monotonic_ns"].min()) / 1e9
    return df


def load_json_summary(path: str) -> dict:
    """Load JSON report and return summary dict."""
    with open(path) as f:
        data = json.load(f)
    return data["summary"] if "summary" in data else data


# ── Plotting helpers ──────────────────────────────────────────────────


def _save(fig: plt.Figure, path: str, fmt: str = "png") -> str:
    """Save figure, return path."""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    fig.savefig(path, dpi=150, bbox_inches="tight", format=fmt)
    plt.close(fig)
    return path


def _label_ms(ax, data_col="latency_ms"):
    """Add ms unit label."""
    ax.set_ylabel("Latency (ms)")


# ── Single-run plots (event window) ───────────────────────────────────


def plot_timeseries(df: pd.DataFrame, out_dir: str, fmt: str = "png",
                    event_time_s: float | None = None) -> str:
    """Latency time series with optional event window shading."""
    fig, ax = plt.subplots()
    ax.scatter(df["t_sec"], df["latency_ms"], s=8, alpha=0.6, c="#4C72B0")

    if event_time_s is not None and "window" in df.columns:
        for wname, color in WINDOW_COLORS.items():
            subset = df[df["window"] == wname]
            if not subset.empty:
                ax.axvspan(subset["t_sec"].min(), subset["t_sec"].max(),
                           alpha=0.08, color=color, label=wname)
        ax.axvline(event_time_s, color="red", ls="--", lw=1, alpha=0.5)

    ax.set_xlabel("Time (s)")
    _label_ms(ax)
    ax.set_title("Latency Time Series")
    ax.legend()
    fig.tight_layout()
    return _save(fig, f"{out_dir}/timeseries.{fmt}", fmt)


def plot_distribution(df: pd.DataFrame, out_dir: str, fmt: str = "png") -> str:
    """Histogram + KDE per window."""
    fig, ax = plt.subplots()
    if "window" in df.columns:
        for wname in ["before", "during", "after"]:
            subset = df[df["window"] == wname]
            if not subset.empty:
                sns.histplot(subset["latency_ms"], kde=True, ax=ax,
                             color=WINDOW_COLORS[wname], label=wname,
                             alpha=0.35, bins=40)
    else:
        sns.histplot(df["latency_ms"], kde=True, ax=ax, bins=40)
    _label_ms(ax)
    ax.set_title("Latency Distribution")
    ax.legend()
    fig.tight_layout()
    return _save(fig, f"{out_dir}/distribution.{fmt}", fmt)


def plot_percentile_bar(df: pd.DataFrame, out_dir: str, fmt: str = "png") -> str:
    """Grouped bar chart of P50/P95/P99 per window."""
    if "window" not in df.columns:
        return ""

    def percentile_bar(name: str) -> list[float]:
        s = df[df["window"] == name]["latency_ms"]
        if s.empty:
            return [0, 0, 0]
        return [s.quantile(0.5), s.quantile(0.95), s.quantile(0.99)]

    cats = ["before", "during", "after"]
    data = {c: percentile_bar(c) for c in cats if not df[df["window"] == c].empty}
    if not data:
        return ""

    x = np.arange(3)
    width = 0.25
    fig, ax = plt.subplots()
    for i, (wname, vals) in enumerate(data.items()):
        ax.bar(x + i * width, vals, width, label=wname, color=WINDOW_COLORS[wname])

    ax.set_xticks(x + width)
    ax.set_xticklabels(["P50", "P95", "P99"])
    _label_ms(ax)
    ax.set_title("Percentile Comparison")
    ax.legend()
    fig.tight_layout()
    return _save(fig, f"{out_dir}/percentile_bar.{fmt}", fmt)


def plot_boxplot(df: pd.DataFrame, out_dir: str, fmt: str = "png") -> str:
    """Box plot per window."""
    if "window" not in df.columns:
        return ""
    fig, ax = plt.subplots()
    order = [w for w in ["before", "during", "after"] if w in df["window"].values]
    palette = {w: WINDOW_COLORS[w] for w in order}
    sns.boxplot(data=df, x="window", y="latency_ms", order=order,
                palette=palette, ax=ax)
    _label_ms(ax)
    ax.set_title("Latency Box Plot")
    fig.tight_layout()
    return _save(fig, f"{out_dir}/boxplot.{fmt}", fmt)


def plot_cdf(df: pd.DataFrame, out_dir: str, fmt: str = "png") -> str:
    """Cumulative distribution function per window."""
    fig, ax = plt.subplots()
    if "window" in df.columns:
        for wname in ["before", "during", "after"]:
            subset = df[df["window"] == wname]
            if not subset.empty:
                sns.ecdfplot(subset["latency_ms"], ax=ax,
                             color=WINDOW_COLORS[wname], label=wname)
    else:
        sns.ecdfplot(df["latency_ms"], ax=ax)
    _label_ms(ax)
    ax.set_title("Cumulative Distribution")
    ax.legend()
    fig.tight_layout()
    return _save(fig, f"{out_dir}/cdf.{fmt}", fmt)


# ── Comparison plots (baseline vs experiment) ─────────────────────────


def plot_ci_comparison(baseline: dict, experiment: dict,
                        out_dir: str, fmt: str = "png") -> str:
    """P95 confidence interval comparison."""
    fig, ax = plt.subplots()
    metrics_display = ["p50_ms", "p95_ms", "p99_ms"]
    x = np.arange(len(metrics_display))
    width = 0.35

    b_vals = [baseline[m] for m in metrics_display]
    e_vals = [experiment[m] for m in metrics_display]

    ax.bar(x - width / 2, b_vals, width, label="Baseline", color=WINDOW_COLORS["before"])
    ax.bar(x + width / 2, e_vals, width, label="Experiment", color=WINDOW_COLORS["during"])

    ax.set_xticks(x)
    ax.set_xticklabels(["P50", "P95", "P99"])
    _label_ms(ax)
    ax.set_title("Baseline vs Experiment - Percentile Comparison")
    ax.legend()
    fig.tight_layout()
    return _save(fig, f"{out_dir}/comparison_ci.{fmt}", fmt)


def plot_qq_comparison(baseline_ms: list[float], experiment_ms: list[float],
                        out_dir: str, fmt: str = "png") -> str:
    """Q-Q plot: quantiles of experiment vs baseline."""
    min_len = min(len(baseline_ms), len(experiment_ms))
    b_sorted = np.sort(baseline_ms)[:min_len]
    e_sorted = np.sort(experiment_ms)[:min_len]

    fig, ax = plt.subplots()
    ax.scatter(b_sorted, e_sorted, s=4, alpha=0.4, color="#4C72B0")

    lims = [min(b_sorted[0], e_sorted[0]), max(b_sorted[-1], e_sorted[-1])]
    ax.plot(lims, lims, "k--", lw=1, alpha=0.5)
    ax.set_xlim(lims)
    ax.set_ylim(lims)

    ax.set_xlabel("Baseline Latency (ms)")
    ax.set_ylabel("Experiment Latency (ms)")
    ax.set_title("Q-Q Plot: Baseline vs Experiment")
    ax.set_aspect("equal")
    fig.tight_layout()
    return _save(fig, f"{out_dir}/comparison_qq.{fmt}", fmt)


# ── Markdown report ───────────────────────────────────────────────────


def generate_markdown(out_dir: str, metadata: dict | None = None,
                      event_window: dict | None = None,
                      comparison: dict | None = None) -> str:
    """Generate a Markdown report file with embedded chart references."""
    lines = ["# MQTT Latency Test Report\n"]

    if metadata:
        lines.append("## Test Information\n")
        for k, v in metadata.items():
            lines.append(f"- **{k}**: {v}")
        lines.append("")

    if event_window:
        lines.append("## Event Window Analysis\n")
        lines.append("| Metric | Before | During | After | Δ(D-B) |")
        lines.append("|--------|--------|--------|-------|--------|")
        for m in ["p50_ms", "p95_ms", "p99_ms", "avg_ms", "stddev_ms"]:
            b = event_window["before"].get(m, 0)
            d = event_window["during"].get(m, 0)
            a = event_window["after"].get(m, 0)
            delta = d - b
            arrow = " ↑" if delta > abs(b) * 0.05 else ""
            lines.append(f"| {m} | {b:.3f} | {d:.3f} | {a:.3f} | {delta:+.3f}{arrow} |")
        lines.append("")

    if comparison:
        lines.append("## Baseline vs Experiment\n")
        lines.append(f"- **Conclusion**: {comparison.get('conclusion', 'N/A')}")
        lines.append(f"- **ΔP95**: {comparison.get('delta_p95_ms', 0):.3f} ms")
        lines.append(f"- **Threshold**: {comparison.get('noise_threshold_ms', 0):.3f} ms")
        lines.append("")

    lines.append("## Charts\n")
    chart_files = sorted(os.listdir(out_dir))
    for fname in chart_files:
        if fname.endswith((".png", ".svg")) and os.path.isfile(os.path.join(out_dir, fname)):
            label = fname.replace(f".{fname.split('.')[-1]}", "").replace("_", " ").title()
            lines.append(f"![{label}]({fname})")
            lines.append("")

    content = "\n".join(lines)
    report_path = os.path.join(out_dir, "report.md")
    with open(report_path, "w") as f:
        f.write(content)
    return report_path


# ── CLI ───────────────────────────────────────────────────────────────


def main():
    parser = argparse.ArgumentParser(
        description="MQTT Latency Plotter - generate charts and reports",
    )
    parser.add_argument("--input", "-i", required=True,
                        help="Input CSV file (latencies) or JSON report")
    parser.add_argument("--output-dir", "-o", default="results",
                        help="Output directory for charts")
    parser.add_argument("--event", type=float,
                        help="Event time in seconds (for window shading)")
    parser.add_argument("--fmt", choices=["png", "svg"], default="png",
                        help="Image format")
    parser.add_argument("--compare", nargs=2, metavar=("BASELINE", "EXPERIMENT"),
                        help="Compare two JSON reports")
    args = parser.parse_args()

    os.makedirs(args.output_dir, exist_ok=True)

    if args.compare:
        # Comparison mode
        bl = load_json_summary(args.compare[0])
        ex = load_json_summary(args.compare[1])
        print(f"Loaded baseline ({len(bl)} metrics) and experiment ({len(ex)} metrics)")

        plot_ci_comparison(bl, ex, args.output_dir, args.fmt)
        print(f"  comparison_ci.{args.fmt}")

        generate_markdown(args.output_dir, comparison={
            "delta_p95_ms": abs(ex.get("p95_ms", 0) - bl.get("p95_ms", 0)),
            "conclusion": "Compared",
        })
        print(f"  report.md")
        return

    # Single-run mode — load CSV
    df = load_csv(args.input)
    print(f"Loaded {len(df)} records from {args.input}")

    plots = []

    p = plot_timeseries(df, args.output_dir, args.fmt, args.event)
    if p:
        plots.append(p)

    p = plot_distribution(df, args.output_dir, args.fmt)
    if p:
        plots.append(p)

    p = plot_percentile_bar(df, args.output_dir, args.fmt)
    if p:
        plots.append(p)

    p = plot_boxplot(df, args.output_dir, args.fmt)
    if p:
        plots.append(p)

    p = plot_cdf(df, args.output_dir, args.fmt)
    if p:
        plots.append(p)

    for p in plots:
        print(f"  {os.path.basename(p)}")

    md = generate_markdown(args.output_dir)
    print(f"  {os.path.basename(md)}")
    print(f"\nAll outputs saved to {args.output_dir}/")


if __name__ == "__main__":
    main()