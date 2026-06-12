# MQTT 端到端延迟测量工具 — 项目计划

## 概述

构建一个 MQTT Subscriber，在复杂管线末端接收消息，测量端到端延迟，**核心目的是观测干扰事件（如密钥更新）发生前后的延迟变化**。

### 管线全景

```
生产路径 A:  [k6] ──▶ [MQTT (ingress)] ──▶ [Producer] ──▶ [Zenoh Router] ──▶ [Zenoh Router] ──▶ [Consumer] ──▶ [Mosquitto] ──▶ Subscriber
                                                                                                                     (本项目)
生产路径 B:  [k6] ──▶ [Pulsar] ──▶ [Producer] ──▶ [Zenoh Router] ──▶ [Zenoh Router] ──▶ [Consumer] ──▶ [Mosquitto] ──▶ Subscriber
                                                                                                                     (本项目)
本地测试:    [k6] ──▶ [Mosquitto] ───────────────────────────────────────────────────────────────────────────────────▶ Subscriber
                                                                                                                     (本项目)
                ↑                          ↑                                                             ↑
            k6 打时间戳                Producer 可从 Pulsar 或 MQTT 数据源消费     k6 可直连 Mosquitto（本地测试绕过管线）
            我们定义 payload 格式

干扰事件:
            HTTP 请求 ──▶ [Key Manager] ──▶ Zenoh event ──▶ Producer/Consumer 更新 key
```

### 核心定位

| 角色 | 说明 |
|---|---|
| **本项目的 Subscriber** | 生产组件 — 部署在 K8s 集群，接收 MQTT 消息，测量延迟 |
| **k6** | 流量发生器，直接通过 MQTT 协议发送消息（生产 + 本地测试通用） |
| **Mosquitto** | MQTT Broker，与 Subscriber 同 K8s 集群、同 Namespace，无 TLS |

### 核心目标

1. 接收经过完整管线的 MQTT 消息，提取 k6 时间戳，计算端到端延迟
2. 提供**事件窗口分析**：在一次运行内，对比 key 更新前后的延迟变化（适用于可回滚的测试环境）
3. 提供**双运行统计对比**：独立运行 Baseline（无事件）和 Experiment（有事件），用统计检验判断两者是否不可区分（适用于当前生产环境——无法回滚到"有抖动"状态）
4. 本地测试直接用 k6 通过 MQTT 协议发送消息，无需额外模拟器

---

## 测量方法论

### 价值观：相对变化优于绝对值

由于管线跨越多个 VPC、EC2、K8s 集群，Subscriber 和 k6 之间存在**恒定时钟偏差**：

```
latency_raw = subscriber_monotonic_ns - k6_monotonic_ns
            = 真实延迟 + 时钟偏差
```

**时钟偏差在数分钟内可视为恒定**，因此：

| 关注 | 不关注 |
|---|---|
| ΔP50 / ΔP95 / ΔP99 在事件前后的变化 | 绝对值是否精确到毫秒级 |
| Stddev 是否在事件窗口内增大 | 实际延迟是 100ms 还是 200ms |
| 异常值密度在事件前后的变化 | 跟其他系统的绝对对比 |
| 恢复时间（事件结束后多久回到基线） | — |

### 事件窗口模型

```
      Before Window          During Window           After Window
├─────────────────────────┼─────────────────────┼─────────────────────────┤
    连续消息流              key 更新事件           连续消息流
                           HTTP 请求
                           Zenoh event 传播
                           Producer/Consumer
                           切换密钥
```

| 窗口 | 定义 | 用途 |
|---|---|---|
| Before | 事件触发前 ≥30 秒的连续数据 | 建立基线分布 |
| During | 事件触发后 0–30 秒（可配置） | 观测峰值变化 |
| After | 事件结束后 ≥30 秒的连续数据 | 验证是否恢复基线 |

**注意：** During 窗口的时长取决于 key 更新 event 在 Zenoh 链路上的传播时间。工具支持自定义窗口边界。

### 双运行统计对比（核心方法论）

这是本项目的**主要验证方法**。适用于无法回滚到"有抖动"状态的场景。

#### 问题本质

> 关键更新前系统有抖动，但系统已经修复——现在要**证明修复有效**，即"key 更新期间"和"正常运行时"的延迟不可区分。

#### 实验设计

