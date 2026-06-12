# Project Progress

Last session: 2026-06-12
Commits: 7 (9885590 → 2e067a2)

---

## What Exists

### Source Code (src/consumer_metrics/)

| Module | Lines | Status | Description |
|---|---|---|---|
| `subscriber.py` | 150 | ✅ | MQTT subscriber: connect, receive, parse 28B header, compute latency, save raw CSV |
| `mqtt_tester.py` | 85 | ✅ | Unified CLI: subscriber mode (default) + compare mode |
| `config.py` | 218 | ✅ | YAML + CLI + defaults config with validation |
| `metrics.py` | 268 | ✅ | `compute()` percentiles, `compute_windows()` event window, `compare_runs()` baseline vs experiment |
| `reporter.py` | 242 | ✅ | Output: terminal table, CSV summary, JSON, Markdown |
| `plotter.py` | 448 | ✅ | Charts: timeseries, distribution, CDF, percentile bar, boxplot, CI comparison, Q-Q; auto-generates report.md with stats |

### Tests

| File | Tests | Status |
|---|---|---|
| `tests/test_metrics.py` | 16 | ✅ All pass |

### Scripts & Tools

| File | Description |
|---|---|
| `scripts/pub.go` | Go MQTT publisher (PAYLOAD_SPEC format, CLOCK_UPTIME_RAW) |
| `scripts/mvp_pub.py` | Python MQTT publisher via mosquitto_pub (fallback) |
| `k6/test.js` | k6 MQTT test script (requires xk6-mqtt, currently broken) |

### Documents

| File | Content |
|---|---|
| `PLAN.md` | Full design doc: architecture, module specs, methodology, 3 operation modes |
| `PAYLOAD_SPEC.md` | Wire format: 28-byte header (timestamp_ns, seq, realtime_ns, payload_id) + padding |
| `AGENT.md` | Agent working guide: commands, architecture rules, paho-mqtt tips |
| `README.md` | Quickstart + full CLI reference for all 3 tools |
| `REVIEW.md` | External design review with 4 accepted recommendations |

---

## Architecture

```
k6 / pub.go / mvp_pub.py ──▶ [Mosquitto] ──▶ subscriber.py
                                                     │
                                              metrics.py (stats)
                                                     │
                                              reporter.py (term/csv/json/md)
                                                     │
                                              plotter.py (charts + report.md)
```

### Three Operation Modes

| Mode | CLI | Use Case |
|---|---|---|
| **subscriber** (default) | `uv run mqtt-tester --count 1000` | Single-run measurement |
| **compare** | `uv run mqtt-tester --compare A.json B.json` | Baseline vs Experiment verification |
| **plot** (separate tool) | `uv run mqtt-plot --input latencies.csv` | Visualization from CSV data |

### Key Design Decisions

- **Relative changes over absolute values**: Cross-machine clock skew makes absolute latency meaningless; only Δ matters
- **Dual-run comparison**: Cannot roll back system to "broken" state, so compare independent Baseline vs Experiment runs
- **CLOCK_UPTIME_RAW on macOS**: Python's `time.monotonic_ns()` uses this, not CLOCK_MONOTONIC; Go publisher must match
- **No Publisher in project**: k6 was intended but xk6-mqtt v0.3.0 crashes; fallback is `pub.go` (Go) or `mvp_pub.py` (Python)

---

## Git History

```
9885590 Initial commit: project structure + design docs
25a2bc3 MVP: subscriber + mvp_pub (validated end-to-end)
6a4f1bb Phase 2: config + metrics + reporter modules
c0d3495 Phase 2+: Go publisher + k6 script
cbab0da Phase 3: plotter + 16 unit tests
97c74f6 report.md: auto-generated stats + chart descriptions
2e067a2 README: comprehensive CLI reference
```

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

### How to Run

```bash
# Source venv
cd /Users/john/Projects/consumer-metrics
export PYTHONPATH=src

# Publish test messages
go run scripts/pub.go --count 100 --interval 0.01

# Measure (in another terminal)
uv run mqtt-tester --count 100

# Plot
uv run mqtt-plot --input results/latencies.csv -o results/

# Run tests
PYTHONPATH=src .venv/bin/python -m pytest tests/ -v
```

### What's Next (Suggested Priority)

| Priority | Task | Description |
|---|---|---|
| **P1** | Fix xk6-mqtt or replace | nil pointer crash in `client_publish.go:25` with k6 v2.0.0-rc1 + xk6-mqtt v0.3.0 |
| **P2** | Docker Compose | Add mosquitto container for CI/testing |
| **P3** | CI setup | GitHub Actions: install deps, start mosquitto, run tests |
| **P4** | Auto-reconnect | Subscriber should handle broker disconnects gracefully |
| **P5** | Plotter: event window shading | Timeline charts with before/during/after zones |
| **P6** | Real key-update experiment | Use the tool for its intended purpose |

---

## Known Issues

1. **xk6-mqtt v0.3.0 nil pointer**: Crashes in `client_publish.go:25` when calling `client.publish()` from `on("connect")`. `pub.go` works as replacement.
2. **No window data in CSV**: Subscriber doesn't assign window labels (before/during/after) to raw CSV records yet; plotter can't shade event windows.
3. **LSP warnings**: Pyright/pylance shows import errors for packages installed in venv (safe to ignore).
4. **go.mod in project root**: Created for pub.go; module name is `consumer-metrics-pub` (cosmetic).

---

## How to Continue in a Fresh Session

1. Read this file first
2. Source venv: `cd /Users/john/Projects/consumer-metrics && export PYTHONPATH=src`
3. Check Mosquitto: `brew services list | grep mosquitto`
4. Run tests: `PYTHONPATH=src .venv/bin/python -m pytest tests/ -v`
5. Pick up from "What's Next" above