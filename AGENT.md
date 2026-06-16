# consumer-metrics — Agent 工作指南

## 核心技术链条

### 1. 采集 (Measurement) — `subscriber.py`
- **Auto-Rebase**: 记录首包偏移量 `_rebase_offset`，支持 k6 Wall Clock 与 Go Monotonic Clock 混合计算。
- **Dynamic Trigger**: 监听 `SIGUSR1` 信号捕获 `event_time`，无需外部预计算时间戳。
- **Data Persistence**: 计算 `event_rel_s`（相对于首包的时间），并存入 JSON 元数据，为可视化闭环提供依据。

### 2. 分析 (Analysis) — `metrics.py` & `aggregator.py`
- **Raw Merge**: 使用 `numpy.concatenate` 合并多份报告的原始采样点，而非简单的指标平均。
- **Statistical Tests**: 基于 SciPy 的 KS 检验（分布）、Mann-Whitney（中位偏移）、Levene（方差波动）及 Bootstrap P95 CI。
- **Dynamic Threshold**: `max(3 * stddev(baseline_P95s), 1.0ms)`。

### 3. 可视化 (Visualization) — `plotter.py`
- **Parameter Loop**: 智能模式 (`--input report.json`) 会自动读取元数据中的 `event_rel_s` 和同目录下的 `latencies.csv`。
- **Window Shading**: 识别 `window` 列，自动在时序图中绘制背景分区并生成对比图。

---

## 调试与开发建议

- **可视化空白**：若 CDF 为空，通常是由于所有点均落入 `transition` 标签。
- **测试环境**：本地 macOS 测试务必确认 `pub.go` 使用 `CLOCK_UPTIME_RAW`。
- **代码风格**：保持 `pyproject.toml` 定义的 Ruff/Mypy 规范。

## 关键文件索引
- `PAYLOAD_SPEC.md`: 28 字节二进制协议头定义。
- `PROGRESS.md`: 项目最新研发进度。
- `REVIEW_IMPLEMENTATION.md`: 统计学方法论审核记录。