```
Phase 1: 建立基线
  ┌──────────────────────┐
  │ Baseline Run × N 次  │ → 正常波动的统计边界（P95/P99 的置信区间）
  │ 无 key 更新事件      │
  └──────────────────────┘

Phase 2: 验证实验
  ┌──────────────────────────┐
  │ Experiment Run × N 次    │ → 期间触发 key 更新
  │ 每次运行触发一次 key 更新 │ → 得到"有事件"的延迟分布
  └──────────────────────────┘

Phase 3: 统计检验
  ┌────────────────────────────────────┐
  │ Baseline 分布 vs Experiment 分布   │
  │                                    │
  │ 1. KS 检验：整体分布是否相同？      │
  │ 2. P95/P99 置信区间是否重叠？      │
  │ 3. Δ 是否在"噪声阈值"以内？        │
  └────────────────────────────────────┘
```

#### 统计检验方法

| 检验 | 用途 | 判定标准 |
|---|---|---|
| **Kolmogorov-Smirnov 检验** | 判断两个分布是否相同（整体） | p > 0.05 → 无法拒绝"相同" |
| **Mann-Whitney U 检验** | 判断中位数是否偏移 | p > 0.05 → 无显著偏移 |
| **Levene 检验** | 判断方差是否变化（抖动是否增大） | p > 0.05 → 无显著变化 |
| **Cohen's d** | 效应量（均值差异 / 联合标准差） | \|d\| < 0.2 → 差异可忽略 |
| **P95 置信区间重叠** | 工程上的实用判断 | 区间重叠 → 不可区分 |

#### "证明不可区分"的方法论

标准的零假设显著性检验（NHST）只能说明"没检测到差异"，不能证明"没有差异"。为了更有力地证明修复有效，采取组合策略：

1. **等效性检验（TOST）**：设定一个"噪声阈值"ε（如 P95 相差 < 2ms），检验差异是否在 ε 以内
2. **贝叶斯估计**：计算 Baseline 和 Experiment 的 P95 后验分布，看重叠程度
3. **工程判定 + 可视化**：实际延迟差异若远小于业务容忍阈值，且分布高度重叠，即认为有效

#### 噪声阈值（ε）的确定

```
ε = max(
    Baseline 自身 P95 的 95% 置信区间宽度,  # 自然波动
    业务容忍阈值,                            # 业务要求
    1 ms                                    # 兜底
)
```

如果 Experiment 的 P95 在 Baseline P95 ± ε 范围内，判定为"不可区分"。

---

## Payload 格式

详细定义见 `PAYLOAD_SPEC.md`，此处总结：

```
 0                   1                   2                   3
 0 1 2 3 4 5 6 7 8 9 0 1 2 3 4 5 6 7 8 9 0 1 2 3 4 5 6 7 8 9 0 1
├────────────────────────────────────────────────────────────────┤
│                         timestamp_ns                          │
│                    monotonic_ns()，大端 int64                    │
├────────────────────────────────────────────────────────────────┤
│                         sequence_num                           │
│                    消息序号，大端 uint64                         │
├────────────────────────────────────────────────────────────────┤
│                       k6_realtime_ns                           │
│                  CLOCK_REALTIME，大端 int64 ns                    │
├─────────────────┬──────────────────────────────────────────────┤
│   payload_id    │                 padding                      │
│   大端 uint32   │          剩余填充字节 (0x00)                  │
├─────────────────┴──────────────────────────────────────────────┤
│                                                                 │
│                    ... 剩余填充至 message_size ...              │
│                                                                 │
└────────────────────────────────────────────────────────────────┘
```

- 固定头部：**28 字节**
- `timestamp_ns`：延迟计算的主时间源（Subscriber 也使用 `monotonic_ns()`）
- `k6_realtime_ns`：用于事后与事件日志对齐（realtime 时间戳）
- `payload_id`：随机值，用于检测消息重复/乱序

---

## 架构设计

### 模块依赖

```
┌──────────────┐     ┌──────────────────┐
│  config.yaml  │     │  PAYLOAD_SPEC.md │  ← k6 和 Subscriber 共同遵守
│  + CLI args   │     │  (28B 头部格式)   │
└──────┬───────┘     └──────────────────┘
       │
┌──────▼───────┐
│  config.py   │── 加载、校验、合并
└──────┬───────┘
       │
       │  ┌──────────────────────────────────────────┐
       │  │              mqtt_tester.py              │
       │  │                                          │
       │  │  ┌───────────────────────────────────┐   │
       ├──┼──│  Subscriber                       │   │
       │  │  │  - 解析 28B 头部                   │   │
       │  │  │  - 计算延迟                        │   │
       │  │  │  - 窗口标记 & 丢包/乱序检测         │   │
       │  │  └────────┬──────────────────────────┘   │
       │  └───────────┼──────────────────────────────┘
       │                               │
       │                      ┌────────▼─────────┐
│  │   metrics.py      │
       │  │   - compute_windows()
       │  │   - compare_runs()
       │  │   → WindowReport / RunComparison
       └──────┼───────────────────┘
                               │
                      ┌────────▼─────────┐
│   reporter.py     │
       │   terminal/csv    │
       │   json/md + 事件标注│
       └────────┬─────────┘
                │
       ┌────────▼─────────┐
       │   plotter.py      │
       │   窗口/对比图      │
       │   报告导出         │
       └──────────────────┘
```

