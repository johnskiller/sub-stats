// k6 MQTT latency test script — workaround for xk6-mqtt nil pointer bug
//
// WORKAROUND NOTES:
// - Uses publishAsync (not publish) + Uint8Array (not ArrayBuffer) to avoid
//   the nil pointer crash in publishPrepare → handleError (client_publish.go:25)
// - Root cause: publishPrepare returns nil opts on errNotConnected, then
//   publish dereferences opts.Tags. publishAsync has no such crash path.
// - Uint8Array exports as []byte in goja/sobek, matching the type switch in
//   stringOrArrayBuffer(). ArrayBuffer does NOT match → "String or ArrayBuffer expected"
// - Verified: k6 v1.5.0 + xk6-mqtt v0.2.0, 1000 messages, 10 VUs, 0 crashes
import { Client } from "k6/x/mqtt";

const BROKER = __ENV.MQTT_BROKER || "mqtt://localhost:1883";
const TOPIC = __ENV.MQTT_TOPIC || "test/latency";
const QOS = parseInt(__ENV.MQTT_QOS || "1");
const MSG_SIZE = parseInt(__ENV.MSG_SIZE || "128");

let seqCounter = 0;

export default function () {
  const client = new Client({
    client_id: `k6-mqtt-${__VU}-${__ITER}`,
  });

  client.on("connect", async () => {
    const buf = new Uint8Array(MSG_SIZE);
    const dv = new DataView(buf.buffer);
    const now = Date.now() * 1_000_000;

    // PAYLOAD_SPEC: 28-byte big-endian header (!qqqI)
    // false = littleEndian=false → big-endian (correct for PAYLOAD_SPEC)
    dv.setBigInt64(0, BigInt(now), false);       // int64: client send time (wall-clock ns)
    dv.setBigUint64(8, BigInt(seqCounter++), false); // uint64: sequence counter
    dv.setBigInt64(16, BigInt(now), false);      // int64: timestamp (same for now)
    dv.setUint32(24, (Math.random() * 0xffffffff) >>> 0, false); // uint32: random/pid

    await client.publishAsync(TOPIC, buf, { qos: QOS });
    client.end();
  });

  client.on("error", (err) => {
    console.error("err:", JSON.stringify(err));
  });

  client.connect(BROKER);
}