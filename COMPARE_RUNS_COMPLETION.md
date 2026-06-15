# compare_runs 补全总结

**日期：** 2026-06-15
**范围：** 将 `compare_runs` 从"仅 ΔP95 阈值比较"升级为 PLAN.md 设计的完整统计方法论
**关闭：** REVIEW_IMPLEMENTATION.md P2 建议（"集成 scipy 统计显著性检验"）

---

## 1. 背景：设计与实现的落差

PLAN.md（第 437-494 行）为双运行对比设计了一套完整的统计检验框架，但实现之前只做了最简单的一步：

| 维度 | PLAN.md 设计 | 补全前实现 |
|---|---|---|
| KS 检验 | ✅ `scipy.stats.ks_2samp` | ❌ 未实现 |
| Mann-Whitney U | ✅ `scipy.stats.mannwhitneyu` | ❌ 未实现 |
| Levene 检验 | ✅ `scipy.stats.levene` | ❌ 未实现 |
| Cohen's d | ✅ 效应量 | ❌ 未实现 |
| Bootstrap P95 CI | ✅ 1000 次重采样 | ❌ 未实现 |
| 判定逻辑 | ✅ 4 条证据组合 | ⚠️ 仅 ΔP95 < noise_threshold |
| scipy 依赖 | pyproject 已声明 | 代码完全没用 |

这是从"设计完备"走向"方法论完备"最关键的一步。

---

## 2. 核心改动

### 2.1 `metrics.py` — 统计引擎

新增两个 dataclass：

- **`StatTest`** — 单个统计检验的结果（statistic / p_value / H0 描述 / 是否通过）
- **`RunComparison`** — 双运行对比的完整结果，含 `to_dict()` 序列化方法

重写 `compare_runs()`，签名扩展为：

```python
def compare_runs(
    baseline: WindowLatencyStats,
    experiment: WindowLatencyStats,
    noise_threshold_ms: float = 0.0,
    baseline_latencies_ns: Sequence[float] | None = None,   # 新增
    experiment_latencies_ns: Sequence[float] | None = None, # 新增
    n_bootstrap: int = 1000,
    alpha: float = 0.05,
    rng_seed: int = 0xC0FFEE,
) -> RunComparison:
```

**统计检验实现（4 个 scipy 辅助函数）：**

| 函数 | 检验 | H0（零假设） | 判定 |
|---|---|---|---|
| `_run_ks()` | Kolmogorov-Smirnov | 整体分布相同 | p > 0.05 → 不能拒绝 |
| `_run_mann_whitney()` | Mann-Whitney U | 中位数相同（无偏移） | p > 0.05 → 不能拒绝 |
| `_run_levene()` | Levene | 方差相同（抖动无变化） | p > 0.05 → 不能拒绝 |
| `_cohens_d()` | Cohen's d | — | \|d\| < 0.2 → 可忽略 |

**Bootstrap P95 置信区间**（`_bootstrap_p95_ci`）：对每次运行的延迟数组做 1000 次有放回重采样，取 P95 的 2.5%/97.5% 分位作为 95% CI，判定两组 CI 是否重叠。

**4-evidence 判定逻辑：**

| 证据 | 含义 | 通过条件 |
|---|---|---|
| 1. KS | 整体分布不可区分 | p > α |
| 2. Mann-Whitney | 中位数无偏移 | p > α |
| 3. Levene | 方差无变化 | p > α |
| 4. 工程 | ΔP95 可接受 | ΔP95 < 阈值 **且** CI 重叠 |

| 通过数 | 结论 | 验证状态 |
|---|---|---|
| 4/4 | 不可区分 — 验证通过 | ✅ passed |
| ≥2/4 | 有轻微差异，工程可接受（有条件通过） | ✅ passed |
| <2/4 | 有显著差异 — 未通过 | ❌ failed |

**优雅降级：** 当无原始样本（仅摘要数据）时，三个 scipy 检验标记为 `n/a`，判定回退到 ΔP95 vs 阈值的摘要模式，并在结论中明确标注"仅依据摘要"。

### 2.2 `reporter.py` — 输出层

- **`report_json()`** 新增 `latencies_ns` 参数：JSON 报告嵌入 `samples.latencies_ns`，使 compare 模式能重新读取原始样本喂给 scipy（摘要数据不足以做分布检验）
- **`comparison_terminal()`** 重写：输出统计检验表（stat/p/✓✗）+ Cohen's d + P95 置信区间 + 证据逐条列表 + ★ 结论
- **新增 `comparison_json()`**：把 `RunComparison.to_dict()` 写成 JSON 对比报告（`--output json` 模式）
- **`output()`** 调度器：透传 `path` 与 `latencies_ns`
- 顺带修复了既有 `report_terminal` / `event_window_terminal` 的 lint 问题（未用变量、过长行）

### 2.3 `mqtt_tester.py` — CLI 入口

- 新增 `-o` / `--output-path` 参数（README 已文档化但此前缺失）
- compare 模式从 JSON 读取 `samples.latencies_ns`，传给 `compare_runs` 的 `baseline_latencies_ns` / `experiment_latencies_ns`
- 缺少原始样本时打印 stderr 警告，提示用 `--output json` 重新采集
- 支持 `--output json` 输出对比报告

### 2.4 `subscriber.py` — 数据采集

- `run_subscriber()` 新增 `output_path` 参数
- 把预热后丢弃的原始延迟数组透传给 reporter，写入 JSON 的 `samples` 字段
- 独立 `main()` 同步加上 `--output-path` / `-o`

---

## 3. 数据流（补全后）