### 并发模型

```
MainThread:  [加载配置] → [连接] → [测试循环] → [统计] → [输出]
                                    │
paho network loop (后台线程): Subscriber.on_message 回调
                                    │
                           只做: 解析时间戳 → 计算延迟 → 存储
                           不做: IO、打印、复杂计算
```

Mosquitto 与 Subscriber 同集群同 Namespace，延迟极低，`loop_start()` 的默认配置即可。

---

## 模块规格

### 1. `config.py` — 配置层

**数据类：**

```python
@dataclass
class MqttConfig:
    host: str = "mosquitto-svc"       # K8s service name（默认合理）
    port: int = 1883
    topic: str = "test/latency"
    qos: int = 1                      # 0|1|2
    client_id_prefix: str = "cm-"
    clean_session: bool = True
    connect_timeout: float = 10.0

@dataclass
class TestConfig:
    message_count: int = 1000         # 预期接收数（Publisher/k6 应发送 count + warmup）
    message_size: int = 128
    publish_interval: float = 0.01    # 0 = burst
    warmup_count: int = 10
    test_timeout: float = 120.0

@dataclass
class EventWindowConfig:
    """事件窗口模式：一次运行内，根据事件时间分割 Before / During / After。"""
    enabled: bool = True                  # 启用事件窗口分析
    before_duration: float = 30.0         # 事件前多少秒的数据作为 Before
    during_duration: float = 30.0         # 事件后多少秒的数据作为 During
    after_duration: float = 30.0          # 再往后多少秒作为 After
    event_trigger_time: float | None      # 可选：已知的事件触发时间戳（realtime sec）
    uncertainty_buffer_ms: float = 100.0  # 窗口边界两侧的缓冲区（ms），丢弃该区间数据避免事件触发的毛刺污染

@dataclass
class ComparisonConfig:
    """双运行对比模式：比较 Baseline 和 Experiment 两次独立运行。"""
    baseline_report: str = ""         # Baseline 的 JSON 报告路径
    experiment_report: str = ""        # Experiment（有事件）的 JSON 报告路径
    noise_threshold_ms: float = 0.0   # 噪声阈值，0=自动从 baseline 计算
    run_description: str = ""          # 本次实验描述

@dataclass
class OutputConfig:
    mode: str = "term"                 # term | csv | json | md
    csv_path: str = "results/latencies.csv"
    json_path: str = "results/report.json"
    md_path: str = "results/report.md"
    raw_data_path: str = "results/latencies.npy"
    verbose: bool = False

@dataclass
class Config:
    mqtt: MqttConfig
    test: TestConfig
    event_window: EventWindowConfig
    output: OutputConfig
```

**校验规则：**
- `port ∈ [1, 65535]`，`qos ∈ {0, 1, 2}`
- `message_size ≥ 28`（至少容纳头部）
- `message_size ≤ 262144`
- `warmup_count ≤ message_count / 2`
- `before/during/after_duration > 0`

**配置优先级：** CLI 参数 > 环境变量 > YAML > 默认值

### 2. `subscriber.py` — Subscriber

**职责：** 连接 Mosquitto，接收消息，提取时间戳，计算延迟，标记事件窗口。

```python
class Subscriber:
    def __init__(self, config: MqttConfig): ...
    def connect(self) -> None: ...

    def wait_for_count(self, n: int, timeout: float) -> int:
        """阻塞直到收到 n 条消息或超时。返回实际收到数。"""

    def set_event_marker(self) -> None:
        """
        标记"此刻发生了干扰事件"。
        之后计算窗口时，以此时间点为基准分割 Before/During/After。
        - 可以在测试运行时从外部线程调用（如 HTTP endpoint 触发）
        - 也可以从配置中指定 event_trigger_time
        """

    @property
    def all_records(self) -> list[LatencyRecord]:
        """
        返回所有记录，每条包含：
        - seq: int
        - latency_ns: float
        - receive_monotonic_ns: int（接收到时的 CLOCK_MONOTONIC，用于窗口分配）
        - receive_realtime_ns: int（接收到时的 CLOCK_REALTIME，用于事后日志对齐）
        - payload_id: int
        """
    def disconnect(self) -> None: ...

    def _on_message(self, client, userdata, msg) -> None:
        """
        回调（paho 网络线程）：
        1. msg.payload[0:8] → timestamp_ns (big-endian int64)
        2. msg.payload[8:16] → sequence_num
        3. msg.payload[16:24] → k6_realtime_ns
        4. msg.payload[24:28] → payload_id
        5. latency = time.monotonic_ns() - timestamp_ns
        6. 记录 receive_monotonic_ns（用于窗口分配）和 receive_realtime_ns（用于日志对齐）
        7. 检查 sequence_num 连续性（检测丢包和乱序）
        8. 存入 records 列表
        """
```

