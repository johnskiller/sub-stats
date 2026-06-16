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

**自动时钟对齐 (Auto-Rebase)：**
本工具内置了“零配置”时钟对齐技术，解决了分布式环境下发送端与接收端时钟零点不一致的问题。
- **原理**：Subscriber 在接收到第一条消息时，会自动计算发送端时间戳与本地单调时钟（Monotonic）的偏移量。
- **兼容性**：完美支持 **k6** (Wall Clock: `Date.now() * 1e6`) 和 **pub.go** (Monotonic Clock)。
- **效果**：首条消息的延迟会被自动重基准（Rebase）为 0ms，后续所有消息记录的均是**相对于首包的延迟增量 (Δ)**。这确保了即便跨机器存在数秒的时钟偏移，统计分析（KS 检验、P95 波动）依然精准可靠。

**运行模式：**

| 模式 | 说明 |
|---|---|
| **subscriber**（默认） | 连接 MQTT Broker，接收消息，测量端到端延迟 |
| **compare** | 比较两组独立运行的 JSON 报告（支持目录聚合与统计检验） |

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
| `--warmup` | `10` | 预热丢弃数 |
| `--timeout` | `120` | 测试超时（秒） |
| `--event-time` | — | 事件触发时间戳（Unix Realtime），开启 Before/During/After 窗口分析 |

**对比与聚合模式：**

| 参数 | 说明 |
|---|---|
| `--compare SOURCE1 SOURCE2` | 比较两个 JSON 报告、**目录**或 **Glob 通配符** |
| `--noise-threshold MS` | 噪声阈值（ms），0=自动。若提供多个基线文件，自动计算动态阈值 |

**示例：**

```bash
# 聚合对比：对比两个目录下的所有报告（自动合并原始数据，计算动态阈值）
uv run mqtt-tester --compare results/baselines/ results/experiments/

# 使用通配符
uv run mqtt-tester --compare "results/b*.json" "results/e*.json"
```

---

### `mqtt-plot` — 可视化工具

```
uv run mqtt-plot --input <latencies.csv> [options]
```

| 参数 | 默认值 | 说明 |
|---|---|---|
| `--input`, `-i` | — | 原始数据 CSV 文件路径（必需） |
| `--output-dir`, `-o` | `results` | 输出目录 |
| `--event` | — | 事件时间点（秒，即 `t_sec`），用于开启**背景分区着色** |
| `--compare B E` | — | 对比模式：Baseline.json Experiment.json |

**输出文件：**

| 文件 | 说明 |
|---|---|
| `timeseries.png` | 延迟时序散点图（若提供 `--event` 则包含分区背景） |
| `distribution.png` | 直方图 + KDE（自动识别窗口分区） |
| `cdf.png` | 累积分布函数（自动按窗口绘制多条曲线） |
| `percentile_bar.png` | 窗口百分位柱状图 |
| `boxplot.png` | 窗口箱线图 |
| `delta_heatmap.png` | 窗口间延迟变化热力图 |
| `report.md` | 完整报告（含统计表格 + 图表说明） |

**示例：**

```bash
# 启用窗口着色：假设事件发生在第 2 秒（参考 CSV 中的 t_sec 列）
uv run mqtt-plot --input results/latencies.csv --event 2.0 -o results/plots/

# 对比模式：生成基线对比图和 Q-Q 图
uv run mqtt-plot --compare results/baseline.json results/experiment.json
```

---

## 典型工作流

### 1. 基础测量与出图
```bash
go run scripts/pub.go --count 1000 --interval 0.01
uv run mqtt-tester --count 1000
uv run mqtt-plot --input results/latencies.csv
```

### 2. 多实验聚合对比（推荐用于生产验证）
```bash
# 1. 采集 3 次基线数据（保存为 JSON 报告以便聚合）
for i in {1..3}; do
  uv run mqtt-tester --count 2000 --output json -o results/baselines/b$i.json
  # (运行 publisher...)
done

# 2. 采集 3 次实验数据
for i in {1..3}; do
  uv run mqtt-tester --count 2000 --output json -o results/experiments/e$i.json
  # (运行 publisher...)
done

# 3. 执行聚合分析（自动处理样本合并、动态阈值计算及统计检验）
uv run mqtt-tester --compare results/baselines/ results/experiments/
```

### 3. 带窗口分析的深入观测
```bash
# 设定 10 秒后触发干扰，采集数据
uv run mqtt-tester --count 10000 --event-time $(date -v+10S +%s)
# 绘图：指定在第 10 秒进行背景分区背景着色
uv run mqtt-plot --input results/latencies.csv --event 10.0
```

---

## 文档

- [PLAN.md](PLAN.md) — 完整项目计划与技术设计
- [PAYLOAD_SPEC.md](PAYLOAD_SPEC.md) — 消息格式合约（28 字节头部）
- [AGENT.md](AGENT.md) — AI 代理工作指南
