# Project Progress

Last session: 2026-06-15
Commits: 13 (9885590 → fe50416)

---

## What Exists

### Source Code (src/consumer_metrics/)

| Module | Lines | Status | Description |
|---|---|---|---|
| `subscriber.py` | 215 | ✅ | MQTT subscriber: **Auto-Rebase clock alignment** (supports k6 Wall Clock + pub.go), Connection error handling, Negative latency clamping. |
| `mqtt_tester.py` | 171 | ✅ | Unified CLI: subscriber + compare. **Multi-run aggregation** support for directories/globs. |
| `aggregator.py` | 237 | ✅ | Aggregate multiple JSON reports: merge raw `latencies_ns` via NumPy, compute dynamic noise threshold (`3 * stddev`). |
| `metrics.py` | 420 | ✅ | Full statistical battery: KS/Mann-Whitney/Levene + Cohen's d + bootstrap P95 CI + 4-evidence verdict. |
| `reporter.py` | 438 | ✅ | Output: terminal, CSV, JSON (embedded samples), Markdown, Aggregation breakdown. |
| `plotter.py` | 510 | ✅ | Visualizations: Timeseries (with window shading), CDF, Boxplot, Heatmap, Q-Q Plot. |

### Tests

| File | Tests | Status |
|---|---|---|
| `tests/test_metrics.py` | 20 | ✅ |
| `tests/test_subscriber.py` | 28 | ✅ Covers Auto-Rebase, Clamping, Connection errors. |
| `tests/test_aggregator.py` | 28 | ✅ Covers report merging and dynamic thresholds. |

---

## Architecture

```
k6 / pub.go / mvp_pub.py ──▶ [Mosquitto] ──▶ subscriber.py (Auto-Rebase)
                                                   │
                                            metrics.py (stats)
                                                   │
                                            reporter.py (term/csv/json/md)
                                                   │
                                            plotter.py (charts + report.md)
```

---

## DONE (Key Milestones)

- [x] **Subscriber Robustness (P1)**: Connection exception handling + negative latency protection.
- [x] **Multi-run Aggregation (P2)**: Directory/Glob support + Raw sample merging + Dynamic noise threshold.
- [x] **k6 Compatibility**: Support for k6 v1.8.0 via **Auto-Rebase** (aligns Wall Clock to Monotonic Clock).
- [x] **Visualization**: Complete charting tool with window shading and report generation.
- [x] **Documentation**: Comprehensive README and AGENT guides.

---

## What's Next (Suggested for Team)

| Priority | Task | Description |
|---|---|---|
| **P3** | Docker Compose | (Optional) Add mosquitto container for standardized local testing. |
| **P4** | CI setup | GitHub Actions: automate the 3+3 verification process. |
| **P5** | Auto-reconnect | Add graceful retry logic to Subscriber for long-running tests. |

---

## How to Continue

1. Source venv: `export PYTHONPATH=src`
2. Run tests: `uv run pytest tests/ -v`
3. Measure: `uv run mqtt-tester --count 1000 --output json -o results/report.json`
4. Compare (Aggregation): `uv run mqtt-tester --compare results/baselines/ results/experiments/`
5. Plot: `uv run mqtt-plot --input results/latencies.csv --event <t_sec>`
