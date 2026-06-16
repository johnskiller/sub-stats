"""
MQTT subscriber — receives messages, parses 28-byte PAYLOAD_SPEC header,
computes latency, and delegates to metrics + reporter.
"""

from __future__ import annotations

import argparse
import os
import struct
import sys
import time

import paho.mqtt.client as mqtt

from consumer_metrics.config import Config
from consumer_metrics.metrics import compute
from consumer_metrics.reporter import output

HEADER_FMT = "!qqqI"  # int64, uint64, int64, uint32
HEADER_SIZE = struct.calcsize(HEADER_FMT)


class Subscriber:
    def __init__(self, config: Config):
        mqtt_cfg = config.mqtt
        self._host = mqtt_cfg.host
        self._port = mqtt_cfg.port
        self._topic = mqtt_cfg.topic
        self._qos = mqtt_cfg.qos
        self._expected = config.test.message_count
        self._timeout = config.test.test_timeout

        self._received: list[dict] = []
        self._done = False
        # Auto-rebase offset: aligns publisher clock to subscriber monotonic clock.
        # On first message, computes offset = now_ns - ts_ns, then applies to all.
        # Supports both wall-clock (k6) and monotonic (pub.go) publishers.
        self._rebase_offset: int | None = None

        self._client = mqtt.Client(
            callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
            client_id="",
            clean_session=mqtt_cfg.clean_session,
        )
        self._client.on_connect = self._on_connect
        self._client.on_message = self._on_message

    def _on_connect(self, _client, _userdata, _flags, rc, _properties=None):
        if rc == 0:
            print(f"[sub] Connected to {self._host}:{self._port}", file=sys.stderr)
            self._client.subscribe(self._topic, self._qos)
        else:
            print(f"[sub] Connection failed (rc={rc})", file=sys.stderr)
            self._done = True

    def _on_message(self, _client, _userdata, msg):
        now_ns = time.monotonic_ns()
        now_realtime_ns = time.time_ns()
        data = msg.payload

        if len(data) < HEADER_SIZE:
            print(f"[sub] Short payload: {len(data)} < {HEADER_SIZE}", file=sys.stderr)
            return

        ts_ns, seq, k6_realtime_ns, payload_id = struct.unpack(HEADER_FMT, data[:HEADER_SIZE])

        # Auto-rebase: align publisher clock to subscriber monotonic clock.
        # This supports both wall-clock publishers (k6: Date.now()*1e6) and
        # monotonic publishers (pub.go: CLOCK_UPTIME_RAW) with a single offset.
        if self._rebase_offset is None:
            self._rebase_offset = now_ns - ts_ns
            print(
                f"[sub] Clock aligned: now_ns={now_ns} ts_ns={ts_ns} "
                f"offset={self._rebase_offset}",
                file=sys.stderr,
            )

        latency_ns = max(0, now_ns - (ts_ns + self._rebase_offset))  # clamp negative

        self._received.append(
            {
                "seq": seq,
                "latency_ns": latency_ns,
                "receive_monotonic_ns": now_ns,
                "receive_realtime_ns": now_realtime_ns,
                "payload_id": payload_id,
            }
        )

        # Progress indicator
        n = len(self._received)
        if n % 10 == 0 or n == self._expected:
            print(".", end="", file=sys.stderr, flush=True)

        if n >= self._expected:
            self._done = True
            self._client.disconnect()

    def run(self) -> list[dict]:
        print(
            f"[sub] Subscribing to {self._topic} (QoS {self._qos}), "
            f"expecting {self._expected} messages ...",
            file=sys.stderr,
        )

        try:
            self._client.connect(self._host, self._port, keepalive=60)
        except ConnectionRefusedError:
            print(
                f"[sub] ERROR: Connection refused — is the broker running at "
                f"{self._host}:{self._port}?",
                file=sys.stderr,
            )
            sys.exit(1)
        except OSError as e:
            print(
                f"[sub] ERROR: Could not connect to {self._host}:{self._port}: {e}",
                file=sys.stderr,
            )
            sys.exit(1)

        self._client.loop_start()

        deadline = time.monotonic() + self._timeout
        while not self._done and time.monotonic() < deadline:
            time.sleep(0.01)

        self._client.loop_stop()
        return self._received


