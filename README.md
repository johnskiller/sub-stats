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

# 出图 (基础模式)
uv run mqtt-plot --input results/latencies.csv -o results/
```

---

## CLI 参考

### `mqtt-tester` — MQTT 订阅者/测量工具

```
uv run mqtt-tester [options]
```

**1. 自动时钟对齐 (Auto-Rebase)：**
内置“零配置”对齐技术。Subscriber 收到首包时自动计算时钟偏移，完美支持 **k6** (Wall Clock) 和 **pub.go** (Monotonic)。所有延迟记录均相对于首包增量 (Δ)。

**2. 动态事件触发 (Event Triggering)：**
- **信号触发 (推荐)**：启动测试后，运行 `pkill -USR1 -f mqtt-tester` 记录当前为事件点。
- **延迟触发**：使用 `--event-delay N`，程序启动 N 秒后自动打标。
- **自动化**：事件标记会自动保存至 JSON 报告中，供绘图工具读取。

---

### `mqtt-plot` — 可视化与自动化报表

```
uv run mqtt-plot --input <results/report.json> [options]
```

**一键绘图 (New!)：**
绘图工具现在支持直接读取 **JSON 报告**。
- **自动对齐**：自动从 JSON 元数据中提取 `event_rel_s`。
- **自动加载**：自动定位同目录下的 `latencies.csv` 原始数据。
- **效果**：无需输入任何参数，即可获得带有彩色背景分区（Before/During/After）的精美图表。

**输出文件：**
- `timeseries.png`：延迟时序图（含背景分区）。
- `cdf.png`：累积分布函数（按窗口分区绘制）。
- `boxplot.png` / `delta_heatmap.png`：窗口间性能对比。
- `report.md`：包含统计表格与图表解释的完整报告。

---

## 典型工作流

### 1. 生产环境 Key 更新验证（极致简化版）

这是推荐的标准化操作流：

```bash
# 终端 1: 启动长周期观测
uv run mqtt-tester --count 10000 --output json -o results/experiment_01.json

# 终端 2: 运行干扰脚本
pkill -USR1 -f mqtt-tester && ./trigger_key_update.sh

# 测试完成后，直接一键出图 (无需寻找时间参数)
uv run mqtt-plot --input results/experiment_01.json -o results/plots/
```

### 2. 多实验聚合对比（统计学双重验证）

用于严格判定两组实验是否有显著性能差异：

```bash
# 对比两个目录下的多份实验报告
# 自动合并原始采样点、计算动态噪声阈值、执行 KS/MW 检验
uv run mqtt-tester --compare results/baselines/ results/experiments/
```

---

## 文档
- [PLAN.md](PLAN.md) — 技术设计
- [PAYLOAD_SPEC.md](PAYLOAD_SPEC.md) — 消息格式
- [AGENT.md](AGENT.md) — AI 代理指南
