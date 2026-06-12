// k6 MQTT latency test script — workaround for xk6-mqtt nil pointer bug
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

  let published = false;

  client.on("connect", () => {
    // Small delay to let the connection fully establish
    setTimeout(() => {
      const buf = new ArrayBuffer(MSG_SIZE);
      const dv = new DataView(buf);
      const now = Date.now() * 1_000_000;
      dv.setBigInt64(0, BigInt(now), false);
      dv.setBigUint64(8, BigInt(seqCounter++), false);
      dv.setBigInt64(16, BigInt(now), false);
      dv.setUint32(24, (Math.random() * 0xffffffff) >>> 0, false);
      client.publish(TOPIC, buf, { qos: QOS });
      client.end();
      published = true;
    }, 100); // 100ms delay
  });

  client.on("error", (err) => {
    console.error("err:", JSON.stringify(err));
  });

  client.connect(BROKER);
}