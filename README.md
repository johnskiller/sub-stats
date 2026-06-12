# consumer-metrics

MQTT 端到端延迟测量与分析工具。

## 前置依赖

| 工具 | 最低版本 | 用途 | 安装 |
|---|---|---|---|
| Python | ≥ 3.14 | 项目运行时 | `brew install python@3.14` |
| uv | ≥ 0.5 | 包管理 | `brew install uv` |
| Docker | ≥ 24 | 运行本地 Mosquitto Broker | `brew install docker` |
| Mosquitto | ≥ 2.0 | MQTT Broker | `brew install mosquitto` |
| Go | ≥ 1.23 | 编译 pub.go 发布者 | `brew install go` |

## 快速开始

```bash
# 安装依赖
uv sync

# 确保 Mosquitto 在运行
brew services start mosquitto

# 终端 1：发布 100 条测试消息
go run scripts/pub.go --count 100 --interval 0.01

# 终端 2：接收并测量
uv run mqtt-tester --count 100

# 出图
uv run mqtt-plot --input results/latencies.csv -o results/
```

---

## CLI 参考

### `mqtt-tester` — MQTT 订阅者/测量工具

```
uv run mqtt-tester [options]
```

**运行模式：**

| 模式 | 说明 |
|---|---|
| **subscriber**（默认） | 连接 MQTT Broker，接收消息，测量端到端延迟 |
| **compare** | 比较 Baseline 和 Experiment 两次独立运行的 JSON 报告 |

**MQTT 连接参数：**

| 参数 | 默认值 | 说明 |
|---|---|---|
| `--broker` | `localhost` | MQTT broker 主机名 |
| `--port` | `1883` | MQTT broker 端口 |
| `--topic` | `test/latency` | 测试主题 |
| `--qos` | `1` | QoS 等级 (0/1/2) |

**测试参数：**

| 参数 | 默认值 | 说明 |
|---|---|---|
| `--count` | `1000` | 期望接收的消息数 |
| `--size` | `128` | Payload 大小（字节，最小 28） |
| `--warmup` | `10` | 预热丢弃数（自动调整 ≤ count/4） |
| `--timeout` | `120` | 测试超时（秒） |

**输出参数：**

| 参数 | 默认值 | 说明 |
|---|---|---|
| `--output` | `term` | 输出模式: `term` / `csv` / `json` / `md` |
| `--config` | — | YAML 配置文件路径 |

**对比模式：**

| 参数 | 说明 |
|---|---|
| `--compare BASELINE EXPERIMENT` | 比较两个 JSON 报告 |
| `--noise-threshold MS` | 噪声阈值（ms），0=自动计算 |

**示例：**

```bash
# 基本使用
uv run mqtt-tester --count 500

# 远程 broker
uv run mqtt-tester --broker mosquitto-svc --port 1883 --topic test/perf --count 10000

# 输出 JSON 报告（用于后续对比）
uv run mqtt-tester --count 5000 --output json

# 双运行对比
uv run mqtt-tester --compare results/baseline.json results/experiment.json --output term
```

---

### `pub.go` — Go MQTT 发布者

```
go run scripts/pub.go [options]
```

| 参数 | 默认值 | 说明 |
|---|---|---|
| `--broker` | `tcp://localhost:1883` | MQTT broker URL（需带 `tcp://` 前缀） |
| `--topic` | `test/latency` | 发布主题 |
| `--qos` | `1` | QoS 等级 (0/1/2) |
| `--count` | `10` | 消息数量 |
| `--size` | `128` | Payload 大小（字节） |
| `--interval` | `0.1` | 发送间隔（秒，0=burst） |

**示例：**

```bash
# 基础
go run scripts/pub.go --count 100

# 远程 broker
go run scripts/pub.go --broker tcp://mosquitto-svc:1883 --topic test/perf --count 5000 --interval 0

# 大 payload
go run scripts/pub.go --size 1024 --count 100
```

> `pub.go` 发送的 payload 符合 `PAYLOAD_SPEC.md` 定义的 28 字节头部格式。
> 时间戳使用 `CLOCK_UPTIME_RAW`（macOS）以匹配 Python 的 `time.monotonic_ns()`。

---

### `mqtt-plot` — 可视化工具

```
uv run mqtt-plot --input <latencies.csv> [options]
```

| 参数 | 默认值 | 说明 |
|---|---|---|
| `--input`, `-i` | — | 原始数据 CSV 文件路径（必需） |
| `--output-dir`, `-o` | `results` | 输出目录 |
| `--fmt` | `png` | 图片格式: `png` / `svg` |
| `--event` | — | 事件时间戳（秒），用于窗口着色 |
| `--compare B E` | — | 对比模式：Baseline.json Experiment.json |

**输出文件：**

| 文件 | 说明 |
|---|---|
| `timeseries.png` | 延迟时序散点图 |
| `distribution.png` | 直方图 + KDE |
| `cdf.png` | 累积分布函数 |
| `percentile_bar.png` | 窗口百分位柱状图（需 event） |
| `boxplot.png` | 窗口箱线图（需 event） |
| `comparison_ci.png` | 基线对比图（对比模式） |
| `comparison_qq.png` | Q-Q 图（对比模式） |
| `report.md` | 完整报告（含统计表格 + 图表说明） |

**示例：**

```bash
# 基本
uv run mqtt-plot --input results/latencies.csv

# 指定输出目录和格式
uv run mqtt-plot --input results/latencies.csv -o report/ --fmt svg

# 带事件标记
uv run mqtt-plot --input results/latencies.csv --event 30.5

# 对比模式
uv run mqtt-plot --compare results/baseline.json results/experiment.json
```

---

## YAML 配置文件

CLI 参数 > YAML 文件 > 代码默认值。配置文件示例：

```yaml
mqtt:
  host: mosquitto-svc
  port: 1883
  topic: test/latency
  qos: 1
  client_id_prefix: cm-
  clean_session: true
  connect_timeout: 10.0

test:
  message_count: 3000
  message_size: 128
  publish_interval: 0.01
  warmup_count: 10
  test_timeout: 120.0

output:
  mode: term      # term | csv | json | md
```

使用：`uv run mqtt-tester --config myconfig.yaml`

---

## 典型工作流

### 1. 本地延迟测量

```bash
go run scripts/pub.go --count 1000 --interval 0.01
uv run mqtt-tester --count 1000
```

### 2. Key 更新验证（双运行对比）

```bash
# Phase 1: Baseline（无事件）
uv run mqtt-tester --count 5000 --output json -o results/baseline.json

# Phase 2: Experiment（触发 key 更新后运行）
uv run mqtt-tester --count 5000 --output json -o results/experiment.json

# Phase 3: 对比
uv run mqtt-tester --compare results/baseline.json results/experiment.json
```

### 3. 生成报告

```bash
uv run mqtt-plot --input results/latencies.csv -o results/
# open results/report.md
```

---

## 文档

- [PLAN.md](PLAN.md) — 完整项目计划与技术设计
- [PAYLOAD_SPEC.md](PAYLOAD_SPEC.md) — 消息格式合约（28 字节头部）
- [AGENT.md](AGENT.md) — AI 代理工作指南