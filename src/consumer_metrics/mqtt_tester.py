"""
MQTT End-to-End Latency Tester — CLI entry point.

Modes:
  subscriber (default)  — receive messages and measure latency
  compare              — compare two JSON reports (baseline vs experiment)
"""

from __future__ import annotations

import argparse
import json
import sys


def main():
    parser = argparse.ArgumentParser(
        description="MQTT End-to-End Latency Tester",
    )
    # Subscriber args
    parser.add_argument("--broker", help="MQTT broker host")
    parser.add_argument("--port", type=int, help="MQTT broker port")
    parser.add_argument("--topic", help="Test topic")
    parser.add_argument("--qos", type=int, choices=[0, 1, 2], help="QoS")
    parser.add_argument("--count", type=int, help="Number of messages")
    parser.add_argument("--size", type=int, help="Payload size (bytes)")
    parser.add_argument("--warmup", type=int, help="Warmup messages")
    parser.add_argument("--timeout", type=float, help="Test timeout")
    parser.add_argument("--output", "-o", choices=["term", "csv", "json", "md"], help="Output mode")
    parser.add_argument(
        "--output-path",
        help="Output file path (csv/json/md modes). Overrides the default in config.",
    )
    parser.add_argument(
        "--event-time",
        type=float,
        help="Event trigger time (Unix realtime seconds). Enables event-window "
        "analysis (before/during/after).",
    )
    # Config
    parser.add_argument("--config", help="YAML config file path")
    # Compare mode
    parser.add_argument(
        "--compare", nargs=2, metavar=("BASELINE", "EXPERIMENT"), help="Compare two JSON reports"
    )
    parser.add_argument(
        "--noise-threshold", type=float, default=0, help="Noise threshold in ms (0=auto)"
    )

    args = parser.parse_args()
    cli = {k: v for k, v in vars(args).items() if v is not None}

    if args.compare:
        _run_comparison(
            args.compare[0],
            args.compare[1],
            args.noise_threshold,
            output_mode=args.output,
            output_path=args.output_path,
        )
    else:
        _run_subscriber(args, cli)


def _run_subscriber(args: argparse.Namespace, cli: dict) -> None:
    from consumer_metrics.config import load as load_config

    cfg = load_config(cli.get("config"), cli)

    from consumer_metrics.subscriber import run_subscriber

    run_subscriber(cfg, output_path=args.output_path)


def _run_comparison(
    baseline_path: str,
    experiment_path: str,
    noise_threshold: float,
    output_mode: str | None = None,
    output_path: str | None = None,
) -> None:
    from consumer_metrics.metrics import WindowLatencyStats, compare_runs
    from consumer_metrics.reporter import comparison_json, comparison_terminal

    def load_report(path: str) -> tuple[WindowLatencyStats, list[int] | None]:
        """Load summary + optional raw latencies_ns from a JSON report."""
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

    baseline, baseline_raw = load_report(baseline_path)
    experiment, experiment_raw = load_report(experiment_path)

    if baseline_raw is None or experiment_raw is None:
        print(
            "[compare] Warning: one or both reports lack raw latencies_ns; "
            "scipy tests (KS/Mann-Whitney/Levene/bootstrap CI) will be "
            "skipped. Re-run the subscriber with --output json to embed "
            "samples.",
            file=sys.stderr,
        )

    comparison = compare_runs(
        baseline,
        experiment,
        noise_threshold,
        baseline_latencies_ns=baseline_raw,
        experiment_latencies_ns=experiment_raw,
    )

    metadata = {"baseline": baseline_path, "experiment": experiment_path}

    if output_mode == "json":
        path = output_path or "results/comparison.json"
        print(comparison_json(comparison, path, metadata=metadata))
    else:
        # term (default)
        print(comparison_terminal(comparison, metadata=metadata))


if __name__ == "__main__":
    main()