### 4. `metrics.py` — 统计分析

**核心新增：事件窗口分析**

```python
@dataclass
class WindowLatencyStats:
    window_name: str                     # "before" | "during" | "after"
    count: int
    min_ns: float
    max_ns: float
    avg_ns: float
    stddev_ns: float
    p50_ns: float
    p95_ns: float
    p99_ns: float
    p999_ns: float
    throughput: float
    loss_rate: float                     # 0.0~1.0，基于 sequence_num 间隙检测
    out_of_order_count: int              # 乱序消息数（seq 不递增）

@dataclass
class EventWindowReport:
    event_time_realtime_ns: int          # 事件触发时间
    before: WindowLatencyStats
    during: WindowLatencyStats
    after: WindowLatencyStats
    
    # 变化量（during - before）
    delta_p50_ns: float
    delta_p95_ns: float
    delta_p99_ns: float
    delta_avg_ns: float
    delta_stddev_ns: float

def compute_windows(
    records: list[LatencyRecord],
    event_time_monotonic_ns: int,
    before_duration_s: float,
    during_duration_s: float,
    after_duration_s: float,
    uncertainty_buffer_ms: float = 100.0,
    warmup_count: int = 0,
) -> EventWindowReport:
    """
    根据每条记录的 receive_monotonic_ns 与 event_time 的差值，
    将数据分配到 Before / During / After 三个窗口。
    
    uncertainty_buffer_ms: 事件时间点两侧各 buffer_ms 的数据被丢弃（标记为过渡区），
                          避免事件触发信号的毛刺污染窗口统计。
    
    窗口分配逻辑:
        t < event - before   → 丢弃（非窗口范围）
        before 窗口内        → "before"
        event ± buffer       → 丢弃（过渡区）
        进入 during 区间     → "during"
        during 结束 ± buffer → 丢弃（过渡区）
        进入 after 区间      → "after"
        t > 总范围           → 丢弃
    """
```

**兼容模式：** 当 `event_window.enabled = False` 时，退化为传统整体统计：

```python
@dataclass
class LatencyReport:
    count: int
    min_ns: float
    max_ns: float
    avg_ns: float
    stddev_ns: float
    p50_ns: float
    p95_ns: float
    p99_ns: float
    p999_ns: float
    throughput: float
    dropped: int

def compute(latencies, expected_count, warmup_count) -> LatencyReport: ...

### 4b. 双运行对比

```python
@dataclass
class RunComparison:
    # 来源
    baseline: LatencyReport
    experiment: LatencyReport
    
    # 统计检验
    ks_statistic: float                # KS 检验 D 值
    ks_p_value: float                  # H0: 两个分布相同
    mw_statistic: float                # Mann-Whitney U
    mw_p_value: float                  # H0: median 相同
    levene_statistic: float
    levene_p_value: float              # H0: 方差相同
    cohens_d: float                    # 效应量
    
    # 工程指标
    delta_p50_ms: float
    delta_p95_ms: float
    delta_p99_ms: float
    delta_avg_ms: float
    noise_threshold_ms: float          # 使用的阈值
    
    # 置信区间重叠（bootstrap）
    baseline_p95_ci: tuple[float, float]   # (lower, upper)
    experiment_p95_ci: tuple[float, float]
    p95_ci_overlap: bool                   # 是否重叠
    
    # 判定
    conclusion: str                    # "不可区分" | "有显著差异" | "数据不足"
    passed: bool                       # True = 验证通过

