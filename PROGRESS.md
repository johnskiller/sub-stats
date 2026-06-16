# Project Progress

Last session: 2026-06-16
Branch: `feature/event_time` (a50fbd0 + uncommitted signal-event changes)

---

## What Exists

### Source Code (src/consumer_metrics/)

| Module | Lines | Status | Description |
|---|---|---|---|
| `subscriber.py` | 289 | ✅ | MQTT subscriber: **Auto-Rebase** (k6 wall clock + pub.go), **SIGUSR1 dynamic event trigger**, `--event-delay` timer, connection error handling, negative latency clamping. |
| `mqtt_tester.py` | 176 | ✅ | Unified CLI: subscriber + compare + `--event-delay`. Multi-run aggregation support for directories/globs. |
| `aggregator.py` | 237 | ✅ | Aggregate multiple JSON reports: merge raw `latencies_ns` via NumPy, compute dynamic noise threshold (`3 × σ`). |
| `metrics.py` | 420 | ✅ | Full statistical battery: KS/Mann-Whitney/Levene + Cohen's d + bootstrap P95 CI + 4-evidence verdict. |
| `reporter.py` | 438 | ✅ | Output: terminal, CSV, JSON (embedded samples), Markdown, Aggregation breakdown. |
| `plotter.py` | 510 | ✅ | Visualizations: Timeseries (with window shading), CDF, Boxplot, Heatmap, Q-Q Plot. |

### Tests

| File | Tests | Status |
|---|---|---|
| `tests/test_metrics.py` | 20 | ✅ |
| `tests/test_subscriber.py` | 31 | ✅ Covers Auto-Rebase, SIGUSR1 trigger, event-delay timer, window assignment, clamping, connection errors. |
| `tests/test_aggregator.py` | 28 | ✅ Covers report merging and dynamic thresholds. |

### Scripts & Tools

| File | Description |
|---|---|
| `k6/test.js` | k6 MQTT latency test (requires `/tmp/k6-v1-test` binary: k6 v1.8.0 + xk6-mqtt v0.2.0). Uses `publishAsync` + `Uint8Array` workaround for nil pointer. |

---

## Architecture

```
k6 / pub.go / mvp_pub.py ──▶ [Mosquitto] ──▶ subscriber.py (Auto-Rebase + SIGUSR1 Event)
                                                   │
                                            metrics.py (stats)
                                                   │
                                            reporter.py (term/csv/json/md)
                                                   │
                                            plotter.py (charts + report.md)

Event trigger:  SIGUSR1 signal  ──┐
               --event-delay N ───┤──▶ subscriber._set_event() → _event_time_ns
               --event-time T  ───┘     → window labels (before/during/after)
```

---

## DONE (Key Milestones)

- [x] **Subscriber Robustness (P1)**: Connection exception handling + negative latency protection.
- [x] **Multi-run Aggregation (P2)**: Directory/Glob support + Raw sample merging + Dynamic noise threshold.
- [x] **Auto-Rebase**: Unified clock alignment for k6 wall clock and pub.go monotonic timestamps.
- [x] **k6 v1.8.0 + xk6-mqtt v0.2.0**: Working binary with `publishAsync`/`Uint8Array` workaround (nil pointer fix).
- [x] **Visualization**: Complete charting tool with window shading and report generation (P3).
- [x] **Dynamic Event Trigger**: SIGUSR1 handler + `--event-delay` timer for live event-time capture.
- [x] **Documentation**: Comprehensive README and AGENT guides.

---

## What's Next (Suggested for Team)

| Priority | Task | Description |
|---|---|---|
| **P3** | Docker Compose | Add mosquitto container for standardized local testing. |
| **P4** | CI setup | GitHub Actions: automate the 3+3 verification process. |
| **P5** | Auto-reconnect | Add graceful retry logic to Subscriber for long-running tests. |

---

## How to Continue

1. Source venv: `export PYTHONPATH=src`
2. Run tests: `uv run pytest tests/ -v`
3. Measure: `uv run mqtt-tester --count 5000 --output json -o results/report.json`
4. With event trigger: `uv run mqtt-tester --count 5000 --event-delay 30 --output json -o results/experiment.json`
5. Signal-based trigger: `pkill -USR1 -f mqtt-tester` (in another terminal)
6. Compare: `uv run mqtt-tester --compare results/baselines/ results/experiments/`
7. Plot: `uv run mqtt-plot --input results/latencies.csv --event <t_sec>`
