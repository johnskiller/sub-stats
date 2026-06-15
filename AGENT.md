# consumer-metrics — Agent 工作指南

## 核心流程

### 1. 采集流程 (Measurement)
- **Subscriber**: `src/consumer_metrics/subscriber.py`。
  - 使用 `time.monotonic_ns()` 确保时间单调递增。
  - 核心逻辑在 `on_message`：解析 28 字节头部，计算延迟。
  - **关键点**: 如果传入 `--event-time`，它会将实时 Unix 时间转换为 Monotonic 轴，并在保存 CSV 时标记窗口。

### 2. 分析与对比流程 (Analysis & Comparison)
- **Metrics**: `src/consumer_metrics/metrics.py` 提供 SciPy 统计函数。
- **Aggregator**: `src/consumer_metrics/aggregator.py`。
  - **核心能力**: 合并多个 JSON 报告中的原始 `latencies_ns` 采样数组（使用 `numpy.concatenate`）。
  - **动态阈值**: 计算多个基线运行 P95 的标准差 $\sigma��动态设置 `noise_threshold = max(3*stddev, 1.0ms)`。
- **Compare Mode**: `mqtt-tester --compare` 调用 aggregator 加载数据，再调用 metrics 进行 KS、Mann-Whitney 等检验。

### 3. 可视化流程 (Visualization)
- **Plotter**: `src/consumer_metrics/plotter.py`。
  - **输入**: 优先读取 CSV 中的 `window` 列。
  - **分区着色**: 只有在命令行传入 `--event <seconds>` 且 CSV 包含 window 列时，`plot_timeseries` 才会渲染背景着色 (`axvspan`)。
  - **CDF**: 自动根据 window 列绘制多条对比曲线。

## 关键技术规范

- **PAYLOAD_SPEC**: 28 字节头部必须保持对齐。
- **时钟同步**: 本地 macOS 测试必须使用 `CLOCK_UPTIME_RAW` 兼容的时间源。
- **统计判定**: 采用 4 项证据判定体系（KS, MW, Levene, 工程指标）。

## 调试建议

- 如果 CDF 图为空，检查 CSV 是否只有 `transition` 标签（plotter 会过滤 transition）。
- 如果 Timeseries 没有分区背景，检查是否漏掉了 `--event` 参数。
- 聚合分析前，确保 JSON 报告是通过 `--output json` 生成且包含 `samples` 字段。

## 依赖管理

- 核心统计：`numpy`, `scipy`
- 绘图分析：`matplotlib`, `seaborn`, `pandas` (位于 `analysis` 依赖组)
