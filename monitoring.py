"""
Fleet Monitoring and Fault Detection Modules.

Implements three independent monitoring modules as required:
1. HeartbeatMonitor  - Tracks heartbeat timestamps and marks timed-out devices OFFLINE.
2. TelemetryMonitor  - Tracks sensor reading timestamps and flags connected devices with
                       missing sensor readings as MISSING_TELEMETRY (without marking them OFFLINE).
3. TopicValidator    - Compares incoming MQTT topics against expected device topics and flags
                       mismatches as TOPIC_MISMATCH.

FleetMonitor coordinates these modules, records fault history, and persists results to CSV.
"""

from __future__ import annotations

import csv
from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from device_simulator import DEVICE_PROFILES


class HeartbeatMonitor:
    """
    Independent Module A: Heartbeat Monitoring.

    Tracks each device's last heartbeat timestamp/step and marks devices
    as OFFLINE once elapsed steps without a heartbeat reach timeout_steps.
    """

    def __init__(self, device_ids: List[str], timeout_steps: int = 4) -> None:
        self.device_ids = device_ids
        self.timeout_steps = max(1, int(timeout_steps))
        self.last_heartbeat_step: Dict[str, Optional[int]] = {d: None for d in device_ids}
        self.last_heartbeat_time: Dict[str, Optional[str]] = {d: None for d in device_ids}

    def reset(self) -> None:
        """Reset heartbeat tracking state for all devices."""
        for d in self.device_ids:
            self.last_heartbeat_step[d] = None
            self.last_heartbeat_time[d] = None

    def on_message(self, payload: Dict[str, Any]) -> None:
        """Process an incoming heartbeat message."""
        if payload.get("message_type") != "heartbeat":
            return
        device_id = str(payload.get("device_id", ""))
        if device_id in self.last_heartbeat_step:
            self.last_heartbeat_step[device_id] = int(payload.get("sim_step", 0))
            self.last_heartbeat_time[device_id] = str(payload.get("timestamp", ""))

    def evaluate(self, device_id: str, current_step: int) -> Dict[str, Any]:
        """Return connection status ('ONLINE' or 'OFFLINE') and elapsed steps."""
        last_step = self.last_heartbeat_step.get(device_id)
        if last_step is None:
            elapsed = current_step
            status = "OFFLINE" if current_step >= self.timeout_steps else "ONLINE"
        else:
            elapsed = max(0, current_step - last_step)
            status = "OFFLINE" if elapsed >= self.timeout_steps else "ONLINE"

        return {
            "connection_status": status,
            "last_heartbeat": self.last_heartbeat_time.get(device_id) or "Never",
            "steps_since_heartbeat": elapsed,
        }


class TelemetryMonitor:
    """
    Independent Module B: Telemetry Monitoring.

    Tracks each device's last sensor reading timestamp/step and detects when a
    connected device stops transmitting telemetry (MISSING_TELEMETRY).
    Connection status and telemetry status are intentionally kept separate.
    """

    def __init__(self, device_ids: List[str], timeout_steps: int = 4) -> None:
        self.device_ids = device_ids
        self.timeout_steps = max(1, int(timeout_steps))
        self.last_telemetry_step: Dict[str, Optional[int]] = {d: None for d in device_ids}
        self.last_telemetry_time: Dict[str, Optional[str]] = {d: None for d in device_ids}
        self.last_temperature: Dict[str, Optional[float]] = {d: None for d in device_ids}
        self.last_humidity: Dict[str, Optional[float]] = {d: None for d in device_ids}

    def reset(self) -> None:
        """Reset telemetry tracking state for all devices."""
        for d in self.device_ids:
            self.last_telemetry_step[d] = None
            self.last_telemetry_time[d] = None
            self.last_temperature[d] = None
            self.last_humidity[d] = None

    def on_message(self, payload: Dict[str, Any]) -> None:
        """Process an incoming telemetry message."""
        if payload.get("message_type") != "telemetry":
            return
        device_id = str(payload.get("device_id", ""))
        if device_id in self.last_telemetry_step:
            self.last_telemetry_step[device_id] = int(payload.get("sim_step", 0))
            self.last_telemetry_time[device_id] = str(payload.get("timestamp", ""))
            self.last_temperature[device_id] = payload.get("temperature")
            self.last_humidity[device_id] = payload.get("humidity")

    def evaluate(self, device_id: str, current_step: int, connection_status: str) -> Dict[str, Any]:
        """
        Evaluate telemetry health for a device.

        If the device remains ONLINE but has not sent sensor data within
        timeout_steps, telemetry_status is marked as 'MISSING_TELEMETRY'.
        """
        last_step = self.last_telemetry_step.get(device_id)
        if last_step is None:
            elapsed = current_step
        else:
            elapsed = max(0, current_step - last_step)

        timed_out = elapsed >= self.timeout_steps
        if timed_out and connection_status == "ONLINE":
            telemetry_status = "MISSING_TELEMETRY"
        elif timed_out and connection_status == "OFFLINE":
            telemetry_status = "STALE_OFFLINE"
        else:
            telemetry_status = "OK"

        return {
            "telemetry_status": telemetry_status,
            "last_telemetry": self.last_telemetry_time.get(device_id) or "Never",
            "steps_since_telemetry": elapsed,
            "temperature": self.last_temperature.get(device_id),
            "humidity": self.last_humidity.get(device_id),
        }


