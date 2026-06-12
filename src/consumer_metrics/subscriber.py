"""
Subscriber — MVP version.

Connects to Mosquitto, receives messages, parses the 28-byte PAYLOAD_SPEC
header, calculates end-to-end latency, and prints results to stdout.
"""

import argparse
import struct
import sys
import time

import paho.mqtt.client as mqtt

HEADER_FMT = "!qqqI"  # int64, uint64, int64, uint32
HEADER_SIZE = struct.calcsize(HEADER_FMT)


class Subscriber:
    def __init__(self, host: str = "localhost", port: int = 1883,
                 topic: str = "test/latency", qos: int = 1, count: int = 10):
        self._host = host
        self._port = port
        self._topic = topic
        self._qos = qos
        self._expected = count
        self._received: list[dict] = []
        self._connected = False
        self._done = False

        self._client = mqtt.Client(
            callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
            client_id="",
            clean_session=True,
        )
        self._client.on_connect = self._on_connect
        self._client.on_message = self._on_message

    def _on_connect(self, _client, _userdata, _flags, rc, _properties=None):
        if rc == 0:
            self._connected = True
            print(f"[sub] Connected to {self._host}:{self._port}", file=sys.stderr)
            self._client.subscribe(self._topic, self._qos)
        else:
            print(f"[sub] Connection failed (rc={rc})", file=sys.stderr)
            sys.exit(1)

    def _on_message(self, _client, _userdata, msg):
        now_ns = time.monotonic_ns()
        now_realtime_ns = time.time_ns()

        data = msg.payload
        if len(data) < HEADER_SIZE:
            print(f"[sub] Short payload: {len(data)} < {HEADER_SIZE}", file=sys.stderr)
            return

        ts_ns, seq, k6_realtime_ns, payload_id = struct.unpack(
            HEADER_FMT, data[:HEADER_SIZE]
        )
        latency_ns = now_ns - ts_ns

        self._received.append({
            "seq": seq,
            "latency_ns": latency_ns,
            "receive_monotonic_ns": now_ns,
            "receive_realtime_ns": now_realtime_ns,
            "payload_id": payload_id,
        })

        print(".", end="", file=sys.stderr, flush=True)

        if len(self._received) >= self._expected:
            self._done = True
            self._client.disconnect()

    def run(self, timeout: float = 30.0) -> list[dict]:
        print(f"[sub] Subscribing to {self._topic} (QoS {self._qos}), "
              f"expecting {self._expected} messages ...",
              file=sys.stderr)

        self._client.connect(self._host, self._port, keepalive=60)
        self._client.loop_start()

        deadline = time.monotonic() + timeout
        while not self._done and time.monotonic() < deadline:
            time.sleep(0.01)

        self._client.loop_stop()
        return self._received


def print_report(records: list[dict]):
    if not records:
        print("\n[sub] No messages received.", file=sys.stderr)
        return

    print(f"\n\n[sub] Received {len(records)} messages.", file=sys.stderr)
    print(f"{'seq':>4}  {'latency_ms':>10}  {'latency_ns':>15}")
    print("-" * 35)
    for r in records:
        ms = r["latency_ns"] / 1_000_000
        print(f"{r['seq']:>4}  {ms:>10.3f}  {r['latency_ns']:>15}")

    latencies_ns = [r["latency_ns"] for r in records]
    min_ns = min(latencies_ns)
    max_ns = max(latencies_ns)
    avg_ns = sum(latencies_ns) / len(latencies_ns)
    print(file=sys.stderr)
    print(f"  Min: {min_ns/1_000_000:.3f} ms", file=sys.stderr)
    print(f"  Avg: {avg_ns/1_000_000:.3f} ms", file=sys.stderr)
    print(f"  Max: {max_ns/1_000_000:.3f} ms", file=sys.stderr)


def main():
    parser = argparse.ArgumentParser(description="MQTT subscriber (MVP)")
    parser.add_argument("--broker", default="localhost")
    parser.add_argument("--port", type=int, default=1883)
    parser.add_argument("--topic", default="test/latency")
    parser.add_argument("--qos", type=int, default=1, choices=[0, 1, 2])
    parser.add_argument("--count", type=int, default=10)
    parser.add_argument("--timeout", type=float, default=30.0)
    args = parser.parse_args()

    sub = Subscriber(
        host=args.broker, port=args.port,
        topic=args.topic, qos=args.qos, count=args.count,
    )
    records = sub.run(timeout=args.timeout)
    print_report(records)


if __name__ == "__main__":
    main()