def compare_runs(
    baseline_report: LatencyReport,
    experiment_report: LatencyReport,
    noise_threshold_ms: float | None = None,
    n_bootstrap: int = 1000,
) -> RunComparison:
    """
    比较 Baseline 和 Experiment 两次独立运行的延迟分布。
    
    统计检验方法：
    - KS 检验（scipy.stats.ks_2samp）
    - Mann-Whitney U 检验（scipy.stats.mannwhitneyu）
    - Levene 检验（scipy.stats.levene）
    - Cohen's d
    - Bootstrap P95 置信区间
    
    判定逻辑：
    1. KS p > 0.05 → 整体分布无显著差异（+1 证据）
    2. 效应量 |d| < 0.2 → 差异在实际意义上很小（+1 证据）
    3. P95 置信区间重叠 → 尾部行为一致（+1 证据）
    4. ΔP95 < noise_threshold → 工程上可接受（+1 证据）
    
    全部 4 条满足 → 结论 "不可区分"（验证通过）
    满足 ≥2 条 → "有轻微差异，工程可接受"（有条件通过）
    满足 <2 条 → "有显著差异"（未通过）
    """
```
```

### 5. `reporter.py` — 输出

#### 终端输出（事件窗口模式）

```bash
═══════════════════════════════════════════════════════════════════
  MQTT End-to-End Latency — Event Window Analysis
═══════════════════════════════════════════════════════════════════
  Broker:        mosquitto-svc:1883
  Topic:         test/latency
  QoS:           1
  Payload:       128 B
─────────────────────────────────────────────────────────────────
  Sent:          3000   |   Received:  3000   |   Dropped: 0
─────────────────────────────────────────────────────────────────
  Event Time:    2026-06-11T10:30:00.000Z
─────────────────────────────────────────────────────────────────
                       Before          During          After
                       ────────        ────────        ────────
  Count               1,000           1,000           1,000
  Min (ms)              1.23            1.45            1.22
  P50 (ms)              2.45            4.67 ↑          2.44
  P95 (ms)              5.67           12.34 ↑          5.71
  P99 (ms)              8.90           25.67 ↑          9.12
  Max (ms)             15.67           45.67 ↑         16.01
  Avg (ms)              3.21            6.54 ↑          3.18
  Stddev (ms)           1.98            5.43 ↑          2.01
─────────────────────────────────────────────────────────────────
  ΔP95 (During - Before):  +6.67 ms  (+117.6%)
  ΔStddev:                  +3.45 ms
─────────────────────────────────────────────────────────────────
```

↑↓ 箭头表示相对于 Before 窗口的变化方向。

#### JSON 输出

```json
{
  "metadata": {
    "broker": "mosquitto-svc:1883",
    "topic": "test/latency",
    "qos": 1,
    "payload_size": 128,
    "date": "2026-06-11T10:30:00.000Z",
    "duration_sec": 1.176,
    "environment": {
      "git_commit": "a1b2c3d...",
      "python_version": "3.14.5",
      "platform": "Linux-6.8.0-x86_64",
      "hostname": "subscriber-pod-7f9c8"
    }
  },
  "summary": { "sent": 3000, "received": 3000, "dropped": 0 },
  "event_window": {
    "event_time": "2026-06-11T10:30:00.000Z",
    "before_duration_sec": 30,
    "during_duration_sec": 30,
    "after_duration_sec": 30,
    "windows": {
      "before": { "count": 1000, "p50_ms": 2.45, "p95_ms": 5.67, ... },
      "during": { "count": 1000, "p50_ms": 4.67, "p95_ms": 12.34, ... },
      "after":  { "count": 1000, "p50_ms": 2.44, "p95_ms": 5.71, ... }
    },
    "delta": {
      "during_vs_before": {
        "p50_ms": 2.22,
        "p95_ms": 6.67,
        "p99_ms": 16.77,
        "avg_ms": 3.33,
        "stddev_ms": 3.45
      }
    }
  }
}
```

#### CSV 格式

```csv
# 元数据行
# broker,topic,qos,payload_size,sent,received,event_time
# mosquitto-svc:1883,test/latency,1,128,3000,3000,2026-06-11T10:30:00.000Z
#
seq,latency_ns,receive_monotonic_ns,receive_realtime_ns,window,payload_id
0,1234567,900000000000,1800000123456000,before,4098
1,2456789,903000000000,1800000156789000,before,7712
...
1000,4678901,930000000000,1800000423456000,during,1234
1001,12345678,933000000000,1800000456789000,during,5678
...
2000,2445678,960000000000,1800000723456000,after,9012
```

每行标记所属窗口，方便下游用 pandas 做自定义分析。

#### Markdown 报告（`mode: md`）

生成可直接用于写报告的 `.md` 文件，嵌入数据表格和图表引用：

