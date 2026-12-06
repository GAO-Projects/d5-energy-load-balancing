import json
import math
import time
from datetime import datetime, timezone
import paho.mqtt.client as mqtt

BROKER_HOST = "localhost"
BROKER_PORT = 1883
TOPIC_PREFIX = "kbeacon/publish"

NODES = [
    ("AA:BB:CC:DD:EE:01", "node_5_ch1_essential", 3.4, 100),
    ("AA:BB:CC:DD:EE:02", "node_5_ch2_flexible", 3.1, 200),
    ("AA:BB:CC:DD:EE:03", "node_5_ch3_aux", 2.3, 300),
]


def main() -> None:
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    client.connect(BROKER_HOST, BROKER_PORT, keepalive=60)
    client.loop_start()

    seqs = {mac: start_seq for mac, _, _, start_seq in NODES}
    tick = 0

    print(f"Publishing 5 Hz D5 sensor payloads to {BROKER_HOST}:{BROKER_PORT}...")
    try:
        while True:
            t_start = time.monotonic()
            tick += 1
            # Simulate a periodic demand wave that occasionally crosses 8.0 W
            wave = 1.0 + 0.85 * math.sin(tick * 0.15)

            for mac, sensor_id, base_w, _ in NODES:
                seqs[mac] = (seqs[mac] + 1) & 0xFFFF
                power_w = round(max(0.1, base_w * wave), 4)
                payload = {
                    "mac": mac,
                    "sensor_id": sensor_id,
                    "seq": seqs[mac],
                    "unit": "W",
                    "power_w": power_w,
                    "device_time": datetime.now(timezone.utc).isoformat(),
                }
                client.publish(f"{TOPIC_PREFIX}/{sensor_id}", json.dumps(payload), qos=0)

            elapsed = time.monotonic() - t_start
            time.sleep(max(0.0, 0.2 - elapsed))
    except KeyboardInterrupt:
        print("\nStopping hardware simulator.")
    finally:
        client.loop_stop()
        client.disconnect()


if __name__ == "__main__":
    main()