class TopicValidator:
    """
    Independent Module C: MQTT Topic Validation.

    Maintains expected MQTT topics for each device and flags incoming
    messages that arrive on unexpected topics as TOPIC_MISMATCH.
    """

    def __init__(self, expected_topics: Dict[str, Dict[str, str]]) -> None:
        self.expected_topics = expected_topics
        self.device_ids = list(expected_topics.keys())
        self.stream_topics: Dict[str, Dict[str, str]] = {
            d: {
                "heartbeat": expected_topics[d]["heartbeat"],
                "telemetry": expected_topics[d]["telemetry"],
            }
            for d in self.device_ids
        }
        self.stream_status: Dict[str, Dict[str, str]] = {
            d: {"heartbeat": "VALID", "telemetry": "VALID"} for d in self.device_ids
        }

    def reset(self) -> None:
        """Reset topic tracking back to expected defaults."""
        for d in self.device_ids:
            self.stream_topics[d] = {
                "heartbeat": self.expected_topics[d]["heartbeat"],
                "telemetry": self.expected_topics[d]["telemetry"],
            }
            self.stream_status[d] = {"heartbeat": "VALID", "telemetry": "VALID"}

    def on_message(self, topic: str, payload: Dict[str, Any]) -> None:
        """Validate the incoming MQTT topic against expected topic for device and message type."""
        device_id = str(payload.get("device_id", ""))
        msg_type = str(payload.get("message_type", "telemetry"))
        if device_id not in self.expected_topics or msg_type not in ("heartbeat", "telemetry"):
            return

        expected = self.expected_topics[device_id][msg_type]
        self.stream_topics[device_id][msg_type] = topic
        self.stream_status[device_id][msg_type] = "VALID" if topic == expected else "TOPIC_MISMATCH"

    def evaluate(self, device_id: str) -> Dict[str, Any]:
        """Return topic validation status and the relevant MQTT topic for display."""
        statuses = self.stream_status[device_id]
        topics = self.stream_topics[device_id]

        has_mismatch = "TOPIC_MISMATCH" in statuses.values()
        topic_status = "TOPIC_MISMATCH" if has_mismatch else "VALID"

        # Prefer showing the mismatched topic if any, otherwise show primary telemetry topic
        if statuses["telemetry"] == "TOPIC_MISMATCH":
            display_topic = topics["telemetry"]
        elif statuses["heartbeat"] == "TOPIC_MISMATCH":
            display_topic = topics["heartbeat"]
        else:
            display_topic = topics["telemetry"]

        return {
            "topic_status": topic_status,
            "mqtt_topic": display_topic,
            "expected_topic": self.expected_topics[device_id]["telemetry"],
        }