```markdown
# MQTT 延迟测试报告

## 测试信息
- Broker: `mosquitto-svc:1883`
- Topic: `test/latency`
- QoS: `1`, Payload: `128 B`
- 发送: 3000, 收到: 3000, 丢弃: 0

## 事件窗口分析

| 指标 | Before | During | After | Δ(D-B) |
|------|--------|--------|-------|--------|
| P50  | 2.45 ms | 4.67 ms | 2.44 ms | +2.22 ms |
| P95  | 5.67 ms | 12.34 ms | 5.71 ms | +6.67 ms |
| P99  | 8.90 ms | 25.67 ms | 9.12 ms | +16.77 ms |
| Avg  | 3.21 ms | 6.54 ms | 3.18 ms | +3.33 ms |
| Stddev | 1.98 ms | 5.43 ms | 2.01 ms | +3.45 ms |

## 图表

![时序图](timeseries.png)
![分布对比](distribution.png)
![百分位对比](percentile_bar.png)
```

#### 双运行对比输出（终端）

```
═══════════════════════════════════════════════════════════════════
  MQTT Latency — Baseline vs Experiment Comparison
═══════════════════════════════════════════════════════════════════
  Description:   验证 key 更新优化措施的有效性
─────────────────────────────────────────────────────────────────
                   Baseline        Experiment        Δ
                   ────────        ──────────      ──────
  Count            3,000            3,000
  P50 (ms)          2.45             2.48           +0.03
  P95 (ms)          5.67             5.72           +0.05
  P99 (ms)          8.90             9.12           +0.22
  Avg (ms)          3.21             3.25           +0.04
  Stddev (ms)       1.98             2.01           +0.03
─────────────────────────────────────────────────────────────────
  Statistical Tests:
    KS test:        D=0.023,  p=0.42  → 分布无显著差异 ✓
    Mann-Whitney:   U=...,   p=0.38  → 中位数无偏移 ✓
    Levene:         W=...,   p=0.55  → 方差无变化 ✓
    Cohen's d:      0.03             → 效应量可忽略 ✓
─────────────────────────────────────────────────────────────────
  P95 Confidence Intervals (95% bootstrap):
    Baseline:     (5.52, 5.81) ms
    Experiment:   (5.57, 5.88) ms
    Overlap:      Yes  ✓
─────────────────────────────────────────────────────────────────
  Noise Threshold:  1.00 ms (auto: baseline P95 CI width)
  ΔP95:             0.05 ms (within threshold ✓)
─────────────────────────────────────────────────────────────────
  ★ CONCLUSION: 不可区分 — 验证通过
     key 更新期间延迟分布与正常运行时无统计显著差异。
─────────────────────────────────────────────────────────────────
```

#### 双运行对比输出（JSON）

```json
{
  "comparison": {
    "description": "验证 key 更新优化措施的有效性",
    "noise_threshold_ms": 1.0,
    "passed": true,
    "conclusion": "不可区分 — 验证通过",
    "delta_ms": {
      "p50": 0.03, "p95": 0.05, "p99": 0.22, "avg": 0.04, "stddev": 0.03
    },
    "statistical_tests": {
      "ks": { "statistic": 0.023, "p_value": 0.42 },
      "mann_whitney": { "statistic": 0, "p_value": 0.38 },
      "levene": { "statistic": 0, "p_value": 0.55 },
      "cohens_d": 0.03
    },
    "p95_ci": {
      "baseline": [5.52, 5.81],
      "experiment": [5.57, 5.88],
      "overlap": true
    }
  }
}
```

### 6. `plotter.py` — 可视化分析（可选依赖）

**职责：** 消费 CSV/JSON 报告，生成发布级图表和 Markdown 报告。Subscriber 部署时不需要此模块，仅在开发/分析环境使用。

**入口（独立 CLI）：**

```
usage: mqtt-plot --input results/latencies.csv [--output-dir OUTPUT]
                 [--event TIME] [--style THEME] [--format png|svg]
```

**统一风格规则：**
- 配色：**Seaborn 默认配色**（`seaborn-v0_8-deep` 或 `muted`）
- 字体：Sans-serif，14pt 标题，10pt 轴标签
- 尺寸：默认 10 × 6 inch
- DPI：150（PNG）
- 格式：PNG（默认）/ SVG（`--format svg`）
- **窗口配色固定**：Before = 蓝色系, During = 红色系, After = 绿色系（所有图表一致）
- 标尺单位优先显示 ms（纳秒值在 tooltip 或副轴）

**输出文件：**

| 文件 | 说明 |
|---|---|
| `timeseries.png` | 延迟时序散点图，叠加事件窗口着色 |
| `distribution.png` | 三个窗口的分布叠加（直方图 + KDE） |
| `percentile_bar.png` | P50/P95/P99 分组柱状图 |
| `boxplot.png` | Before / During / After 箱线图 |
| `cdf.png` | 累积分布函数对比 |
| `delta_heatmap.png` | 各百分位的 Δ 变化热力图 |
| `report.md` | 整合上述图表和统计表格的 Markdown 报告 |

