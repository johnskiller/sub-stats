"""
MQTT End-to-End Latency Tester — CLI entry point.
"""

import argparse
import sys


def main():
    parser = argparse.ArgumentParser(
        description="MQTT End-to-End Latency Tester (MVP)",
    )
    parser.add_argument("--broker", default="localhost", help="MQTT broker host")
    parser.add_argument("--port", type=int, default=1883, help="MQTT broker port")
    parser.add_argument("--topic", default="test/latency", help="Test topic")
    parser.add_argument("--qos", type=int, default=1, choices=[0, 1, 2],
                        help="QoS level")
    parser.add_argument("--count", type=int, default=10,
                        help="Number of messages to expect")
    parser.add_argument("--timeout", type=float, default=30.0,
                        help="Test timeout in seconds")
    parser.add_argument("--verbose", action="store_true", help="Verbose output")

    # Parse known args; forward rest to sub-modules if needed
    args, _ = parser.parse_known_args()

    # Delegate to subscriber
    from consumer_metrics.subscriber import Subscriber, print_report

    sub = Subscriber(
        host=args.broker, port=args.port,
        topic=args.topic, qos=args.qos, count=args.count,
    )
    records = sub.run(timeout=args.timeout)
    print_report(records)

    if not records:
        sys.exit(1)


if __name__ == "__main__":
    main()