class FleetMonitor:
    """
    Coordinates the three independent monitoring modules, logs detected faults,
    and writes timestamped monitoring snapshots to CSV.
    """

    CSV_HEADERS = [
        "timestamp",
        "sim_step",
        "device_id",
        "connection_status",
        "telemetry_status",
        "topic_status",
        "temperature",
        "humidity",
        "last_heartbeat",
        "last_telemetry",
        "mqtt_topic",
        "fault_status",
    ]

    FAULT_CSV_HEADERS = [
        "fault_id",
        "timestamp",
        "sim_step",
        "device_id",
        "fault_type",
        "severity",
        "description",
    ]

    def __init__(
        self,
        results_csv_path: Path,
        fault_csv_path: Optional[Path] = None,
        heartbeat_timeout: int = 4,
        telemetry_timeout: int = 4,
    ) -> None:
        self.device_ids = list(DEVICE_PROFILES.keys())
        expected_topics = {
            d_id: {
                "heartbeat": profile.expected_heartbeat_topic,
                "telemetry": profile.expected_telemetry_topic,
            }
            for d_id, profile in DEVICE_PROFILES.items()
        }

        self.heartbeat_monitor = HeartbeatMonitor(self.device_ids, timeout_steps=heartbeat_timeout)
        self.telemetry_monitor = TelemetryMonitor(self.device_ids, timeout_steps=telemetry_timeout)
        self.topic_validator = TopicValidator(expected_topics)

        self.results_csv_path = Path(results_csv_path)
        self.fault_csv_path = Path(fault_csv_path) if fault_csv_path else self.results_csv_path.with_name("fault_logs.csv")

        self.fault_logs: List[Dict[str, Any]] = []
        self._active_faults_by_device: Dict[str, Set[str]] = {d: set() for d in self.device_ids}
        self._fault_counter = 0
        self.latest_snapshots: Dict[str, Dict[str, Any]] = {}

        self._init_csv_files()

    def _init_csv_files(self) -> None:
        """Create/reset CSV files with column headers."""
        self.results_csv_path.parent.mkdir(parents=True, exist_ok=True)
        with self.results_csv_path.open("w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(self.CSV_HEADERS)

        with self.fault_csv_path.open("w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(self.FAULT_CSV_HEADERS)

    def reset(self) -> None:
        """Reset all monitors, fault history, and CSV storage."""
        self.heartbeat_monitor.reset()
        self.telemetry_monitor.reset()
        self.topic_validator.reset()
        self.fault_logs.clear()
        self._active_faults_by_device = {d: set() for d in self.device_ids}
        self._fault_counter = 0
        self.latest_snapshots.clear()
        self._init_csv_files()

    def update_thresholds(self, heartbeat_timeout: int, telemetry_timeout: int) -> None:
        """Update configurable timeout thresholds (in simulation steps/seconds)."""
        self.heartbeat_monitor.timeout_steps = max(1, int(heartbeat_timeout))
        self.telemetry_monitor.timeout_steps = max(1, int(telemetry_timeout))

    def handle_broker_message(self, topic: str, payload_json: str) -> None:
        """Subscriber callback invoked by SimulatedMQTTBroker for every JSON message."""
        payload = json.loads(payload_json)
        self.heartbeat_monitor.on_message(payload)
        self.telemetry_monitor.on_message(payload)
        self.topic_validator.on_message(topic, payload)

    def evaluate_step(self, current_step: int, timestamp_iso: Optional[str] = None, record_csv: bool = True) -> List[Dict[str, Any]]:
        """
        Evaluate all three monitoring modules for every device at current_step.

        Returns a list of device status dictionaries and optionally appends to results.csv.
        """
        ts = timestamp_iso or datetime.now(timezone.utc).isoformat(timespec="seconds")
        snapshots: List[Dict[str, Any]] = []

        for device_id in self.device_ids:
            hb_eval = self.heartbeat_monitor.evaluate(device_id, current_step)
            conn_status = hb_eval["connection_status"]

            tel_eval = self.telemetry_monitor.evaluate(device_id, current_step, conn_status)
            topic_eval = self.topic_validator.evaluate(device_id)

            active_faults: List[str] = []
            if conn_status == "OFFLINE":
                active_faults.append("OFFLINE")
            if tel_eval["telemetry_status"] == "MISSING_TELEMETRY":
                active_faults.append("MISSING_TELEMETRY")
            if topic_eval["topic_status"] == "TOPIC_MISMATCH":
                active_faults.append("TOPIC_MISMATCH")

            fault_status = ", ".join(active_faults) if active_faults else "NORMAL"

            snapshot = {
                "timestamp": ts,
                "sim_step": current_step,
                "device_id": device_id,
                "connection_status": conn_status,
                "telemetry_status": tel_eval["telemetry_status"],
                "topic_status": topic_eval["topic_status"],
                "temperature": tel_eval["temperature"],
                "humidity": tel_eval["humidity"],
                "last_heartbeat": hb_eval["last_heartbeat"],
                "last_telemetry": tel_eval["last_telemetry"],
                "steps_since_heartbeat": hb_eval["steps_since_heartbeat"],
                "steps_since_telemetry": tel_eval["steps_since_telemetry"],
                "mqtt_topic": topic_eval["mqtt_topic"],
                "expected_topic": topic_eval["expected_topic"],
                "active_faults": active_faults,
                "fault_status": fault_status,
            }
            snapshots.append(snapshot)
            self.latest_snapshots[device_id] = snapshot

            # Record newly raised faults
            self._record_fault_transitions(device_id, set(active_faults), current_step, ts, snapshot)

        if record_csv:
            self._append_results_csv(snapshots)

        return snapshots

    def _record_fault_transitions(
        self,
        device_id: str,
        current_faults: Set[str],
        current_step: int,
        timestamp_iso: str,
        snapshot: Dict[str, Any],
    ) -> None:
        """Log new fault occurrences whenever a device enters a fault state."""
        previous_faults = self._active_faults_by_device[device_id]
        newly_detected = current_faults - previous_faults

        for fault_type in sorted(newly_detected):
            self._fault_counter += 1
            severity, description = self._describe_fault(device_id, fault_type, snapshot)
            entry = {
                "fault_id": self._fault_counter,
                "timestamp": timestamp_iso,
                "sim_step": current_step,
                "device_id": device_id,
                "fault_type": fault_type,
                "severity": severity,
                "description": description,
            }
            self.fault_logs.insert(0, entry)
            self._append_fault_csv(entry)

        self._active_faults_by_device[device_id] = current_faults

    def _describe_fault(self, device_id: str, fault_type: str, snapshot: Dict[str, Any]) -> tuple[str, str]:
        """Build a clear human-readable description and severity for each fault type."""
        if fault_type == "OFFLINE":
            return (
                "CRITICAL",
                f"Device {device_id} missed heartbeats for {snapshot['steps_since_heartbeat']}s "
                f"(threshold: {self.heartbeat_monitor.timeout_steps}s) and is marked OFFLINE.",
            )
        if fault_type == "MISSING_TELEMETRY":
            return (
                "WARNING",
                f"Device {device_id} is ONLINE (heartbeat active) but stopped sending sensor readings "
                f"for {snapshot['steps_since_telemetry']}s (threshold: {self.telemetry_monitor.timeout_steps}s).",
            )
        if fault_type == "TOPIC_MISMATCH":
            return (
                "ERROR",
                f"Device {device_id} published to unexpected MQTT topic '{snapshot['mqtt_topic']}' "
                f"(expected '{snapshot['expected_topic']}').",
            )
        return ("INFO", f"Device {device_id} reported fault: {fault_type}.")

    def _append_results_csv(self, snapshots: List[Dict[str, Any]]) -> None:
        """Append step snapshots to results.csv."""
        with self.results_csv_path.open("a", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            for s in snapshots:
                writer.writerow(
                    [
                        s["timestamp"],
                        s["sim_step"],
                        s["device_id"],
                        s["connection_status"],
                        s["telemetry_status"],
                        s["topic_status"],
                        s["temperature"] if s["temperature"] is not None else "",
                        s["humidity"] if s["humidity"] is not None else "",
                        s["last_heartbeat"],
                        s["last_telemetry"],
                        s["mqtt_topic"],
                        s["fault_status"],
                    ]
                )

    def _append_fault_csv(self, entry: Dict[str, Any]) -> None:
        """Append a newly detected fault event to fault_logs.csv."""
        with self.fault_csv_path.open("a", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(
                [
                    entry["fault_id"],
                    entry["timestamp"],
                    entry["sim_step"],
                    entry["device_id"],
                    entry["fault_type"],
                    entry["severity"],
                    entry["description"],
                ]
            )