**双运行对比模式额外输出：**

| 文件 | 说明 |
|---|---|
| `comparison_distribution.png` | Baseline vs Experiment 分布叠加 |
| `comparison_ci.png` | P95 置信区间对比（带误差棒） |
| `comparison_qq.png` | Q-Q 图（两个分布的分位数对比） |
| `comparison_report.md` | 含统计检验结果的对比报告 |

**工具链：** `matplotlib` + `seaborn`（`uv sync --group analysis` 安装）

### 7. `mqtt_tester.py` — 主入口

**职责：** CLI 入口，编排测试流程。

#### CLI

```
usage: mqtt-tester [-h] [--config FILE] [--broker HOST] [--port PORT]
                   [--topic TOPIC] [--qos {0,1,2}] [--count N]
                   [--size BYTES] [--interval SEC] [--warmup N]
                   [--timeout SEC] [--output {term,csv,json,md}]
                   [--event-time TIMESTAMP]
                   [--compare BASELINE EXPERIMENT]
                   [--noise-threshold MS] [--verbose]

MQTT End-to-End Latency Tester

Modes:
  (default)        等待接收消息，测量延迟（单次运行模式）
  --event-time T   指定事件触发时间，做窗口分析（一次运行内对比）
  --compare A B    双运行对比模式：比较 Baseline.json 和 Experiment.json

Options:
  --config FILE         YAML 配置
  --broker HOST         MQTT broker 地址 (default: mosquitto-svc)
  --port PORT           MQTT 端口 (default: 1883)
  --topic TOPIC         测试主题 (default: test/latency)
  --qos {0,1,2}         QoS (default: 1)
  --count N             消息数量 (default: 1000)
  --size BYTES          Payload 大小 (default: 128)
  --interval SEC        发送间隔，0=burst (default: 0.01)
  --warmup N            预热丢弃数 (default: 10)
  --timeout SEC         测试超时 (default: 120)
  --output MODE         输出模式 term|csv|json|md (default: term)
  --event-time TS       事件触发时间，ISO8601 或 UNIX 纳秒
  --compare A B         比较两个 JSON 报告（Baseline vs Experiment）
  --noise-threshold MS  双运行对比的噪声阈值（ms）
  --verbose             逐条打印延迟
```

#### 主流程

```python
def main():
    args = parse_args()
    config = Config.load(args.config, args)

    if args.compare:
        run_comparison(args.compare[0], args.compare[1], args.noise_threshold)
    else:
        run_subscriber(config)

def run_subscriber(config):
    sub = Subscriber(config.mqtt)
    sub.connect()
    received = sub.wait_for_count(config.test.message_count, config.test.test_timeout)

    if config.event_window.enabled and config.event_window.event_trigger_time:
        report = compute_windows(
            sub.all_records,
            event_time_monotonic_ns=...,  # event_time 转为 monotonic
            before_duration_s=config.event_window.before_duration,
            during_duration_s=config.event_window.during_duration,
            after_duration_s=config.event_window.after_duration,
            uncertainty_buffer_ms=config.event_window.uncertainty_buffer_ms,
            warmup_count=config.test.warmup_count,
        )
    else:
        latencies = [r.latency_ns for r in sub.all_records]
        report = compute(latencies, config.test.message_count, config.test.warmup_count)

    reporter = create_reporter(config.output.mode)
    reporter.output(report, config.output)

def run_comparison(baseline_path, experiment_path, noise_threshold):
    baseline = load_report(baseline_path)
    experiment = load_report(experiment_path)
    comparison = compare_runs(baseline, experiment, noise_threshold)
    reporter = create_reporter("term")
    reporter.output_comparison(comparison)
```

---

## 配置 YAML 完整示例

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

event_window:
  enabled: true
  before_duration: 30.0
  during_duration: 30.0
  after_duration: 30.0
  # event_trigger_time: 2026-06-11T10:30:00.000Z  # 可选，也可通过 CLI 传入
  uncertainty_buffer_ms: 100.0

output:
  mode: term                   # term | csv | json | md
  csv_path: results/latencies.csv
  json_path: results/report.json
  md_path: results/report.md
  raw_data_path: results/latencies.npy
  verbose: false
```

---

## 典型测试场景

### 场景 1：本地开发测试

```bash
# 终端 1：启动本地 Mosquitto
docker compose up -d

# 终端 2：k6 直接通过 MQTT 发送测试消息
# （k6 脚本使用 PAYLOAD_SPEC.md 的 28 字节头部格式）
k6 run test.js --vus 1 --iterations 3000

