import argparse
import json
import math
import os
import time
import urllib.error
import urllib.request

try:
    import paho.mqtt.client as mqtt  # type: ignore
except ImportError:
    mqtt = None


def post_sample(api_base: str, ch1_w: float, ch2_w: float, ch3_w: float, hw_limit: bool = False) -> None:
    url = f"{api_base.rstrip('/')}/api/telemetry/ingest"
    body = json.dumps(
        {
            "ch1_w": round(ch1_w, 3),
            "ch2_w": round(ch2_w, 3),
            "ch3_w": round(ch3_w, 3),
            "hardware_limit_tripped": hw_limit,
        }
    ).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=2.0) as resp:
            resp.read()
    except urllib.error.URLError as exc:
        print(f"[sim] HTTP ingest skipped/retry: {exc}")


def run_simulator(
    api_base: str = "http://localhost:8000",
    mqtt_host: str = "localhost",
    mqtt_port: int = 1883,
    hz: float = 5.0,
    scenario: str = "balanced",
) -> None:
    mqtt_client = None
    if mqtt is not None:
        try:
            mqtt_client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
            mqtt_client.connect(mqtt_host, mqtt_port, keepalive=30)
            mqtt_client.loop_start()
            print(f"[sim] Connected to MQTT broker at {mqtt_host}:{mqtt_port}")
        except Exception as exc:
            print(f"[sim] MQTT broker unavailable ({exc}), streaming via HTTP ingest -> {api_base}")
            mqtt_client = None
    else:
        print(f"[sim] paho-mqtt not installed, streaming via HTTP ingest -> {api_base}")

    interval = 1.0 / max(0.5, hz)
    tick = 0
    print(f"[sim] Starting D5 simulator (scenario={scenario}, rate={hz} Hz). Press Ctrl+C to stop.")

    try:
        while True:
            t = tick * interval
            wave = 0.5 * (1.0 + math.sin(2.0 * math.pi * 0.08 * t))

            # Priority 1: Ch 1 Essential Fan (~4.5W nominal)
            ch1_w = 4.5
            # Priority 2: Ch 2 Flexible Fan (~2.0W - 4.5W)
            ch2_w = 2.0 + 2.5 * wave
            # Priority 3: Ch 3 LED Strip (~1.5W - 6.0W)
            ch3_w = 1.5 + 4.5 * (1.0 - wave)
            hw_limit = False

            if scenario == "overload":
                ch2_w = 4.5
                ch3_w = 6.0 + 2.0 * wave
            elif scenario == "low_duty_edge":
                ch2_w = 0.8 + 0.5 * wave  # tests <25% duty exclusion
                ch3_w = 4.0
            elif scenario == "hw_limit":
                hw_limit = True

            payload = {
                "timestamp_unix": round(time.time(), 3),
                "scenario": scenario,
                "nodes": {
                    "node_5_ch1_essential": round(ch1_w, 3),
                    "node_5_ch2_flexible": round(ch2_w, 3),
                    "node_5_ch3_aux": round(ch3_w, 3),
                },
                "total_watts": round(ch1_w + ch2_w + ch3_w, 3),
                "hardware_limit_tripped": hw_limit,
            }

            if mqtt_client is not None:
                mqtt_client.publish("d5/station_5/telemetry", json.dumps(payload), qos=0)

            post_sample(api_base=api_base, ch1_w=ch1_w, ch2_w=ch2_w, ch3_w=ch3_w, hw_limit=hw_limit)

            if tick % int(max(1, round(hz * 2))) == 0:
                print(
                    f"[sim t={t:5.1f}s] P1={ch1_w:.2f}W  P2={ch2_w:.2f}W  P3={ch3_w:.2f}W  "
                    f"Total={ch1_w + ch2_w + ch3_w:.2f}W"
                )

            tick += 1
            time.sleep(interval)
    except KeyboardInterrupt:
        print("\n[sim] Stopped by user.")
    finally:
        if mqtt_client is not None:
            mqtt_client.loop_stop()
            mqtt_client.disconnect()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="D5 Energy Load Balancing Hardware Simulator")
    parser.add_argument("--api-base", default=os.getenv("D5_API_BASE", "http://localhost:8000"))
    parser.add_argument("--mqtt-host", default=os.getenv("MQTT_HOST", "localhost"))
    parser.add_argument("--mqtt-port", type=int, default=int(os.getenv("MQTT_PORT", "1883")))
    parser.add_argument("--hz", type=float, default=5.0)
    parser.add_argument(
        "--scenario",
        choices=["balanced", "overload", "low_duty_edge", "hw_limit"],
        default="balanced",
    )
    args = parser.parse_args()
    run_simulator(
        api_base=args.api_base,
        mqtt_host=args.mqtt_host,
        mqtt_port=args.mqtt_port,
        hz=args.hz,
        scenario=args.scenario,
    )