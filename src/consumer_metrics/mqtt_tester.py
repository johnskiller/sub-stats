"""
MQTT End-to-End Latency Tester — CLI entry point.

Modes:
  subscriber (default)  — receive messages and measure latency
  compare              — compare two JSON reports (or directories/globs)
"""

from __future__ import annotations

import argparse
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
    parser.add_argument(
        "--event-delay",
        type=float,
        default=0,
        help="Auto-trigger event marker N seconds after start. "
        "Alternative to SIGUSR1 for dynamic event time.",
    )
    # Config
    parser.add_argument("--config", help="YAML config file path")
    # Compare mode
    parser.add_argument(
        "--compare", nargs=2, metavar=("BASELINE", "EXPERIMENT"),
        help="Compare two JSON reports, directories of reports, or glob "
        "patterns. Directories are scanned for *.json files. "
        "Multiple files in each group are merged (latencies concatenated) "
        "for aggregate statistics. With ≥2 baseline files, a dynamic "
        "noise threshold is computed automatically.",
    )
    parser.add_argument(
        "--noise-threshold", type=float, default=0,
        help="Noise threshold in ms (0=auto/dynamic). When multiple "
        "baselines are available and --noise-threshold is not set, "
        "the threshold is computed dynamically as "
        "max(3 × stddev(baseline_P95s), 1.0 ms).",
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

    run_subscriber(cfg, output_path=args.output_path, event_delay=args.event_delay)


def _run_comparison(
    baseline_source: str,
    experiment_source: str,
    noise_threshold: float,
    output_mode: str | None = None,
    output_path: str | None = None,
) -> None:
    from consumer_metrics.aggregator import (
        compute_dynamic_threshold,
        load_reports,
    )
    from consumer_metrics.metrics import compare_runs
    from consumer_metrics.reporter import (
        aggregation_terminal,
        comparison_json,
    )

    # 1. Load both report groups (supports files, directories, globs)
    baseline_group = load_reports("baseline", baseline_source)
    experiment_group = load_reports("experiment", experiment_source)

    # 2. Merge latencies and compute aggregate stats
    baseline_stats = baseline_group.merged_stats
    experiment_stats = experiment_group.merged_stats
    baseline_latencies = baseline_group.merged_latencies
    experiment_latencies = experiment_group.merged_latencies

    # 3. Warn if any group lacks raw samples
    if baseline_latencies is None or experiment_latencies is None:
        print(
            "[compare] Warning: one or both groups lack raw latencies_ns; "
            "scipy tests (KS/Mann-Whitney/Levene/bootstrap CI) will be "
            "skipped. Re-run the subscriber with --output json to embed "
            "samples.",
            file=sys.stderr,
        )

    # 4. Determine noise threshold
    #    Precedence: explicit > dynamic > auto (inside compare_runs)
    if noise_threshold <= 0 and baseline_group.count >= 2 and baseline_latencies is not None:
        noise_threshold = compute_dynamic_threshold(baseline_group)
        using_dynamic = True
    else:
        using_dynamic = False

    # 5. Run comparison
    comparison = compare_runs(
        baseline_stats,
        experiment_stats,
        noise_threshold,
        baseline_latencies_ns=baseline_latencies,
        experiment_latencies_ns=experiment_latencies,
    )

    # 6. Build metadata
    baseline_desc = (
        f"{baseline_source} ({baseline_group.count} file{'s' if baseline_group.count > 1 else ''})"
    )
    experiment_desc = (
        f"{experiment_source} ({experiment_group.count} file"
        f"{'s' if experiment_group.count > 1 else ''})"
    )
    metadata = {
        "baseline": baseline_desc,
        "experiment": experiment_desc,
        "baseline_runs": baseline_group.count,
        "experiment_runs": experiment_group.count,
    }

    # 7. Output
    if output_mode == "json":
        path = output_path or "results/comparison.json"
        print(comparison_json(comparison, path, metadata=metadata))
    else:
        print(
            aggregation_terminal(
                baseline_group,
                experiment_group,
                comparison=comparison,
                dynamic_threshold_ms=noise_threshold if using_dynamic else None,
                metadata=metadata,
            )
        )


if __name__ == "__main__":
    main()
