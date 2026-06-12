# Payload 格式规范

k6 通过 MQTT 协议发送测试消息时，必须遵守此格式。Subscriber 端按此格式解析。

## 概述

每条 MQTT 消息的 Payload 由 **28 字节固定头部** + **填充字节**组成。

## 字节布局

```
 0                   1                   2                   3
 0 1 2 3 4 5 6 7 8 9 0 1 2 3 4 5 6 7 8 9 0 1 2 3 4 5 6 7 8 9 0 1
├────────────────────────────────────────────────────────────────┤
│                       0: timestamp_ns                          │
│                    int64，大端，monotonic_ns()                    │
├────────────────────────────────────────────────────────────────┤
│                       8: sequence_num                          │
│                     uint64，大端，从 0 递增                       │
├────────────────────────────────────────────────────────────────┤
│                     16: k6_realtime_ns                          │
│                  int64，大端，CLOCK_REALTIME (ns)                │
├─────────────────┬──────────────────────────────────────────────┤
│  24: payload_id │            28: padding                       │
│   uint32 大端    │      剩余填充字节 (全 0x00)                   │
├─────────────────┴──────────────────────────────────────────────┤
│                                                                 │
│                    ... 剩余填充至 message_size ...              │
│                                                                 │
└────────────────────────────────────────────────────────────────┘
```

## 字段说明

| 字段 | 偏移 | 大小 | 类型 | 说明 |
|---|---|---|---|---|
| `timestamp_ns` | 0 | 8 | `int64` 大端 | `time.monotonic_ns()`，用于延迟计算 |
| `sequence_num` | 8 | 8 | `uint64` 大端 | 从 0 递增，检测丢包和乱序 |
| `k6_realtime_ns` | 16 | 8 | `int64` 大端 | `time.time_ns()`，用于事件日志对齐 |
| `payload_id` | 24 | 4 | `uint32` 大端 | 随机值，检测重复 |
| `padding` | 28 | size-28 | `byte` | 填充至 `message_size`，全零 |

## 约束

- **最小 `message_size`：28 字节**（仅头部，无填充）
- **头部编码必须使用大端（network byte order）**
- `timestamp_ns` 和 `k6_realtime_ns` 必须同时写入（即使后者只用于日志对齐）

## Python 编码/解码（Subscriber 参考实现）

```python
import struct
import time
import random

HEADER_FORMAT = "!qqqI"   # 大端: int64, uint64, int64, uint32
HEADER_SIZE = struct.calcsize(HEADER_FORMAT)  # = 28

def encode_payload(seq: int, size: int) -> bytes:
    """编码一条消息 payload。"""
    timestamp_ns = time.monotonic_ns()
    realtime_ns = time.time_ns()
    payload_id = random.getrandbits(32)
    header = struct.pack(HEADER_FORMAT, timestamp_ns, seq, realtime_ns, payload_id)
    padding = b"\x00" * (size - HEADER_SIZE)
    return header + padding

def decode_payload(data: bytes) -> dict:
    """解码消息 payload。返回字段字典。"""
    ts_ns, seq, realtime_ns, pid = struct.unpack(HEADER_FORMAT, data[:HEADER_SIZE])
    return {
        "timestamp_ns": ts_ns,
        "sequence_num": seq,
        "k6_realtime_ns": realtime_ns,
        "payload_id": pid,
        "size": len(data),
    }
```

## 其他语言实现

### Go（k6 端，参考）

```go
import (
    "encoding/binary"
    "time"
    "math/rand"
)

type PayloadHeader struct {
    TimestampNS  int64
    SequenceNum  uint64
    RealtimeNS   int64
    PayloadID    uint32
}

const HeaderSize = 28

func EncodePayload(seq uint64, size int) []byte {
    hdr := PayloadHeader{
        TimestampNS: time.Now().UnixNano(),  // k6 使用 monotonic
        SequenceNum: seq,
        RealtimeNS:  time.Now().UnixNano(),
        PayloadID:   rand.Uint32(),
    }
    buf := make([]byte, size)
    binary.BigEndian.PutUint64(buf[0:8], uint64(hdr.TimestampNS))
    binary.BigEndian.PutUint64(buf[8:16], hdr.SequenceNum)
    binary.BigEndian.PutUint64(buf[16:24], uint64(hdr.RealtimeNS))
    binary.BigEndian.PutUint32(buf[24:28], hdr.PayloadID)
    // buf[28:] 默认为零值
    return buf
}

func DecodePayload(data []byte) PayloadHeader {
    return PayloadHeader{
        TimestampNS: int64(binary.BigEndian.Uint64(data[0:8])),
        SequenceNum: binary.BigEndian.Uint64(data[8:16]),
        RealtimeNS:  int64(binary.BigEndian.Uint64(data[16:24])),
        PayloadID:   binary.BigEndian.Uint32(data[24:28]),
    }
}
```

## 版本记录

| 版本 | 日期 | 变更 |
|---|---|---|
| 1.0 | 2026-06-11 | 初始定义 |

<!-- 如果后续 k6 团队需要修改格式，在此追加版本记录并更新本项目。 -->