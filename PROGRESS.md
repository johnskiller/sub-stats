# Project Progress

Last session: 2026-06-15
Commits: 11 (9885590 → b79631d)

---

## What Exists

### Source Code (src/consumer_metrics/)

| Module | Lines | Status | Description |
|---|---|---|---|
| `subscriber.py` | 229 | ✅ | MQTT subscriber: connect, receive, parse 28B header, compute latency (+ connect error handling, negative clamp), save raw CSV with window labels |
| `mqtt_tester.py` | 171 | ✅ | Unified CLI: subscriber mode (default) + compare mode; `-o`/`--output-path`; reads raw samples from JSON for compare; supports directory/glob input for aggregation |
| `aggregator.py` | 237 | ✅ **New** | Multi-run report aggregation: load JSON reports from files/dirs/globs, merge latencies_ns arrays (NumPy concat), dynamic noise threshold `max(3×σ, 1.0ms)`, fallback summary averaging |
| `config.py` | 225 | ✅ | YAML + CLI + defaults config with validation, auto-enable event window |
| `metrics.py` | 567 | ✅ | `compute()`, `compute_windows()`, `compare_runs()` (full scipy battery: KS/Mann-Whitney/Levene + Cohen's d + bootstrap P95 CI + 4-evidence verdict); `RunComparison`/`StatTest` dataclasses |
| `reporter.py` | 438 | ✅ | Output: terminal table, CSV summary, JSON (embeds raw latencies_ns), Markdown; `comparison_terminal` + `comparison_json`; `aggregation_terminal` (per-run P95 breakdown + dynamic threshold) |
| `plotter.py` | 510 | ✅ | Charts: timeseries, distribution, CDF, percentile bar, boxplot, delta heatmap, CI comparison, Q-Q; auto-generates report.md with stats + chart descriptions |

### Tests

| File | Tests | Status |
|---|---|---|
| `tests/test_metrics.py` | 20 | ✅ |
| `tests/test_subscriber.py` | 17 | ✅ — negative clamp, connection errors, short payload, counting |
| `tests/test_aggregator.py` | 28 | ✅ **New** — path resolution, load_report, ReportGroup merge, dynamic threshold, integration |

### Scripts & Tools

| File | Description |
|---|---|
| `scripts/pub.go` | Go MQTT publisher (PAYLOAD_SPEC format, CLOCK_UPTIME_RAW, ~0.3ms overhead) |
| `scripts/mvp_pub.py` | Python MQTT publisher via mosquitto_pub (fallback, ~6ms overhead) |
| `k6/test.js` | k6 MQTT test script (requires xk6-mqtt, currently broken) |

### Documents

| File | Content |
|---|---|
| `PLAN.md` | Full design doc: architecture, module specs, methodology, 3 operation modes |
| `PAYLOAD_SPEC.md` | Wire format: 28-byte header (timestamp_ns, seq, realtime_ns, payload_id) + padding |
| `AGENT.md` | Agent working guide: commands, architecture rules, paho-mqtt tips |
| `README.md` | Quickstart + full CLI reference for all 3 tools (mqtt-tester, pub.go, mqtt-plot) + YAML config |
| `REVIEW.md` | External design review with 4 accepted recommendations |
| `REVIEW_IMPLEMENTATION.md` | In-depth implementation review and statistical methodology audit |
| `PROGRESS.md` | This file — project state summary for session handoff |

---

## Architecture

```
pub.go / mvp_pub.py ──▶ [Mosquitto] ──▶ subscriber.py
                                                │
                                         metrics.py (stats)
                                                │
                                         reporter.py (term/csv/json/md)
                                                │
                                         plotter.py (charts + report.md)

Compare / Aggregate flow:
  mqtt-tester --compare <dir|glob|file> <dir|glob|file>
         │
   aggregator.py (load, merge latencies, dynamic threshold)
         │
   metrics.compare_runs() (KS/MW/Levene/Cohen's d/bootstrap CI)
         │
   reporter.aggregation_terminal() (per-run P95 + stats table)
```

### Three Operation Modes

| Mode | CLI | Use Case |
|---|---|---|
| **subscriber** (default) | `uv run mqtt-tester --count 1000` | Single-run measurement |
| **subscriber + event** | `uv run mqtt-tester --count 5000 --event-time 1718000000` | With window labels in CSV |
| **compare** | `uv run mqtt-tester --compare results/baselines/ results/experiments/` | Multi-run aggregation: directory/glob, merged latencies, dynamic noise threshold |
| **plot** (separate tool) | `uv run mqtt-plot --input latencies.csv -o results/` | Visualization from CSV data |

---

## State to Resume

### Current Environment

```
OS:         macOS (darwin/arm64)
Python:     3.14.5 (venv at .venv/)
Go:         1.26.4 (at /opt/homebrew/bin/go)
uv:         0.9.13
Mosquitto:  running via brew services
k6:         v2.0.0 installed (MQTT extension crashes)
xk6:        v1.4.6 installed at ~/go/bin/xk6
k6-mqtt:    ~/go/bin/k6-mqtt-v2 built but crashes (xk6-mqtt bug)
```

### What's Next (Suggested Priority)

| Priority | Task | Description |
|---|---|---|
| **P1** | Connection robustness | ✅ `Subscriber.run()` catches `ConnectionRefusedError`/`OSError` with friendly message; `latency_ns = max(0, ...)` clamps negative from clock skew; `_on_connect` rc!=0 sets `_done` instead of `sys.exit(1)` |
| **P2** | Multi-run Aggregation | ✅ New `aggregator.py`: load reports from files/dirs/globs, merge `latencies_ns` arrays via NumPy concat, compute aggregate stats, dynamic noise threshold `max(3×σ(baseline_P95s), 1.0ms)`. `mqtt_tester.py --compare` supports directories + glob patterns. `reporter.py` shows per-run P95 breakdown + dynamic threshold in terminal. |
| **P3** | Docker Compose | Add mosquitto container for CI/testing |
| **P4** | Fix xk6-mqtt or replace | nil pointer crash in `client_publish.go:25` with k6 v2.0.0-rc1 + xk6-mqtt v0.3.0 |
| **P5** | CI setup | GitHub Actions: install deps, start mosquitto, run tests |
| **P6** | Real key-update experiment | Use the tool for its intended purpose |
| **P7** | Auto-reconnect | Subscriber should handle broker disconnects gracefully |

> **✅ Done in this session:** P2 Multi-run Aggregation — `aggregator.py` merges `latencies_ns` arrays across multiple JSON reports (NumPy concat), computes aggregate stats, dynamic noise threshold `max(3×σ(baseline_P95s), 1.0ms)`. CLI supports directories/globs. Terminal shows per-run P95 breakdown. 28 new tests.
>
> **✅ Done previously:** P1 Subscriber robustness — ConnectionRefusedError/OSError handling + negative latency clamping (`max(0, ...)`) + graceful `_on_connect` failure + 17 new tests.
>
> **✅ Done previously:** `compare_runs` now implements the full PLAN.md
> statistical methodology — KS / Mann-Whitney / Levene (scipy) + Cohen's d +
> bootstrap P95 CI + 4-evidence verdict. Raw latencies embed into JSON reports
> (`--output json`). Closes the REVIEW_IMPLEMENTATION.md P2 recommendation.

---

## Known Issues

1. **xk6-mqtt v0.3.0 nil pointer**: Crashes in `client_publish.go:25`. `pub.go` works as replacement.
2. **LSP warnings**: Pyright/pylance shows import errors for packages installed in venv (safe to ignore).
3. **go.mod in project root**: Created for pub.go; module name is `consumer-metrics-pub`.

---

## How to Continue in a Fresh Session

1. Read this file first
2. Source venv: `cd /Users/john/Projects/consumer-metrics && export PYTHONPATH=src`
3. Check Mosquitto: `brew services list | grep mosquitto`
4. Run tests: `PYTHONPATH=src .venv/bin/python -m pytest tests/ -v`
5. Pick up from "What's Next" above
