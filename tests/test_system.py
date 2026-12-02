"""
Automated test suite for the IoT Fleet Connectivity Monitoring System.

Covers all five required scenarios:
1. Normal operation of all three devices (D1, D2, D3)
2. Device disconnection (OFFLINE)
3. Connected device stopping sensor transmission (MISSING_TELEMETRY)
4. Incorrect MQTT topic (TOPIC_MISMATCH)
5. Multiple faults occurring simultaneously, plus repeated fault/recovery cycles
6. CSV logging, configurable thresholds, and Flask API routes
"""

import csv
from pathlib import Path
import sys

import pytest

# Ensure project root is on sys.path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app import FleetSimulationEngine, create_app  # noqa: E402


@pytest.fixture()
def engine(tmp_path: Path) -> FleetSimulationEngine:
    """Create an isolated simulation engine writing CSVs to a temporary directory."""
    return FleetSimulationEngine(
        results_csv_path=tmp_path / "results.csv",
        fault_csv_path=tmp_path / "fault_logs.csv",
        heartbeat_timeout=3,
        telemetry_timeout=3,
        step_interval=0.2,
    )


def _device_map(state: dict) -> dict:
    return {d["device_id"]: d for d in state["devices"]}


def test_normal_operation_all_three_devices(engine: FleetSimulationEngine) -> None:
    """Scenario 1: All three devices D1, D2, D3 operate normally."""
    for _ in range(3):
        engine.step_once()

    state = engine.get_state()
    devices = _device_map(state)

    assert set(devices.keys()) == {"D1", "D2", "D3"}
    assert state["summary"]["total_devices"] == 3
    assert state["summary"]["online_devices"] == 3
    assert state["summary"]["offline_devices"] == 0
    assert state["summary"]["devices_with_faults"] == 0

    for d_id, dev in devices.items():
        assert dev["connection_status"] == "ONLINE"
        assert dev["telemetry_status"] == "OK"
        assert dev["topic_status"] == "VALID"
        assert dev["fault_status"] == "NORMAL"
        assert dev["temperature"] is not None
        assert dev["humidity"] is not None
        assert dev["mqtt_topic"] == f"fleet/devices/{d_id}/telemetry"


def test_device_disconnection(engine: FleetSimulationEngine) -> None:
    """Scenario 2: Disconnected device stops heartbeats and is marked OFFLINE after timeout."""
    engine.simulate_disconnection("D1")

    # Step up to timeout (3 steps)
    for _ in range(3):
        engine.step_once()

    state = engine.get_state()
    devices = _device_map(state)

    assert devices["D1"]["connection_status"] == "OFFLINE"
    assert "OFFLINE" in devices["D1"]["active_faults"]
    assert devices["D2"]["connection_status"] == "ONLINE"
    assert devices["D3"]["connection_status"] == "ONLINE"
    assert state["summary"]["online_devices"] == 2
    assert state["summary"]["offline_devices"] == 1
    assert any(f["device_id"] == "D1" and f["fault_type"] == "OFFLINE" for f in state["fault_logs"])


def test_connected_device_missing_telemetry(engine: FleetSimulationEngine) -> None:
    """Scenario 3: Connected device stops sensor readings -> ONLINE + MISSING_TELEMETRY."""
    engine.simulate_missing_telemetry("D2")

    for _ in range(3):
        engine.step_once()

    state = engine.get_state()
    devices = _device_map(state)

    # Connection status MUST stay ONLINE while telemetry is MISSING_TELEMETRY
    assert devices["D2"]["connection_status"] == "ONLINE"
    assert devices["D2"]["telemetry_status"] == "MISSING_TELEMETRY"
    assert devices["D2"]["fault_status"] == "MISSING_TELEMETRY"
    assert state["summary"]["online_devices"] == 3
    assert state["summary"]["offline_devices"] == 0
    assert state["summary"]["devices_with_faults"] == 1


def test_incorrect_mqtt_topic(engine: FleetSimulationEngine) -> None:
    """Scenario 4: Incorrect MQTT topic is flagged as TOPIC_MISMATCH."""
    engine.simulate_wrong_topic("D3")
    engine.step_once()

    state = engine.get_state()
    devices = _device_map(state)

    assert devices["D3"]["connection_status"] == "ONLINE"
    assert devices["D3"]["topic_status"] == "TOPIC_MISMATCH"
    assert devices["D3"]["mqtt_topic"] == "fleet/invalid/D3/telemetry"
    assert "TOPIC_MISMATCH" in devices["D3"]["active_faults"]


