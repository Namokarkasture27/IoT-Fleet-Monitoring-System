"""
IoT Device Simulator and In-Memory MQTT Pub/Sub Broker.

This module simulates three IoT fleet devices (D1, D2, D3) that publish
JSON-formatted heartbeat and sensor telemetry messages over a lightweight
in-memory MQTT-style publish/subscribe broker.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import random
from typing import Callable, Dict, List, Optional, Tuple


@dataclass(frozen=True)
class DeviceDefaults:
    """Baseline sensor profile and expected MQTT topics for a simulated device."""

    device_id: str
    base_temp: float
    base_humidity: float

    @property
    def expected_heartbeat_topic(self) -> str:
        return f"fleet/devices/{self.device_id}/heartbeat"

    @property
    def expected_telemetry_topic(self) -> str:
        return f"fleet/devices/{self.device_id}/telemetry"


# Exactly three simulated fleet devices as required by the specification.
DEVICE_PROFILES: Dict[str, DeviceDefaults] = {
    "D1": DeviceDefaults(device_id="D1", base_temp=22.5, base_humidity=48.0),
    "D2": DeviceDefaults(device_id="D2", base_temp=25.0, base_humidity=54.0),
    "D3": DeviceDefaults(device_id="D3", base_temp=27.5, base_humidity=60.0),
}


class SimulatedMQTTBroker:
    """
    Lightweight in-memory MQTT-style publish/subscribe broker.

    Supports topic prefix matching (e.g. 'fleet/#' or '#') and delivers
    JSON-encoded message strings to subscribed callbacks.
    """

    def __init__(self, max_history: int = 50) -> None:
        self._subscribers: List[Tuple[str, Callable[[str, str], None]]] = []
        self._message_history: deque[Dict[str, object]] = deque(maxlen=max_history)

    def subscribe(self, topic_filter: str, callback: Callable[[str, str], None]) -> None:
        """Register a callback for messages matching a topic filter."""
        self._subscribers.append((topic_filter, callback))

    def publish(self, topic: str, payload: Dict[str, object]) -> str:
        """
        Serialize payload as JSON and deliver it to matching subscribers.

        Returns the JSON string that was published.
        """
        payload_json = json.dumps(payload)
        self._message_history.appendleft(
            {
                "topic": topic,
                "payload": payload,
                "raw_json": payload_json,
            }
        )

        for topic_filter, callback in self._subscribers:
            if self._topic_matches(topic_filter, topic):
                callback(topic, payload_json)

        return payload_json

    def get_recent_messages(self, limit: int = 15) -> List[Dict[str, object]]:
        """Return the most recent published MQTT JSON messages."""
        return list(self._message_history)[:limit]

    def clear_history(self) -> None:
        """Clear stored message history."""
        self._message_history.clear()

    @staticmethod
    def _topic_matches(topic_filter: str, topic: str) -> bool:
        """Match MQTT-style wildcard '#' filters against an incoming topic."""
        if topic_filter == "#":
            return True
        if topic_filter.endswith("/#"):
            prefix = topic_filter[:-1]  # keep trailing '/'
            return topic.startswith(prefix)
        return topic_filter == topic


class SimulatedIoTDevice:
    """
    Represents a single simulated IoT fleet device (D1, D2, or D3).

    Generates periodic heartbeat messages and temperature/humidity telemetry
    readings in JSON format, and supports independent fault injection flags.
    """

    def __init__(self, profile: DeviceDefaults, rng: Optional[random.Random] = None) -> None:
        self.profile = profile
        self.device_id = profile.device_id
        self._rng = rng or random.Random()

        # Current sensor readings
        self.temperature: float = profile.base_temp
        self.humidity: float = profile.base_humidity

        # Fault simulation controls (independently toggleable)
        self.send_heartbeat: bool = True
        self.send_telemetry: bool = True
        self.use_wrong_topic: bool = False

    def reset(self) -> None:
        """Restore device sensors and fault flags to healthy defaults."""
        self.temperature = self.profile.base_temp
        self.humidity = self.profile.base_humidity
        self.send_heartbeat = True
        self.send_telemetry = True
        self.use_wrong_topic = False

    def set_disconnected(self) -> None:
        """Simulate full device disconnection (stops heartbeats and telemetry)."""
        self.send_heartbeat = False
        self.send_telemetry = False

    def set_missing_telemetry(self) -> None:
        """Simulate connected device that stops sending sensor readings."""
        self.send_heartbeat = True
        self.send_telemetry = False

    def set_incorrect_topic(self) -> None:
        """Simulate device publishing to an unexpected/incorrect MQTT topic."""
        self.use_wrong_topic = True

    def restore_normal(self) -> None:
        """Restore normal heartbeat, telemetry, and MQTT topic operation."""
        self.send_heartbeat = True
        self.send_telemetry = True
        self.use_wrong_topic = False

    def get_simulation_mode(self) -> str:
        """Return a human-readable summary of active simulation flags."""
        modes: List[str] = []
        if not self.send_heartbeat:
            modes.append("Disconnected")
        elif not self.send_telemetry:
            modes.append("Missing Telemetry")
        if self.use_wrong_topic:
            modes.append("Wrong MQTT Topic")
        return ", ".join(modes) if modes else "Normal"

    def _next_sensor_values(self) -> Tuple[float, float]:
        """Advance temperature and humidity with small realistic fluctuations."""
        temp_delta = self._rng.uniform(-0.4, 0.4)
        hum_delta = self._rng.uniform(-1.0, 1.0)

        # Gentle pull back toward baseline so values stay realistic over long runs
        temp_pull = (self.profile.base_temp - self.temperature) * 0.15
        hum_pull = (self.profile.base_humidity - self.humidity) * 0.15

        self.temperature = round(max(10.0, min(45.0, self.temperature + temp_delta + temp_pull)), 2)
        self.humidity = round(max(20.0, min(90.0, self.humidity + hum_delta + hum_pull)), 2)
        return self.temperature, self.humidity

    def _current_telemetry_topic(self) -> str:
        if self.use_wrong_topic:
            return f"fleet/invalid/{self.device_id}/telemetry"
        return self.profile.expected_telemetry_topic

    def _current_heartbeat_topic(self) -> str:
        # If telemetry is suppressed while testing wrong topic, apply wrong topic
        # to heartbeat so TOPIC_MISMATCH can still be observed simultaneously.
        if self.use_wrong_topic and not self.send_telemetry:
            return f"fleet/invalid/{self.device_id}/heartbeat"
        return self.profile.expected_heartbeat_topic

    def publish_step(self, broker: SimulatedMQTTBroker, step_number: int, timestamp_iso: Optional[str] = None) -> List[str]:
        """
        Execute one simulation time step for this device.

        Publishes heartbeat and/or telemetry JSON messages to the broker
        according to the device's current simulation flags.
        """
        ts = timestamp_iso or datetime.now(timezone.utc).isoformat(timespec="seconds")
        published_types: List[str] = []

        # 1. Publish heartbeat if connected
        if self.send_heartbeat:
            hb_topic = self._current_heartbeat_topic()
            hb_payload = {
                "device_id": self.device_id,
                "message_type": "heartbeat",
                "status": "alive",
                "topic": hb_topic,
                "sim_step": step_number,
                "timestamp": ts,
            }
            broker.publish(hb_topic, hb_payload)
            published_types.append("heartbeat")

        # 2. Publish sensor telemetry only if connected AND telemetry is enabled
        if self.send_heartbeat and self.send_telemetry:
            temp, hum = self._next_sensor_values()
            tel_topic = self._current_telemetry_topic()
            tel_payload = {
                "device_id": self.device_id,
                "message_type": "telemetry",
                "temperature": temp,
                "humidity": hum,
                "topic": tel_topic,
                "sim_step": step_number,
                "timestamp": ts,
            }
            broker.publish(tel_topic, tel_payload)
            published_types.append("telemetry")

        return published_types