# 终端 3：运行 Subscriber 接收并测量延迟
uv run mqtt-tester --count 3000 --output md
```

### 场景 2：双运行对比验证（key 更新优化验证 — 核心场景）

这是本项目设计的主要验证方法：

```bash
# Phase 1: 建立 Baseline（无事件）
# 跑 N 次，收集正常状态下的延迟分布
uv run mqtt-tester --count 3000 --output json -o results/baseline_run1.json
uv run mqtt-tester --count 3000 --output json -o results/baseline_run2.json
...

# Phase 2: Experiment（有事件）
# 部署好整条管线，触发 key 更新
uv run mqtt-tester --count 3000 --output json -o results/experiment_run1.json

# Phase 3: 对比验证
uv run mqtt-tester \
  --compare results/baseline_run1.json results/experiment_run1.json \
  --noise-threshold 1.0 \
  --output term

# 也可以先生成所有报告，再用 mqtt-plot 做可视化：
uv run mqtt-plot \
  --compare results/baseline_run1.json results/experiment_run1.json \
  --output-dir results/comparison/
```

### 场景 3：事件窗口分析（一次运行内对比）

适用于可回滚的测试环境，一次运行内观察 Before → During → After 的变化：

```bash
uv run mqtt-tester --count 3000 --event-time "2026-06-11T10:30:30.000Z"
```

### 场景 4：持续采集 + 事后分析

Subscriber 持续运行，输出带时间戳的 CSV，事后用 Python 脚本指定任意时间窗口做分析：

```bash
uv run mqtt-tester --output csv --verbose > raw_data.csv
# 事后：
# python analyze.py --input raw_data.csv --event "2026-06-11T10:30:30.000Z"
```

---

## 错误处理

| 场景 | 行为 | 退出码 |
|---|---|---|
| Broker 不可达 | 打印错误，退出 | 1 |
| 测试超时 | 用已收数据生成报告，退出 | 2 |
| 配置校验失败 | 打印具体字段错误 | 3 |
| Broker 拒绝连接 | 打印返回码含义 | 4 |
| 0 消息收到 | 打印警告，不生成统计 | 0 |

---

## 验证与验收

### 单元测试

| 测试 | 内容 |
|---|---|
| `test_payload_pack_unpack` | 编码和解码往返一致 |
| `test_metrics_basic` | 已知数据的百分位正确 |
| `test_metrics_warmup` | 预热丢弃逻辑 |
| `test_event_window_basic` | 基于时间戳的窗口分配正确 |
| `test_event_window_boundary` | 边界情况（消息恰好在窗口边界的归属） |
| `test_config_validation` | 非法配置拒绝 |
| `test_payload_size_validation` | 消息大小小于 28B 拒绝 |

### 集成测试

| 测试 | 内容 |
|---|---|
| `test_pub_sub_qos0/1/2` | Docker Mosquitto 上的完整链路 |
| `test_event_window_e2e` | 实际运行 + 事件标记 + 窗口分割 |
| `test_payload_format_compatibility` | Publisher 发出的消息可被 Subscriber 正确解析 |

### 验收标准

1. ✅ k6 向本地 Mosquitto 发送 100 条消息，同时 `uv run mqtt-tester --count 100` 输出正确报告
2. ✅ 事件窗口模式下，Before / During / After 三期数据分割正确
3. ✅ CSV 可被 `pandas.read_csv()` 直接加载
4. ✅ `message_size < 28` 时报配置错误，而非运行时崩溃

---

## 开发路线

| Phase | 产出 | 依赖 |
|---|---|---|
| **P1** | Subscriber + Publisher 核心 + 最小 CLI | 基础框架 |
| **P2** | 事件窗口分析 + Metrics | P1 |
| **P3** | Reporter 终端/CSV/JSON | P2 |
| **P4** | Plotter 可视化工具 + 分析脚本 | P3，`uv sync --group analysis` |
| **P5** | 配置系统 + Docker Compose | P1 |
| **P6** | 集成测试 | Docker |
| **Future** | 持续运行模式、多 topic、自动重连、Prometheus 导出 | — |

---

## 约束与非目标

- **非目标**：测量管线中每一跳的单独延迟（需要各组件暴露 instrument）
- **非目标**：替换 k6——k6 是流量发生器，本项目只做末端测量
- **非目标**：自动化触发 key 更新——trigger 由外部（人工或编排工具）完成
- **约束**：Subscriber 和 Mosquitto 同 K8s 集群，延迟低，连接稳定
- **约束**：测试时长分钟级，不需要长时间常驻运行的能力
- **约束**：无 TLS（同 namespace，网络隔离由 K8s 策略保障）