def test_simultaneous_faults_and_repeated_recovery(engine: FleetSimulationEngine) -> None:
    """Scenario 5: Multiple faults across devices and repeated fault/restore cycles."""
    # Trigger all 3 fault types simultaneously across D1, D2, D3
    engine.simulate_multi_fault()
    for _ in range(3):
        engine.step_once()

    state = engine.get_state()
    devices = _device_map(state)

    assert devices["D1"]["connection_status"] == "OFFLINE"
    assert devices["D2"]["connection_status"] == "ONLINE"
    assert devices["D2"]["telemetry_status"] == "MISSING_TELEMETRY"
    assert devices["D3"]["topic_status"] == "TOPIC_MISMATCH"
    assert state["summary"]["devices_with_faults"] == 3

    # Restore normal operation and advance 1 step
    engine.restore_normal("ALL")
    engine.step_once()
    recovered = _device_map(engine.get_state())
    for d_id in ("D1", "D2", "D3"):
        assert recovered[d_id]["connection_status"] == "ONLINE"
        assert recovered[d_id]["telemetry_status"] == "OK"
        assert recovered[d_id]["topic_status"] == "VALID"
        assert recovered[d_id]["fault_status"] == "NORMAL"

    # Repeat fault injection on same device (D2: missing telemetry + wrong topic at once)
    engine.simulate_missing_telemetry("D2")
    engine.simulate_wrong_topic("D2")
    for _ in range(3):
        engine.step_once()

    repeat_devices = _device_map(engine.get_state())
    assert repeat_devices["D2"]["connection_status"] == "ONLINE"
    assert set(repeat_devices["D2"]["active_faults"]) == {"MISSING_TELEMETRY", "TOPIC_MISMATCH"}


def test_configurable_thresholds_and_csv_storage(engine: FleetSimulationEngine) -> None:
    """Verify timeout threshold updates and CSV output structure."""
    engine.update_config(heartbeat_timeout=2, telemetry_timeout=2)
    engine.simulate_disconnection("D1")
    engine.step_once()
    assert _device_map(engine.get_state())["D1"]["connection_status"] == "ONLINE"

    engine.step_once()
    assert _device_map(engine.get_state())["D1"]["connection_status"] == "OFFLINE"

    csv_path = engine.monitor.results_csv_path
    assert csv_path.exists()
    with csv_path.open("r", encoding="utf-8") as f:
        rows = list(csv.reader(f))

    assert rows[0][0] == "timestamp"
    assert "fault_status" in rows[0]
    # 1 initial step + 2 stepped iterations = 3 steps * 3 devices = 9 data rows
    assert len(rows) == 10


def test_flask_api_endpoints(tmp_path: Path) -> None:
    """Verify Flask dashboard and all control/download API endpoints work end-to-end."""
    test_engine = FleetSimulationEngine(
        results_csv_path=tmp_path / "results.csv",
        fault_csv_path=tmp_path / "fault_logs.csv",
        heartbeat_timeout=2,
        telemetry_timeout=2,
        step_interval=0.2,
    )
    app = create_app(test_engine)
    client = app.test_client()

    # Dashboard HTML
    resp = client.get("/")
    assert resp.status_code == 200
    assert b"IoT Fleet Connectivity Monitoring System" in resp.data

    # Status API
    status_resp = client.get("/api/status")
    assert status_resp.status_code == 200
    assert status_resp.get_json()["summary"]["total_devices"] == 3

    # Start & Stop simulation
    assert client.post("/api/control/start").status_code == 200
    assert client.post("/api/control/stop").status_code == 200

    # Fault injection APIs + Step + Restore + Reset
    assert client.post("/api/control/fault/disconnect", json={"device_id": "D1"}).status_code == 200
    assert client.post("/api/control/fault/missing-telemetry", json={"device_id": "D2"}).status_code == 200
    assert client.post("/api/control/fault/wrong-topic", json={"device_id": "D3"}).status_code == 200
    assert client.post("/api/control/step").status_code == 200
    assert client.post("/api/control/step").status_code == 200

    fault_state = client.get("/api/status").get_json()
    assert fault_state["summary"]["devices_with_faults"] == 3

    assert client.post("/api/control/restore", json={"device_id": "ALL"}).status_code == 200
    assert client.post("/api/control/step").status_code == 200
    restored_state = client.get("/api/status").get_json()
    assert restored_state["summary"]["devices_with_faults"] == 0

    # Config API
    assert client.post("/api/config", json={"heartbeat_timeout": 5, "telemetry_timeout": 6}).status_code == 200
    cfg_state = client.get("/api/status").get_json()
    assert cfg_state["simulation"]["heartbeat_timeout"] == 5
    assert cfg_state["simulation"]["telemetry_timeout"] == 6

    # CSV downloads
    csv_resp = client.get("/api/download/results")
    assert csv_resp.status_code == 200
    assert "text/csv" in csv_resp.content_type

    fault_csv_resp = client.get("/api/download/faults")
    assert fault_csv_resp.status_code == 200

    # Reset API
    reset_resp = client.post("/api/control/reset")
    assert reset_resp.status_code == 200
    assert reset_resp.get_json()["state"]["simulation"]["step_count"] == 1