def run_subscriber(config: Config, output_path: str | None = None) -> None:
    sub = Subscriber(config)
    records = sub.run()

    if not records:
        print("\n[sub] No messages received.", file=sys.stderr)
        sys.exit(1)

    print(file=sys.stderr)

    latencies_ns = [r["latency_ns"] for r in records]
    seqs = [r["seq"] for r in records]
    timestamps = [r["receive_monotonic_ns"] for r in records]

    stats = compute(
        latencies_ns,
        expected_count=config.test.message_count,
        warmup_count=config.test.warmup_count,
        seq_nums=seqs,
        timestamps_ns=timestamps,
    )

    metadata = {
        "broker": f"{config.mqtt.host}:{config.mqtt.port}",
        "topic": config.mqtt.topic,
        "qos": config.mqtt.qos,
        "payload_size": config.test.message_size,
        "sent": config.test.message_count,
    }

    # Raw latency samples after warmup discard — embedded into the JSON
    # report so the dual-run comparison can run scipy tests on them.
    raw_for_json = latencies_ns[config.test.warmup_count :] if latencies_ns else []

    # Save summary report
    output(
        stats,
        mode=config.output.mode,
        path=output_path,
        metadata=metadata,
        latencies_ns=raw_for_json,
    )

    # Save raw data CSV (for plotter)
    raw_path = "results/latencies.csv"
    os.makedirs("results", exist_ok=True)

    # Assign window labels if event_time is configured
    if config.event_window.enabled and (config.event_window.event_trigger_time is not None):
        # event_trigger_time is Unix realtime (seconds); convert to monotonic
        # by computing offset between clock sources
        realtime_now = time.time_ns()
        monotonic_now = time.monotonic_ns()
        # Convert event_time (realtime sec) to monotonic ns
        realtime_target = int(config.event_window.event_trigger_time * 1_000_000_000)
        offset_ns = monotonic_now - realtime_now
        t_event_ns = realtime_target + offset_ns

        buf_ns = config.event_window.uncertainty_buffer_ms * 1_000_000
        t_before_start = t_event_ns - config.event_window.before_duration * 1e9
        t_during_end = t_event_ns + config.event_window.during_duration * 1e9
        t_after_end = t_during_end + config.event_window.after_duration * 1e9

        for r in records:
            t = r["receive_monotonic_ns"]
            if t < t_event_ns - buf_ns and t >= t_before_start:
                r["window"] = "before"
            elif t > t_event_ns + buf_ns and t < t_during_end - buf_ns:
                r["window"] = "during"
            elif t > t_during_end + buf_ns and t < t_after_end:
                r["window"] = "after"
            else:
                r["window"] = "transition"
    else:
        for r in records:
            r["window"] = ""

    with open(raw_path, "w") as f:
        f.write("seq,latency_ns,receive_monotonic_ns,receive_realtime_ns,payload_id,window\n")
        for r in records:
            f.write(
                f"{r['seq']},{r['latency_ns']},{r['receive_monotonic_ns']},"
                f"{r['receive_realtime_ns']},{r['payload_id']},{r['window']}\n"
            )
    print(f"[sub] Raw data saved to {raw_path}", file=sys.stderr)


def main():
    """CLI entry for standalone subscriber (also called by mqtt-tester)."""
    parser = argparse.ArgumentParser(description="MQTT Subscriber")
    parser.add_argument("--broker")
    parser.add_argument("--port", type=int)
    parser.add_argument("--topic")
    parser.add_argument("--qos", type=int, choices=[0, 1, 2])
    parser.add_argument("--count", type=int)
    parser.add_argument("--size", type=int)
    parser.add_argument("--warmup", type=int)
    parser.add_argument("--timeout", type=float)
    parser.add_argument("--output", "-o", choices=["term", "csv", "json", "md"])
    parser.add_argument("--output-path")
    parser.add_argument("--event-time", type=float, help="Event trigger time (seconds)")
    parser.add_argument("--config")
    args = parser.parse_args()

    from consumer_metrics.config import load as load_config

    cli = {k: v for k, v in vars(args).items() if v is not None}
    cfg = load_config(cli.get("config"), cli)
    run_subscriber(cfg, output_path=args.output_path)


if __name__ == "__main__":
    main()
