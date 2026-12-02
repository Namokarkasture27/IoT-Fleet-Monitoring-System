"""
Flask Web Server and Simulation Coordinator for the IoT Fleet Connectivity Monitoring System.

Provides:
- Web dashboard route (/)
- REST API endpoints for real-time fleet status, simulation controls,
  fault injection, configurable thresholds, and CSV downloads.
"""

from __future__ import annotations

from collections import deque
from datetime import datetime, timezone
from pathlib import Path
import threading
import time
from typing import Any, Dict, List, Optional

from flask import Flask, jsonify, render_template, request, send_file

from device_simulator import DEVICE_PROFILES, SimulatedIoTDevice, SimulatedMQTTBroker
from monitoring import FleetMonitor


BASE_DIR = Path(__file__).resolve().parent
RESULTS_CSV_PATH = BASE_DIR / "results.csv"
FAULT_CSV_PATH = BASE_DIR / "fault_logs.csv"


class FleetSimulationEngine:
    """
    Thread-safe simulation engine combining the MQTT broker, three simulated
    IoT devices (D1, D2, D3), the FleetMonitor, and a fixed-step background loop.
    """

    def __init__(
        self,
        results_csv_path: Path = RESULTS_CSV_PATH,
        fault_csv_path: Path = FAULT_CSV_PATH,
        heartbeat_timeout: int = 4,
        telemetry_timeout: int = 4,
        step_interval: float = 1.0,
    ) -> None:
        self._lock = threading.RLock()
        self.step_interval = max(0.2, float(step_interval))
        self.step_count = 0
        self.running = False
        self._stop_event = threading.Event()
        self._worker_thread: Optional[threading.Thread] = None

        self.broker = SimulatedMQTTBroker(max_history=60)
        self.devices: Dict[str, SimulatedIoTDevice] = {
            d_id: SimulatedIoTDevice(profile) for d_id, profile in DEVICE_PROFILES.items()
        }
        self.monitor = FleetMonitor(
            results_csv_path=results_csv_path,
            fault_csv_path=fault_csv_path,
            heartbeat_timeout=heartbeat_timeout,
            telemetry_timeout=telemetry_timeout,
        )
        self.broker.subscribe("fleet/#", self.monitor.handle_broker_message)

        # Keep recent step summaries for live dashboard charts
        self.timeline_history: deque[Dict[str, Any]] = deque(maxlen=30)

        # Initialize with one healthy baseline step so dashboard has initial data
        self.step_once()

    def start(self) -> bool:
        """Start the fixed-time-step background simulation loop."""
        with self._lock:
            if self.running:
                return False
            self.running = True
            self._stop_event.clear()
            self._worker_thread = threading.Thread(target=self._run_loop, daemon=True)
            self._worker_thread.start()
            return True

    def stop(self) -> bool:
        """Stop the background simulation loop."""
        with self._lock:
            if not self.running:
                return False
            self.running = False
            self._stop_event.set()
        if self._worker_thread and self._worker_thread.is_alive():
            self._worker_thread.join(timeout=2.0)
        return True

    def _run_loop(self) -> None:
        """Background worker that advances the simulation by one fixed step per interval."""
        while not self._stop_event.is_set():
            time.sleep(self.step_interval)
            if self._stop_event.is_set():
                break
            self.step_once()

    def step_once(self) -> List[Dict[str, Any]]:
        """Advance simulation by one fixed time step and evaluate all monitors."""
        with self._lock:
            self.step_count += 1
            now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")

            for device in self.devices.values():
                device.publish_step(self.broker, self.step_count, timestamp_iso=now_iso)

            snapshots = self.monitor.evaluate_step(self.step_count, timestamp_iso=now_iso, record_csv=True)
            for snap in snapshots:
                snap["simulation_mode"] = self.devices[snap["device_id"]].get_simulation_mode()

            online_count = sum(1 for s in snapshots if s["connection_status"] == "ONLINE")
            offline_count = sum(1 for s in snapshots if s["connection_status"] == "OFFLINE")
            faulty_count = sum(1 for s in snapshots if s["fault_status"] != "NORMAL")

            self.timeline_history.append(
                {
                    "sim_step": self.step_count,
                    "timestamp": now_iso,
                    "online": online_count,
                    "offline": offline_count,
                    "faults": faulty_count,
                }
            )
            return snapshots

    def reset(self) -> None:
        """Stop simulation, reset all devices/monitors/CSVs, and run one baseline step."""
        self.stop()
        with self._lock:
            self.step_count = 0
            self.broker.clear_history()
            self.timeline_history.clear()
            for device in self.devices.values():
                device.reset()
            self.monitor.reset()
            self.step_once()

    def simulate_disconnection(self, device_id: str) -> None:
        """Stop heartbeats and telemetry for the specified device."""
        with self._lock:
            self._validate_device(device_id)
            self.devices[device_id].set_disconnected()

    def simulate_missing_telemetry(self, device_id: str) -> None:
        """Keep device connected (heartbeat active) but stop sensor telemetry."""
        with self._lock:
            self._validate_device(device_id)
            self.devices[device_id].set_missing_telemetry()

    def simulate_wrong_topic(self, device_id: str) -> None:
        """Configure device to publish on an unexpected MQTT topic."""
        with self._lock:
            self._validate_device(device_id)
            self.devices[device_id].set_incorrect_topic()

    def simulate_multi_fault(self) -> None:
        """Demonstrate multiple simultaneous faults across D1, D2, and D3."""
        with self._lock:
            self.devices["D1"].set_disconnected()
            self.devices["D2"].set_missing_telemetry()
            self.devices["D3"].set_incorrect_topic()

    def restore_normal(self, device_id: Optional[str] = None) -> None:
        """Restore normal operation for one device or the entire fleet."""
        with self._lock:
            if not device_id or device_id.upper() == "ALL":
                for device in self.devices.values():
                    device.restore_normal()
            else:
                self._validate_device(device_id)
                self.devices[device_id].restore_normal()

    def update_config(
        self,
        heartbeat_timeout: Optional[int] = None,
        telemetry_timeout: Optional[int] = None,
        step_interval: Optional[float] = None,
    ) -> None:
        """Update configurable monitoring thresholds and step interval."""
        with self._lock:
            hb = heartbeat_timeout if heartbeat_timeout is not None else self.monitor.heartbeat_monitor.timeout_steps
            tel = telemetry_timeout if telemetry_timeout is not None else self.monitor.telemetry_monitor.timeout_steps
            self.monitor.update_thresholds(int(hb), int(tel))
            if step_interval is not None:
                self.step_interval = max(0.2, min(10.0, float(step_interval)))

    def get_state(self) -> Dict[str, Any]:
        """Return a complete JSON-serializable snapshot of the fleet and monitoring state."""
        with self._lock:
            devices_list: List[Dict[str, Any]] = []
            for d_id in self.monitor.device_ids:
                snap = dict(self.monitor.latest_snapshots.get(d_id, {}))
                snap["simulation_mode"] = self.devices[d_id].get_simulation_mode()
                devices_list.append(snap)

            total_devices = len(devices_list)
            online_devices = sum(1 for d in devices_list if d.get("connection_status") == "ONLINE")
            offline_devices = sum(1 for d in devices_list if d.get("connection_status") == "OFFLINE")
            devices_with_faults = sum(1 for d in devices_list if d.get("fault_status", "NORMAL") != "NORMAL")

            fault_counts_by_type = {
                "OFFLINE": sum(1 for f in self.monitor.fault_logs if f["fault_type"] == "OFFLINE"),
                "MISSING_TELEMETRY": sum(1 for f in self.monitor.fault_logs if f["fault_type"] == "MISSING_TELEMETRY"),
                "TOPIC_MISMATCH": sum(1 for f in self.monitor.fault_logs if f["fault_type"] == "TOPIC_MISMATCH"),
            }

            active_fault_counts = {
                "NORMAL": sum(1 for d in devices_list if d.get("fault_status") == "NORMAL"),
                "OFFLINE": sum(1 for d in devices_list if "OFFLINE" in d.get("active_faults", [])),
                "MISSING_TELEMETRY": sum(1 for d in devices_list if "MISSING_TELEMETRY" in d.get("active_faults", [])),
                "TOPIC_MISMATCH": sum(1 for d in devices_list if "TOPIC_MISMATCH" in d.get("active_faults", [])),
            }

            return {
                "simulation": {
                    "running": self.running,
                    "step_count": self.step_count,
                    "step_interval": self.step_interval,
                    "heartbeat_timeout": self.monitor.heartbeat_monitor.timeout_steps,
                    "telemetry_timeout": self.monitor.telemetry_monitor.timeout_steps,
                },
                "summary": {
                    "total_devices": total_devices,
                    "online_devices": online_devices,
                    "offline_devices": offline_devices,
                    "devices_with_faults": devices_with_faults,
                    "active_fault_counts": active_fault_counts,
                    "historical_fault_counts": fault_counts_by_type,
                },
                "devices": devices_list,
                "fault_logs": self.monitor.fault_logs[:50],
                "recent_messages": self.broker.get_recent_messages(limit=12),
                "timeline": list(self.timeline_history),
            }

    def _validate_device(self, device_id: str) -> None:
        if device_id not in self.devices:
            raise ValueError(f"Unknown device_id '{device_id}'. Expected one of {list(self.devices.keys())}.")


