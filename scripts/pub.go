// MQTT test publisher — Go version
// Sends messages per PAYLOAD_SPEC format.
// Uses CLOCK_MONOTONIC via golang.org/x/sys to match Python's time.monotonic_ns().
//
// Usage: go run scripts/pub.go [flags]

package main

import (
	"encoding/binary"
	"flag"
	"fmt"
	"math/rand"
	"time"

	mqtt "github.com/eclipse/paho.mqtt.golang"
	"golang.org/x/sys/unix"
)

// monotonicNs returns a value comparable to Python's time.monotonic_ns().
// On macOS, Python uses CLOCK_UPTIME_RAW (excludes system sleep time).
const CLOCK_UPTIME_RAW = 8

func monotonicNs() int64 {
	var ts unix.Timespec
	unix.ClockGettime(CLOCK_UPTIME_RAW, &ts)
	return ts.Nano()
}

func main() {
	broker := flag.String("broker", "tcp://localhost:1883", "MQTT broker URL")
	topic := flag.String("topic", "test/latency", "MQTT topic")
	qos := flag.Int("qos", 1, "QoS 0/1/2")
	count := flag.Int("count", 10, "Number of messages")
	size := flag.Int("size", 128, "Payload size (bytes)")
	interval := flag.Float64("interval", 0.1, "Publish interval (seconds, 0=burst)")
	flag.Parse()

	opts := mqtt.NewClientOptions().AddBroker(*broker).
		SetClientID(fmt.Sprintf("pub-%d", time.Now().UnixNano())).
		SetCleanSession(true).
		SetConnectTimeout(5 * time.Second)

	client := mqtt.NewClient(opts)
	if token := client.Connect(); token.Wait() && token.Error() != nil {
		panic(token.Error())
	}
	defer client.Disconnect(250)

	fmt.Printf("Publishing %d messages (%dB, QoS %d) to %s/%s\n",
		*count, *size, *qos, *broker, *topic)

	for seq := 0; seq < *count; seq++ {
		payload := buildPayload(seq, *size)
		token := client.Publish(*topic, byte(*qos), false, payload)
		token.Wait()
		if token.Error() != nil {
			panic(token.Error())
		}
		if *interval > 0 {
			time.Sleep(time.Duration(*interval * float64(time.Second)))
		}
	}
	fmt.Println("Done.")
}

func buildPayload(seq int, size int) []byte {
	buf := make([]byte, size)
	tsNs := monotonicNs()
	realtimeNs := time.Now().UnixNano()
	payloadID := rand.Uint32()

	binary.BigEndian.PutUint64(buf[0:8], uint64(tsNs))
	binary.BigEndian.PutUint64(buf[8:16], uint64(seq))
	binary.BigEndian.PutUint64(buf[16:24], uint64(realtimeNs))
	binary.BigEndian.PutUint32(buf[24:28], payloadID)
	// buf[28:] is zero-filled
	return buf
}