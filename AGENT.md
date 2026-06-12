# consumer-metrics — Agent 工作指南

## 项目概述

MQTT 端到端延迟测量工具。本质是一个 MQTT Subscriber，部署在 K8s 集群中接收消息，**测量整条管线端到端延迟在干扰事件前后的变化**。

### 管线

```
k6 → Pulsar → Producer → Zenoh Router → Zenoh Router → Consumer → Mosquitto → 本项目的 Subscriber
```

### 核心概念

- **Subscriber**：接收 MQTT 消息，计算延迟，分割事件窗口，检测丢包/乱序
- **k6**：流量发生器，直接通过 MQTT 发送消息（生产 + 本地测试通用）
- **事件窗口分析**：Before / During / After 三个时段的延迟统计对比
- **双运行对比**：Baseline vs Experiment 的统计检验
- **不关注绝对延迟值**，只关注相对变化（Δ）

## 关键命令

| 操作 | 命令 |
|---|---|
| 安装依赖 | `uv sync` |
| 安装全部（含分析工具） | `uv sync --group analysis` |
| 添加依赖 | `uv add <package>` |
| 运行 Subscriber | `uv run mqtt-tester --count 1000` |
| 事件窗口模式 | `uv run mqtt-tester --event-time "2026-06-11T10:30:30Z"` |
| 双运行对比 | `uv run mqtt-tester --compare A.json B.json` |
| 生成 Markdown 报告 | `uv run mqtt-tester --output md` |
| 生成图表 | `uv run mqtt-plot --input results/latencies.csv --format png` |
| 本地 k6 发测试消息 | `k6 run test.js`（使用 PAYLOAD_SPEC.md 格式） |
| 启动本地 Mosquitto | `docker compose up -d` |
| 格式化代码 | `uv run ruff format .` |
| 类型检查 | `uv run mypy src/` |

## 项目结构

```
consumer-metrics/
├── PLAN.md                     # 完整项目计划（必读）
├── PAYLOAD_SPEC.md             # 消息格式合约（k6 + Publisher 共同遵守）
├── AGENT.md                    # 本文件
├── pyproject.toml
├── docker-compose.yml
├── src/consumer_metrics/
│   ├── __init__.py
│   ├── mqtt_tester.py          # CLI 入口 & 测试编排
│   ├── subscriber.py           # 消息接收 & 延迟测量
│   ├── metrics.py              # 统计 & 事件窗口 & 双运行对比
│   ├── reporter.py             # 终端/CSV/JSON/Markdown 输出
│   ├── plotter.py              # 可视化（matplotlib + seaborn）
│   └── config.py               # 配置加载
├── tests/
├── scenarios/
└── results/
```

## 架构规则

1. **单向依赖**：`mqtt_tester.py` → 所有模块；`metrics.py` 依赖 numpy + scipy；`reporter.py` 依赖 metrics
2. **消息格式**：严格遵循 `PAYLOAD_SPEC.md`，28 字节头部 + 填充
3. **时间精度**：延迟计算用 `time.monotonic_ns()`，realtime 用于事件窗口对齐
4. **事件标记**：`subscriber.set_event_marker()` 可从外部调用（HTTP endpoint 预留）
5. **回调约束**：`on_message` 中只做解析/计算/存储，不做 IO
6. **配置优先级**：CLI > 环境变量 > YAML > 默认值
7. **Subscriber 默认 broker 地址**：`mosquitto-svc`（K8s service name）
8. **双运行对比**：使用 scipy 的统计检验，不重新实现 |

## 命名规范

- 模块：小写蛇形（`publisher.py`）
- 类：PascalCase（`LatencyReport`, `EventWindowReport`）
- 函数：小写蛇形（`compute_windows`）
- 常量：大写蛇形（`HEADER_SIZE = 28`, `HEADER_FORMAT = "!qqqI"`）
- 私有：下划线前缀（`_on_message`, _records）

## 测试要求

- `tests/` 对应 `src/consumer_metrics/` 各模块
- 纯函数（metrics、config）要求单元测试覆盖
- Publisher/Subscriber 用 Docker Mosquitto 做集成测试
- Payload 编解码必须做往返测试（round-trip）
- 事件窗口测试用模拟数据（固定时间戳），不依赖真实时钟

## 关键依赖

| 包 | 用途 | 分组 |
|---|---|---|
| `paho-mqtt` | MQTT 客户端 | 核心 |
| `numpy` | 百分位计算 | 核心 |
| `scipy` | 统计检验（KS, Mann-Whitney, Levene） | 核心 |
| `pyyaml` | 配置解析 | 核心 |
| `matplotlib` | 图表生成 | analysis |
| `seaborn` | 统计图表 | analysis |
| `pandas` | 数据加载 & 处理 | analysis |
| `pytest` | 测试 | dev |
| `ruff` | 格式 & lint | dev |
| `mypy` | 类型检查 | dev |

## 三种运行模式

| 模式 | 命令 | 用途 |
|---|---|---|
| 单次运行 | `uv run mqtt-tester --count 1000` | 普通测量 |
| 事件窗口 | `uv run mqtt-tester --event-time "..."` | 一次运行内对比 Before/During/After |
| 双运行对比 | `uv run mqtt-tester --compare A.json B.json` | Baseline vs Experiment 统计检验 |

## paho-mqtt 避坑

- `paho-mqtt` 2.x 默认 `protocol=mqtt.MQTTv311`，不再支持 `MQTTv31`
- `on_message` 回调执行在 paho 网络线程，不要在里面做任何 IO
- `loop_start()` / `loop_stop()` 管理后台线程
- `on_publish` 回调仅对 QoS 1/2 有意义（确认到达 broker）
- 断开时用 `disconnect()` + `loop_stop()`，不要直接杀线程

## 后续扩展预留

- `subscriber.py` 预留 `set_event_marker()` 方法，可暴露为 HTTP endpoint
- `metrics.py` 的窗口逻辑可以独立为库函数，供事后分析脚本使用
- `reporter.py` 可扩展 Prometheus 格式（`mode: prom`）