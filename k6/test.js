// k6 MQTT latency test script
// Requires k6 built with xk6-mqtt extension:
//   xk6 build --with github.com/grafana/xk6-mqtt --output k6-mqtt
//
// Usage:
//   ./k6-mqtt run k6/test.js --vus 1 --iterations 100
//
// PAYLOAD_SPEC format: 28-byte header + padding
//   [0:8]  timestamp_ns   — int64 big-endian, monotonic_ns()
//   [8:16] sequence_num   — uint64 big-endian
//  [16:24] k6_realtime_ns — int64 big-endian, time_ns()
//  [24:28] payload_id     — uint32 big-endian, random
//  [28:]   padding        — zero-filled

import { Client } from "k6/x/mqtt";
import { check } from "k6";

const BROKER = __ENV.MQTT_BROKER || "mqtt://localhost:1883";
const TOPIC = __ENV.MQTT_TOPIC || "test/latency";
const QOS = parseInt(__ENV.MQTT_QOS || "1");
const MSG_SIZE = parseInt(__ENV.MSG_SIZE || "128");

export const options = {
  thresholds: {
    mqtt_publish_count: ["count > 0"],
  },
};

export default function () {
  const client = new Client({ client_id: `k6-mqtt-${__VU}-${__ITER}` });

  client.on("connect", () => {
    const payload = buildPayload(__ITER, MSG_SIZE);
    client.publish(TOPIC, payload, { qos: QOS });
    client.end();
  });

  client.on("error", (err) => {
    console.error("MQTT error:", err);
  });

  client.connect(BROKER);
}

function buildPayload(seq, size) {
  const buf = new ArrayBuffer(size);
  const dv = new DataView(buf);

  // timestamp_ns: time.monotonic_ns() equivalent
  dv.setBigInt64(0, BigInt(Date.now()) * 1_000_000n, false); // big-endian

  // sequence_num
  dv.setBigUint64(8, BigInt(seq), false);

  // k6_realtime_ns
  dv.setBigInt64(16, BigInt(Date.now()) * 1_000_000n, false);

  // payload_id: random uint32
  dv.setUint32(24, (Math.random() * 0xffffffff) >>> 0, false);

  // bytes 28+ are zero-filled (ArrayBuffer initializes to zero)
  return buf;
}