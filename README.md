# consumer-metrics

MQTT 端到端延迟测量与分析工具。

## 前置依赖

| 工具 | 最低版本 | 用途 | 安装 |
|---|---|---|---|
| Python | ≥ 3.14 | 项目运行时 | `brew install python@3.14` |
| uv | ≥ 0.5 | 包管理 | `brew install uv` |
| Docker | ≥ 24 | 运行本地 Mosquitto Broker | `brew install docker` |
| Mosquitto | ≥ 2.0 | MQTT Broker（本地测试） | `brew install mosquitto` 或直接用 Docker |
| k6 | ≥ 0.50 | 流量发生器，发送符合 PAYLOAD_SPEC 的消息 | `brew install k6` |

> k6 需要额外安装 [xk6-mqtt](https://github.com/grafana/xk6-mqtt) 扩展才能发送 MQTT 消息。或者使用标准 k6 + 扩展构建版本：`xk6 build --with github.com/grafana/xk6-mqtt`

## 快速开始

```bash
# 1. 安装项目依赖
uv sync
uv sync --group analysis   # 包括画图工具（可选）

# 2. 启动本地 MQTT Broker
docker compose up -d

# 3. k6 通过 MQTT 发送测试消息
k6 run test.js --vus 1 --iterations 3000

# 4. Subscriber 接收并测量（输出 Markdown 报告）
uv run mqtt-tester --count 3000 --event-time "2026-06-11T10:30:30Z" --output md

# 5. 生成可视化图表 + 完整报告
uv run mqtt-plot --input results/latencies.csv --event "2026-06-11T10:30:30Z"

# 双运行对比验证（核心场景）
uv run mqtt-tester --compare results/baseline.json results/experiment.json
```

## 文档

- [PLAN.md](PLAN.md) — 完整项目计划与技术设计
- [PAYLOAD_SPEC.md](PAYLOAD_SPEC.md) — 消息格式合约（k6 和 Subscriber 共同遵守）
- [AGENT.md](AGENT.md) — AI 代理工作指南