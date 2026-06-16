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

import matplotlib

matplotlib.use("Agg")  # headless, no GUI needed

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import seaborn as sns

# ── Global style ──────────────────────────────────────────────────────

sns.set_theme(style="whitegrid", palette="muted", font_scale=1.1)
plt.rcParams.update(
    {
        "figure.dpi": 150,
        "figure.figsize": (10, 6),
        "font.family": "sans-serif",
        "axes.titlesize": 14,
        "axes.labelsize": 11,
    }
)

WINDOW_COLORS = {
    "before": "#4C72B0",  # blue
    "during": "#DD8452",  # orange-red
    "after": "#55A868",  # green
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


def plot_timeseries(
    df: pd.DataFrame, out_dir: str, fmt: str = "png", event_time_s: float | None = None
) -> str:
    """Latency time series with optional event window shading."""
    fig, ax = plt.subplots()
    ax.scatter(df["t_sec"], df["latency_ms"], s=8, alpha=0.6, c="#4C72B0")

    if event_time_s is not None and "window" in df.columns:
        for wname, color in WINDOW_COLORS.items():
            subset = df[df["window"] == wname]
            if not subset.empty:
                ax.axvspan(
                    subset["t_sec"].min(),
                    subset["t_sec"].max(),
                    alpha=0.08,
                    color=color,
                    label=wname,
                )
        ax.axvline(event_time_s, color="red", ls="--", lw=1, alpha=0.5)

    ax.set_xlabel("Time (s)")
    _label_ms(ax)
    ax.set_title("Latency Time Series")
    if ax.get_legend_handles_labels()[0]:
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
                sns.histplot(
                    subset["latency_ms"],
                    kde=True,
                    ax=ax,
                    color=WINDOW_COLORS[wname],
                    label=wname,
                    alpha=0.35,
                    bins=40,
                )
    else:
        sns.histplot(df["latency_ms"], kde=True, ax=ax, bins=40)
    _label_ms(ax)
    ax.set_title("Latency Distribution")
    if ax.get_legend_handles_labels()[0]:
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
    order = [w for w in ["before", "during", "after", "transition"] if w in df["window"].values]
    palette = {w: WINDOW_COLORS.get(w, "#999999") for w in order}
    sns.boxplot(
        data=df,
        x="window",
        y="latency_ms",
        order=order,
        palette=palette,
        hue="window",
        legend=False,
        ax=ax,
    )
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
                sns.ecdfplot(subset["latency_ms"], ax=ax, color=WINDOW_COLORS[wname], label=wname)
    else:
        sns.ecdfplot(df["latency_ms"], ax=ax)
    _label_ms(ax)
    ax.set_title("Cumulative Distribution")
    if ax.get_legend_handles_labels()[0]:
        ax.legend()
    fig.tight_layout()
    return _save(fig, f"{out_dir}/cdf.{fmt}", fmt)


# ── Comparison plots (baseline vs experiment) ─────────────────────────


def plot_ci_comparison(baseline: dict, experiment: dict, out_dir: str, fmt: str = "png") -> str:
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


def plot_qq_comparison(
    baseline_ms: list[float], experiment_ms: list[float], out_dir: str, fmt: str = "png"
) -> str:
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


def plot_delta_heatmap(df: pd.DataFrame, out_dir: str, fmt: str = "png") -> str:
    """Heatmap of Δ latency across percentiles and windows."""
    if "window" not in df.columns:
        return ""
    windows = [w for w in ["before", "during", "after"] if w in df["window"].values]
    if len(windows) < 2:
        return ""

    percentiles = [50, 90, 95, 99]
    data = []
    for p in percentiles:
        row = []
        for w in windows:
            s = df[df["window"] == w]["latency_ms"]
            row.append(s.quantile(p / 100) if not s.empty else 0)
        data.append(row)

    arr = np.array(data)
    # Compute Δ relative to first window
    delta = arr - arr[:, [0]]

    fig, ax = plt.subplots(figsize=(8, 4))
    im = ax.imshow(delta, cmap="RdBu_r", aspect="auto", vmin=None, vmax=None)

    ax.set_xticks(range(len(windows)))
    ax.set_xticklabels(windows)
    ax.set_yticks(range(len(percentiles)))
    ax.set_yticklabels([f"P{p}" for p in percentiles])

    for i in range(len(percentiles)):
        for j in range(len(windows)):
            val = delta[i, j]
            if j == 0:  # baseline column
                text = "—"
            else:
                text = f"{val:+.3f}"
            ax.text(
                j,
                i,
                text,
                ha="center",
                va="center",
                color="white" if abs(val) > delta.max() * 0.5 else "black",
                fontsize=9,
            )

    ax.set_title("Δ Latency Across Windows (ms)")
    fig.colorbar(im, ax=ax, label="Δ (ms)")
    fig.tight_layout()
    return _save(fig, f"{out_dir}/delta_heatmap.{fmt}", fmt)


def generate_markdown(
    out_dir: str,
    metadata: dict | None = None,
    event_window: dict | None = None,
    comparison: dict | None = None,
    stats: dict | None = None,
) -> str:
    """Generate a Markdown report file with embedded chart references and analysis."""
    lines = ["# MQTT Latency Test Report\n"]

    if metadata:
        lines.append("## Test Information\n")
        for k, v in metadata.items():
            lines.append(f"- **{k}**: {v}")
        lines.append("")

    if stats:
        lines.append("## Summary Statistics\n")
        lines.append("| Metric | Value |")
        lines.append("|--------|-------|")
        lines.append(f"| Count | {stats.get('count', '-')} |")
        lines.append(f"| Min | {stats.get('min_ms', 0):.3f} ms |")
        lines.append(f"| P50 | {stats.get('p50_ms', 0):.3f} ms |")
        lines.append(f"| P95 | {stats.get('p95_ms', 0):.3f} ms |")
        lines.append(f"| P99 | {stats.get('p99_ms', 0):.3f} ms |")
        lines.append(f"| Max | {stats.get('max_ms', 0):.3f} ms |")
        lines.append(f"| Avg | {stats.get('avg_ms', 0):.3f} ms |")
        lines.append(f"| Stddev | {stats.get('stddev_ms', 0):.3f} ms |")
        lines.append(f"| Throughput | {stats.get('throughput', 0):.1f} msg/s |")
        if stats.get("loss_rate", 0) > 0:
            lines.append(f"| Loss Rate | {stats.get('loss_rate', 0) * 100:.2f}% |")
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

    # Describe each chart with computed data
    chart_meta = {
        "timeseries": {
            "title": "Latency Time Series",
            "desc": (
                "Scatter plot of individual message latencies over time. "
                "Shows whether latency is stable, trending, or has sudden spikes."
            ),
        },
        "distribution": {
            "title": "Latency Distribution",
            "desc": (
                "Histogram with kernel density estimate (KDE). "
                "Reveals the shape of the latency distribution — "
                "whether it is unimodal, multimodal, skewed, or has multiple clusters."
            ),
        },
        "cdf": {
            "title": "Cumulative Distribution Function",
            "desc": (
                "CDF showing the proportion of messages below each latency value. "
                "Read percentiles directly from the curve."
            ),
        },
        "percentile_bar": {
            "title": "Percentile Comparison",
            "desc": (
                "Grouped bar chart comparing P50, P95, and P99 across event windows. "
                "Best for quick before/during/after comparison."
            ),
        },
        "boxplot": {
            "title": "Box Plot",
            "desc": (
                "Box-and-whisker plot showing median, quartiles, and outliers for each window."
            ),
        },
        "comparison_ci": {
            "title": "Baseline vs Experiment",
            "desc": (
                "Side-by-side percentile comparison between baseline and experiment runs. "
                "Overlapping bars indicate no significant change."
            ),
        },
        "comparison_qq": {
            "title": "Q-Q Plot",
            "desc": (
                "Quantile-quantile plot of experiment vs baseline latencies. "
                "Points on the diagonal line indicate identical distributions."
            ),
        },
        "delta_heatmap": {
            "title": "Delta Heatmap",
            "desc": (
                "Heatmap showing the change (Δ) in latency across percentiles "
                "and event windows. Red cells indicate increased latency; "
                "blue cells indicate improvement."
            ),
        },
    }

    chart_files = sorted(os.listdir(out_dir))
    for fname in chart_files:
        base = fname.rsplit(".", 1)[0]
        ext = fname.rsplit(".", 1)[-1]
        if ext not in ("png", "svg"):
            continue
        meta = chart_meta.get(base)
        if meta:
            lines.append(f"### {meta['title']}\n")
            lines.append(f"{meta['desc']}\n")
        lines.append(f"![{meta['title'] if meta else base}]({fname})\n")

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
    parser.add_argument(
        "--input", "-i", required=True, help="Input CSV file (latencies) or JSON report"
    )
    parser.add_argument("--output-dir", "-o", default="results", help="Output directory for charts")
    parser.add_argument("--event", type=float, help="Event time in seconds (for window shading)")
    parser.add_argument("--fmt", choices=["png", "svg"], default="png", help="Image format")
    parser.add_argument(
        "--compare", nargs=2, metavar=("BASELINE", "EXPERIMENT"), help="Compare two JSON reports"
    )
    args = parser.parse_args()

    os.makedirs(args.output_dir, exist_ok=True)

    if args.compare:
        # Comparison mode
        bl = load_json_summary(args.compare[0])
        ex = load_json_summary(args.compare[1])
        print(f"Loaded baseline ({len(bl)} metrics) and experiment ({len(ex)} metrics)")

        plot_ci_comparison(bl, ex, args.output_dir, args.fmt)
        print(f"  comparison_ci.{args.fmt}")

        generate_markdown(
            args.output_dir,
            comparison={
                "delta_p95_ms": abs(ex.get("p95_ms", 0) - bl.get("p95_ms", 0)),
                "conclusion": "Compared",
            },
        )
        print("  report.md")
        return

    # Single-run mode — load CSV (or JSON with auto-detected CSV)
    event_rel_s: float | None = None
    if args.input.endswith(".json"):
        # Load JSON report to extract metadata (event_rel_s)
        with open(args.input) as f:
            report = json.load(f)
        event_rel_s = report.get("metadata", {}).get("event_rel_s")
        # Derive CSV path: same directory as JSON, filename=latencies.csv
        json_dir = os.path.dirname(args.input) or "."
        csv_path = os.path.join(json_dir, "latencies.csv")
        if not os.path.exists(csv_path):
            print(f"Error: expected CSV at {csv_path} alongside JSON report", file=sys.stderr)
            sys.exit(1)
        df = load_csv(csv_path)
        print(f"Loaded {len(df)} records from {csv_path} (derived from JSON report)")
        if event_rel_s is not None:
            print(f"  event_rel_s={event_rel_s:.3f}s (from JSON metadata)")
    else:
        df = load_csv(args.input)
        print(f"Loaded {len(df)} records from {args.input}")

    # Use --event if provided, otherwise fall back to auto-detected from JSON
    event_time_s = args.event if args.event is not None else event_rel_s

    plots = []

    p = plot_timeseries(df, args.output_dir, args.fmt, event_time_s)
    if p:
        plots.append(p)

    p = plot_distribution(df, args.output_dir, args.fmt)
    if p:
        plots.append(p)

    # Window-dependent plots (only if window data exists)
    if "window" in df.columns and df["window"].nunique() > 1:
        p = plot_percentile_bar(df, args.output_dir, args.fmt)
        if p:
            plots.append(p)

        p = plot_boxplot(df, args.output_dir, args.fmt)
        if p:
            plots.append(p)

        p = plot_delta_heatmap(df, args.output_dir, args.fmt)
        if p:
            plots.append(p)

    p = plot_cdf(df, args.output_dir, args.fmt)
    if p:
        plots.append(p)

    for p in plots:
        print(f"  {os.path.basename(p)}")

    # Compute stats for report
    stats = {
        "count": len(df),
        "min_ms": float(df["latency_ms"].min()),
        "max_ms": float(df["latency_ms"].max()),
        "avg_ms": float(df["latency_ms"].mean()),
        "stddev_ms": float(df["latency_ms"].std()),
        "p50_ms": float(df["latency_ms"].quantile(0.50)),
        "p95_ms": float(df["latency_ms"].quantile(0.95)),
        "p99_ms": float(df["latency_ms"].quantile(0.99)),
        "throughput": len(df) / (df["t_sec"].max() - df["t_sec"].min()) if len(df) > 1 else 0,
    }

    md = generate_markdown(args.output_dir, stats=stats)
    print(f"  {os.path.basename(md)}")
    print(f"\nAll outputs saved to {args.output_dir}/")


if __name__ == "__main__":
    main()