def create_app(engine: Optional[FleetSimulationEngine] = None) -> Flask:
    """Create and configure the Flask application."""
    app = Flask(__name__)
    sim_engine = engine or FleetSimulationEngine()
    app.config["SIM_ENGINE"] = sim_engine

    @app.route("/")
    def index():
        return render_template("index.html")

    @app.route("/api/status", methods=["GET"])
    def api_status():
        return jsonify(sim_engine.get_state())

    @app.route("/api/control/start", methods=["POST"])
    def api_start():
        started = sim_engine.start()
        return jsonify({"ok": True, "started": started, "state": sim_engine.get_state()})

    @app.route("/api/control/stop", methods=["POST"])
    def api_stop():
        stopped = sim_engine.stop()
        return jsonify({"ok": True, "stopped": stopped, "state": sim_engine.get_state()})

    @app.route("/api/control/step", methods=["POST"])
    def api_step():
        sim_engine.step_once()
        return jsonify({"ok": True, "state": sim_engine.get_state()})

    @app.route("/api/control/reset", methods=["POST"])
    def api_reset():
        sim_engine.reset()
        return jsonify({"ok": True, "state": sim_engine.get_state()})

    @app.route("/api/control/fault/disconnect", methods=["POST"])
    def api_fault_disconnect():
        data = request.get_json(silent=True) or {}
        device_id = data.get("device_id", "D1")
        try:
            sim_engine.simulate_disconnection(device_id)
        except ValueError as exc:
            return jsonify({"ok": False, "error": str(exc)}), 400
        return jsonify({"ok": True, "message": f"Disconnection simulated for {device_id}", "state": sim_engine.get_state()})

    @app.route("/api/control/fault/missing-telemetry", methods=["POST"])
    def api_fault_missing_telemetry():
        data = request.get_json(silent=True) or {}
        device_id = data.get("device_id", "D2")
        try:
            sim_engine.simulate_missing_telemetry(device_id)
        except ValueError as exc:
            return jsonify({"ok": False, "error": str(exc)}), 400
        return jsonify({"ok": True, "message": f"Missing telemetry simulated for {device_id}", "state": sim_engine.get_state()})

    @app.route("/api/control/fault/wrong-topic", methods=["POST"])
    def api_fault_wrong_topic():
        data = request.get_json(silent=True) or {}
        device_id = data.get("device_id", "D3")
        try:
            sim_engine.simulate_wrong_topic(device_id)
        except ValueError as exc:
            return jsonify({"ok": False, "error": str(exc)}), 400
        return jsonify({"ok": True, "message": f"Incorrect MQTT topic simulated for {device_id}", "state": sim_engine.get_state()})

    @app.route("/api/control/fault/multi", methods=["POST"])
    def api_fault_multi():
        sim_engine.simulate_multi_fault()
        return jsonify(
            {
                "ok": True,
                "message": "Multi-fault scenario armed (D1: Disconnected, D2: Missing Telemetry, D3: Wrong Topic)",
                "state": sim_engine.get_state(),
            }
        )

    @app.route("/api/control/restore", methods=["POST"])
    def api_restore():
        data = request.get_json(silent=True) or {}
        device_id = data.get("device_id", "ALL")
        try:
            sim_engine.restore_normal(device_id)
        except ValueError as exc:
            return jsonify({"ok": False, "error": str(exc)}), 400
        return jsonify({"ok": True, "message": f"Normal operation restored for {device_id}", "state": sim_engine.get_state()})

    @app.route("/api/config", methods=["POST"])
    def api_config():
        data = request.get_json(silent=True) or {}
        try:
            sim_engine.update_config(
                heartbeat_timeout=data.get("heartbeat_timeout"),
                telemetry_timeout=data.get("telemetry_timeout"),
                step_interval=data.get("step_interval"),
            )
        except (TypeError, ValueError) as exc:
            return jsonify({"ok": False, "error": str(exc)}), 400
        return jsonify({"ok": True, "message": "Configuration updated", "state": sim_engine.get_state()})

    @app.route("/api/download/results", methods=["GET"])
    def api_download_results():
        path = sim_engine.monitor.results_csv_path
        if not path.exists():
            return jsonify({"ok": False, "error": "results.csv not found"}), 404
        return send_file(path, as_attachment=True, download_name="fleet_monitoring_results.csv", mimetype="text/csv")

    @app.route("/api/download/faults", methods=["GET"])
    def api_download_faults():
        path = sim_engine.monitor.fault_csv_path
        if not path.exists():
            return jsonify({"ok": False, "error": "fault_logs.csv not found"}), 404
        return send_file(path, as_attachment=True, download_name="fleet_fault_logs.csv", mimetype="text/csv")

    return app


app = create_app()


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=False)
