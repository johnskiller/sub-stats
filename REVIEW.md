# Project Design Review — consumer-metrics

**Reviewer:** Gemini CLI
**Date:** 2026-06-12
**Status:** Completed

## 1. 核心设计评价 (Core Evaluation)

本项目在 MQTT 端到端延迟测量方案上表现出极高的专业性，特别是在以下几点：

- **方法论正确性**：明确了“相对变化优于绝对值”的原则，有效规避了分布式系统间时钟同步的复杂性。
- **统计学严谨性**：引入了双运行对比（Baseline vs Experiment）以及 KS 检验、TOST 等等效性检验方法，使得性能分析从感性认识上升到数据驱动。
- **工程实用性**：提供了事件窗口分析模型（Before/During/After），直接对准了“密钥更新”这一核心业务干扰场景。

## 2. 改进建议 (Recommendations)

### A. 时钟漂移保护 (Clock Drift Protection)
- **风险**：虽然关注相对值，但长周期运行（>10min）中，系统 realtime 可能因 NTP 同步发生跳变，干扰窗口归属。
- **建议**：在 \`LatencyRecord\` 中同时记录接收时的 \`monotonic_ns\`，并以其作为内部窗口划分的唯一依据，仅保留 \`realtime\` 用于事后日志对齐。

### B. 事件触发精度与噪声缓冲 (Event Marker & Buffer)
- **风险**：通过 HTTP 或外部触发 \`set_event_marker\` 会引入毫秒级的网络抖动，可能导致窗口切换时的归属污染。
- **建议**：在窗口切换处引入“不确定性缓冲区”（Uncertainty Buffer）。例如，丢弃或标记事件发生前后 50-100ms 内的数据，以确保 \`During\` 窗口反映的是纯粹的干扰态。

### C. 健壮性指标 (Robustness Metrics)
- **风险**：密钥更新可能不仅导致延迟增加，还可能引起丢包或乱序。
- **建议**：在 \`WindowLatencyStats\` 中增加 \`loss_rate\`（丢包率）和 \`out_of_order_count\`（乱序计数）指标。

### D. 窗口转换的 Warmup
- **建议**：支持为 \`During\` 和 \`After\` 窗口配置独立的 \`warmup_count\` 或时间偏移。系统从正常态切换到干扰态，以及从干扰态恢复时，通常存在短暂的非典型瞬态。

### E. 数据追溯 (Traceability)
- **建议**：在 \`report.json\` 中自动捕获执行时的环境信息（如 Git Commit ID, OS 类型, Python 版本），确保多次实验结果的可追溯性。

---

## 3. 结论 (Conclusion)

当前设计文档非常完善，具备极强的落地指导意义。建议在下一阶段开发中优先考虑 **A (时钟漂移)** 和 **B (窗口切换缓冲区)** 的实现，以进一步提升统计结果的可靠性。
