#!/usr/bin/env python3
"""
Temporary MVP publisher.
Generates binary payload per PAYLOAD_SPEC and sends via mosquitto_pub.
Will be replaced by k6 + xk6-mqtt in production.
"""

import argparse
import random
import struct
import subprocess
import sys
import time

HEADER_FMT = "!qqqI"  # int64, uint64, int64, uint32 — all big-endian
HEADER_SIZE = struct.calcsize(HEADER_FMT)


def build_payload(seq: int, size: int) -> bytes:
    timestamp_ns = time.monotonic_ns()
    realtime_ns = time.time_ns()
    payload_id = random.getrandbits(32)
    header = struct.pack(HEADER_FMT, timestamp_ns, seq, realtime_ns, payload_id)
    padding = b"\x00" * (size - HEADER_SIZE)
    return header + padding


def main():
    parser = argparse.ArgumentParser(description="MVP MQTT publisher")
    parser.add_argument("--broker", default="localhost")
    parser.add_argument("--port", type=int, default=1883)
    parser.add_argument("--topic", default="test/latency")
    parser.add_argument("--count", type=int, default=10)
    parser.add_argument("--size", type=int, default=128)
    parser.add_argument("--interval", type=float, default=0.1,
                        help="Seconds between messages (0 = burst)")
    parser.add_argument("--qos", type=int, default=1, choices=[0, 1, 2])
    args = parser.parse_args()

    print(f"Publishing {args.count} messages ({args.size}B, QoS {args.qos}) "
          f"to {args.broker}:{args.port}/{args.topic}")

    for seq in range(args.count):
        payload = build_payload(seq, args.size)
        cmd = [
            "mosquitto_pub",
            "-h", args.broker,
            "-p", str(args.port),
            "-t", args.topic,
            "-q", str(args.qos),
            "-s",  # read from stdin as binary
        ]
        proc = subprocess.run(cmd, input=payload, capture_output=True)
        if proc.returncode != 0:
            print(f"Error at seq {seq}: {proc.stderr.decode()}", file=sys.stderr)
            sys.exit(1)

        if args.interval > 0:
            time.sleep(args.interval)

    print("Done.")


if __name__ == "__main__":
    main()