```
采集阶段                          对比阶段
─────────                        ─────────
pub.go                            mqtt-tester --compare A.json B.json
  │                                  │
  ▼                                  ├─ load_report(A) → stats + raw_ns
subscriber                          ├─ load_report(B) → stats + raw_ns
  │ ─ on_message                    │
  │   └─ latency = now - ts         ▼
  ▼                               compare_runs(baseline, experiment,
run_subscriber                      baseline_latencies_ns=raw_A,
  │                                  experiment_latencies_ns=raw_B)
  ├─ compute() → stats              │
  │                                 ├─ KS / Mann-Whitney / Levene (scipy)
  └─ output(json) ──┐               ├─ Cohen's d
                    │               ├─ bootstrap P95 CI × 2
                    ▼               ├─ 4-evidence 判定
              report.json           ▼
              {                     RunComparison
                "summary": {...},     ├─ comparison_terminal() → 表格
                "samples": {          └─ comparison_json() → JSON
                  "latencies_ns": [...]
                }
              }
```

关键点：统计检验需要**原始样本数组**，不能从摘要统计量反推。因此 JSON 报告必须携带 `samples.latencies_ns`。

---

## 4. 验证结果

### 4.1 自动化测试

```
tests/test_metrics.py: 20 passed (0.67s)
```

新增 4 个 compare_runs 测试（替换原有 3 个针对旧 dict 返回值的测试）：

| 测试 | 覆盖点 |
|---|---|
| `test_compare_runs_summary_only_fallback` | 无原始样本时降级为摘要判定 |
| `test_compare_runs_identical_raw` | 相同样本 → 4/4 证据 → 不可区分 |
| `test_compare_runs_different_raw` | 不同样本 → <2 证据 → 显著差异 |
| `test_compare_runs_variance_only` | 均值同、方差异 → Levene 失败、MW 通过 |
| `test_compare_runs_custom_threshold` | 自定义阈值影响工程证据 |
| `test_compare_runs_returns_runcomparison` | 返回类型 + to_dict 结构 |
| `test_bootstrap_ci_contains_point_estimate` | CI 包络点估计 |

### 4.2 Lint

```
ruff check src/ tests/ scripts/: All checks passed!
ruff format: 全部已格式化
```

### 4.3 端到端实测

**场景 A — 明显偏移（5.0ms → 5.4ms）：**

```
Statistical Tests:
  KS test        stat=0.5700  p=0.0000  ✗
  Mann-Whitney   stat=6116.0  p=0.0000  ✗
  Levene         stat=2.6035  p=0.1074  ✓   (方差无变化，正确)
  Cohen's d        1.4518  (notable)  ✗
P95 CI: Baseline (5.340, 5.517)  Experiment (5.843, 5.963)  Overlap: No ✗
Evidence (1/4)
★ CONCLUSION: 有显著差异 — 未通过
```

**场景 B — 微小偏移（5.0ms → 5.05ms）：**

```
Evidence (4/4)
★ CONCLUSION: 不可区分 — 验证通过
```

两种场景的判定都与方法论预期一致。

---

## 5. 文件变更清单

| 文件 | 变更类型 | 说明 |
|---|---|---|
| `src/consumer_metrics/metrics.py` | 重写 | compare_runs + RunComparison + StatTest + 4 个 scipy 辅助函数 |
| `src/consumer_metrics/reporter.py` | 修改 | JSON 嵌入原始样本；comparison_terminal/json；output 透传 |
| `src/consumer_metrics/mqtt_tester.py` | 修改 | -o 参数；compare 模式读原始样本；JSON 输出 |
| `src/consumer_metrics/subscriber.py` | 修改 | run_subscriber 接收 output_path；透传原始延迟 |
| `tests/test_metrics.py` | 修改 | 适配新签名；新增 7 个测试 |
| `config.py` / `mvp_pub.py` / `plotter.py` | 格式化 | ruff format 自动规整（无逻辑改动） |
| `PROGRESS.md` | 同步 | 模块行数、测试数、What's Next 更新 |

---

## 6. 与 PLAN.md 的对齐情况

补全后，PLAN.md 第 4.2 节"双运行统计对比"的设计承诺已**全部兑现**：

- [x] KS 检验（`ks_2samp`）
- [x] Mann-Whitney U 检验（`mannwhitneyu`）
- [x] Levene 检验（`levene`）
- [x] Cohen's d 效应量
- [x] Bootstrap P95 置信区间
- [x] 4 条证据组合判定（不可区分 / 轻微差异 / 显著差异）
- [x] 噪声阈值 ε 自动计算（`max(2×stddev, 0.5ms)`）

**仍未实现的 PLAN.md 部分**（非本次范围）：
- TOST 等效性检验（PLAN.md 提及但属进阶方法，当前 4-evidence 已足够）
- 贝叶斯估计（同上）
- report.json 中的环境元信息（git commit / OS / hostname）—— REVIEW.md E 建议

---

## 7. 后续建议

按 REVIEW_IMPLEMENTATION.md 与本次工作暴露的缺口，建议优先级：

| 优先级 | 任务 | 说明 |
|---|---|---|
| **P1** | 连接健壮性 | `Subscriber.run()` 捕获 `ConnectionRefusedError`；`max(0, latency)` 防负延迟 |
| **P2** | xk6-mqtt 修复/替换 | nil pointer 崩溃，目前 pub.go 替代 |
| **P3** | docker-compose.yaml | AGENT.md/README 提及但文件不存在 |
| **P4** | CI 搭建 | GitHub Actions：起 mosquitto + 跑测试 |
| **P5** | Subscriber 自动重连 | 长周期观察需要 |
| **P6** | 真实 key 更新实验 | 工具已就绪，投入实际验证 |
