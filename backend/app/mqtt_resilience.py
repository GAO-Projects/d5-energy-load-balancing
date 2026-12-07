import json
import threading
import time
from datetime import datetime, timezone
from typing import Callable, Optional

import paho.mqtt.client as mqtt


class ResilientMqttClient:
    """Wraps a paho-mqtt client with LWT status publishing and reconnect backoff."""

    def __init__(
        self,
        client_id: str,
        broker_host: str,
        broker_port: int = 1883,
        status_topic: str = "station/5/status/backend",
        on_message_cb: Optional[Callable[[str, bytes], None]] = None,
        subscribe_topics: Optional[list[tuple[str, int]]] = None,
        min_backoff_s: float = 1.0,
        max_backoff_s: float = 15.0,
    ) -> None:
        self.client_id = client_id
        self.broker_host = broker_host
        self.broker_port = broker_port
        self.status_topic = status_topic
        self.on_message_cb = on_message_cb
        self.subscribe_topics = subscribe_topics or []
        self.min_backoff_s = min_backoff_s
        self.max_backoff_s = max_backoff_s

        self._connected = threading.Event()
        self._stop_event = threading.Event()
        self._reconnect_attempts = 0
        self._last_error: Optional[str] = None

        self.client = mqtt.Client(
            callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
            client_id=client_id,
        )
        self.client.reconnect_delay_set(min_delay=int(min_backoff_s), max_delay=int(max_backoff_s))

        # Last Will and Testament published automatically by the broker on ungraceful disconnect
        lwt_payload = json.dumps({
            "client_id": self.client_id,
            "status": "offline_lwt",
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        })
        self.client.will_set(self.status_topic, payload=lwt_payload, qos=1, retain=True)

        self.client.on_connect = self._handle_connect
        self.client.on_disconnect = self._handle_disconnect
        self.client.on_message = self._handle_message

    def _handle_connect(self, client, userdata, flags, reason_code, properties=None) -> None:
        if getattr(reason_code, "is_failure", bool(reason_code)):
            self._last_error = f"Connect failed: {reason_code}"
            self._connected.clear()
            return

        self._connected.set()
        self._reconnect_attempts = 0
        self._last_error = None

        for topic, qos in self.subscribe_topics:
            client.subscribe(topic, qos=qos)

        online_payload = json.dumps({
            "client_id": self.client_id,
            "status": "online",
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        })
        client.publish(self.status_topic, payload=online_payload, qos=1, retain=True)

    def _handle_disconnect(self, client, userdata, disconnect_flags, reason_code, properties=None) -> None:
        self._connected.clear()
        if not self._stop_event.is_set():
            self._reconnect_attempts += 1
            self._last_error = f"Disconnected ({reason_code}), attempt #{self._reconnect_attempts}"

    def _handle_message(self, client, userdata, msg) -> None:
        if self.on_message_cb:
            self.on_message_cb(msg.topic, msg.payload)

    def start(self) -> None:
        """Connects with retry backoff and starts the background network loop."""
        self._stop_event.clear()
        backoff = self.min_backoff_s

        while not self._stop_event.is_set():
            try:
                self.client.connect(self.broker_host, self.broker_port, keepalive=30)
                self.client.loop_start()
                if self._connected.wait(timeout=5.0):
                    return
            except OSError as exc:
                self._last_error = str(exc)

            time.sleep(backoff)
            backoff = min(self.max_backoff_s, backoff * 1.5)

    def publish_json(self, topic: str, payload: dict, qos: int = 0, retain: bool = False) -> bool:
        if not self._connected.is_set():
            return False
        info = self.client.publish(topic, json.dumps(payload), qos=qos, retain=retain)
        return info.rc == mqtt.MQTT_ERR_SUCCESS

    def stop(self) -> None:
        """Publishes a clean offline status before stopping the network thread."""
        self._stop_event.set()
        if self._connected.is_set():
            offline_payload = json.dumps({
                "client_id": self.client_id,
                "status": "shutdown_clean",
                "timestamp_utc": datetime.now(timezone.utc).isoformat(),
            })
            self.client.publish(self.status_topic, payload=offline_payload, qos=1, retain=True)
            time.sleep(0.05)
        self.client.loop_stop()
        self.client.disconnect()
        self._connected.clear()

    @property
    def health(self) -> dict:
        return {
            "connected": self._connected.is_set(),
            "reconnect_attempts": self._reconnect_attempts,
            "last_error": self._last_error,
        }