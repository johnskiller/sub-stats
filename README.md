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

**1. 自动时钟对齐 (Auto-Rebase)：**
无需同步时钟。Subscriber 在收到首包时自动对齐发送端时钟（支持 k6 Wall Clock 和 pub.go Monotonic Clock），所有延迟均为相对于首包的增量 (Δ)。

**2. 动态事件触发 (Event Triggering)：**
不再需要计算复杂的绝对 Unix 时间戳。支持以下两种动态方式标记“干扰事件”发生的时间点：

- **信号触发 (推荐)**：启动测试后，在任何时刻运行 `pkill -USR1 -f mqtt-tester`，工具会立即记录当前时刻作为 `event_time`。
- **延迟触发**：使用 `--event-delay N`，在程序启动 N 秒后自动打下事件标记。

**运行参数：**

| 参数 | 默认值 | 说明 |
|---|---|---|
| `--count` | `1000` | 期望接收的消息数 |
| `--event-delay` | — | 启动 N 秒后自动触发事件标记 |
| `--event-time` | — | (备选) 绝对 Unix 时间戳 |
| `--output` | `term` | 输出模式: `term` / `csv` / `json` / `md` |

**对比与聚合模式：**

| 参数 | 说明 |
|---|---|
| `--compare SOURCE1 SOURCE2` | 比较两个 JSON 报告、**目录**或 **Glob 通配符** |
| `--noise-threshold MS` | 噪声阈值（ms），0=自动。若提供多个基线文件，自动计算动态阈值 |

---

### `mqtt-plot` — 可视化工具

```
uv run mqtt-plot --input <latencies.csv> [options]
```

| 参数 | 默认值 | 说明 |
|---|---|---|
| `--event` | — | 事件发生的时间点（秒，参考 CSV 中的 `t_sec`），用于开启**背景分区着色** |

---

## 典型工作流

### 1. Key 更新实测（信号触发流）
这是最精准的生产验证方式：

```bash
# 终端 1: 启动长周期观测
uv run mqtt-tester --count 10000 --output json -o results/experiment.json

# 终端 2: 运行你的干扰脚本 (trigger_key_update.sh)
# 脚本内容示例:
#   echo "Starting key update..."
#   pkill -USR1 -f mqtt-tester   <-- 关键：通知测量工具干扰开始了
#   curl -X POST http://k8s-api/update-keys
#   sleep 5
#   echo "Done."
```

### 2. 多实验聚合对比（统计学验证）
```bash
# 执行聚合分析（自动处理样本合并、动态阈值计算及统计检验）
uv run mqtt-tester --compare results/baselines/ results/experiments/
```

### 3. 生成带分区的可视化报告
```bash
# 假设信号在第 15.5 秒发出（查看终端日志或 CSV 中的 t_sec）
uv run mqtt-plot --input results/latencies.csv --event 15.5 -o results/plots/
```

---

## 文档
- [PLAN.md](PLAN.md) — 技术设计
- [PAYLOAD_SPEC.md](PAYLOAD_SPEC.md) — 消息格式
- [AGENT.md](AGENT.md) — AI 代理指南
