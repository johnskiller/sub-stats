# consumer-metrics

MQTT 端到端延迟测量与分析工具，专为分布式管线（k6 → Pulsar → Zenoh → MQTT）设计，用于量化干扰事件（如 Key 更新）对性能的影响。

## 核心特性

- **自动时钟对齐 (Auto-Rebase)**：零配置支持 k6 (Wall Clock) 和 Go (Monotonic) 混合环境，自动计算首包偏移量，消除跨机时钟差。
- **动态事件打标**：支持 SIGUSR1 信号和相对延迟 (`--event-delay`) 标记事件瞬间，完美适配人工或脚本触发的 Key 更新。
- **统计学严谨验证**：内置 KS 检验、Mann-Whitney U 检验及 Bootstrap 置信区间分析，自动排除系统底噪。
- **多实验聚合分析**：支持合并多份实验报告，建立“黄金基线”，自动计算动态噪声阈值。
- **一键自动化报表**：绘图工具自动识别 JSON 报告中的元数据，实现零参数分区渲染。

---

## 前置依赖

| 工具 | 最低版本 | 用途 |
|---|---|---|
| Python | ≥ 3.14 | 核心运行时 (uv 环境) |
| uv | ≥ 0.5 | 依赖管理与运行 |
| Go | ≥ 1.23 | 编译高性能发布者 `pub.go` |
| Mosquitto | ≥ 2.0 | 本地测试用 MQTT Broker |

---

## 快速开始

```bash
# 1. 安装依赖
uv sync --group analysis

# 2. 终端 1: 启动高精度发布者
go run scripts/pub.go --count 1000 --interval 0.01

# 3. 终端 2: 接收并生成报告
uv run mqtt-tester --count 1000 --output json -o results/report.json

# 4. 一键出图 (包含统计分析)
uv run mqtt-plot --input results/report.json -o results/plots/
```

---

## CLI 工具详解

### 1. `mqtt-tester` (订阅与分析)
```bash
uv run mqtt-tester [options]
```
| 参数 | 说明 |
|---|---|
| `--count` | 期望接收的消息数 (默认 1000) |
| `--event-delay N` | 程序启动 N 秒后自动打下事件标记 |
| `--output <mode>` | `term` (默认), `json`, `csv`, `md` |
| `--compare S1 S2` | 比较两组报告（支持目录、文件、Glob 通配符） |
| `--noise-threshold` | 硬阈值 (ms)。若有多份基线，则自动计算动态阈值 |

**动态标记技巧**：启动测试后，在干扰脚本中执行 `pkill -USR1 -f mqtt-tester` 即可精准记录事件点。

### 2. `mqtt-plot` (可视化)
```bash
uv run mqtt-plot --input results/report.json [options]
```
- **智能模式**：直接传入 `.json` 报告，工具会自动查找关联的 `latencies.csv` 并自动设置 `--event` 分区线。
- **输出**：生成时序图 (Timeseries)、累积分布 (CDF)、箱线图 (Boxplot) 及多维延迟热力图。

### 3. `scripts/pub.go` (高性能发布者)
```bash
go run scripts/pub.go --count 5000 --size 128 --interval 0.001
```
支持 `CLOCK_UPTIME_RAW` 高精度时钟，Payload 严格遵守 28 字节协议头规范。

---

## 典型生产工作流

### 第一步：收集 3 次黄金基线 (Baseline)
```bash
for i in {1..3}; do
  uv run mqtt-tester --count 5000 --output json -o results/baselines/b$i.json
  # (在此期间运行 k6 或 pub.go)
done
```

### 第二步：执行干扰实验 (Experiment)
```bash
# 启动观测
uv run mqtt-tester --count 5000 --output json -o results/experiment.json
# 触发 Key 更新 (并在脚本开头发送 SIGUSR1 信号)
pkill -USR1 -f mqtt-tester && ./trigger_key_update.sh
```

### 第三步：全自动验证与出图
```bash
# 1. 统计学对比判定 (自动聚合基线，排除噪声)
uv run mqtt-tester --compare results/baselines/ results/experiment.json

# 2. 生成带分区的精美报表
uv run mqtt-plot --input results/experiment.json -o results/plots/
```

---

## 相关文档
- [PAYLOAD_SPEC.md](PAYLOAD_SPEC.md) — 28 字节头部协议规范
- [AGENT.md](AGENT.md) — AI 助手与二次开发指南
- [PLAN.md](PLAN.md) — 原始技术路线与方法论
