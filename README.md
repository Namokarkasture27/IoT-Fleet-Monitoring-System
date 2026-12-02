# IoT-Based Fleet Connectivity Monitoring System

A beginner-friendly, full-stack Python & Flask web application that simulates an IoT device fleet (`D1`, `D2`, `D3`), exchanges JSON messages over an in-memory MQTT-style publish/subscribe broker, detects connectivity and telemetry faults through three independent monitoring modules, and presents live diagnostics on an interactive web dashboard.

---

## Features

- **Simulated IoT Fleet (`D1`, `D2`, `D3`)**:
  - Generates periodic JSON heartbeat messages and temperature/humidity sensor telemetry.
  - Publishes to an in-memory MQTT-style publish/subscribe broker (`SimulatedMQTTBroker`) with no external broker or cloud hardware required.
- **Three Independent Monitoring Modules**:
  - **Heartbeat Monitoring (`HeartbeatMonitor`)**: Tracks last heartbeat timestamps and marks timed-out devices as `OFFLINE`.
  - **Telemetry Monitoring (`TelemetryMonitor`)**: Tracks last sensor reading timestamps separately from connection status, marking connected devices that stop sending sensor data as `MISSING_TELEMETRY` without falsely marking them `OFFLINE`.
  - **MQTT Topic Validation (`TopicValidator`)**: Compares incoming message topics against expected topics for each device and flags mismatches as `TOPIC_MISMATCH`.
- **Interactive Light-Theme Web Dashboard**:
  - Summary cards (`Total Devices`, `Online Devices`, `Offline Devices`, `Devices with Faults`).
  - Live Device Monitoring Table with separate connection, telemetry, topic, and fault badges.
  - Real-time Canvas charts for status/fault distribution and fleet timeline.
  - Fault Monitoring Log with timestamps, severity badges, and descriptions.
  - Live Simulated MQTT JSON stream inspector.
  - Full Simulation Controls (`Start`, `Stop`, `Step`, `Reset`, configurable timeout thresholds, independent/simultaneous fault injection, and `Restore Normal Operation`).
- **CSV Persistence & Export**:
  - Automatically logs timestamped monitoring snapshots to `results.csv` and fault events to `fault_logs.csv`.
  - One-click CSV download directly from the dashboard.

---

## Technology Stack

- **Backend**: Python 3.10+, Flask
- **Frontend**: HTML5, CSS3, Vanilla JavaScript (HTML5 Canvas charts)
- **Messaging & Storage**: JSON (simulated MQTT pub/sub payloads), CSV (`results.csv`, `fault_logs.csv`)
- **Testing**: `pytest`

No AWS, paid cloud services, external MQTT brokers, physical hardware, or credentials are required.

---

## Project Structure

```text
iot-fleet-connectivity-monitor/
├── app.py                  # Flask server, REST API, and fixed-step simulation engine
├── device_simulator.py     # SimulatedMQTTBroker and SimulatedIoTDevice (D1, D2, D3)
├── monitoring.py           # HeartbeatMonitor, TelemetryMonitor, TopicValidator, FleetMonitor
├── templates/
│   └── index.html          # Responsive dashboard HTML template
├── static/
│   ├── style.css           # Clean light-theme UI styles
│   └── script.js           # Dashboard polling, button controls, and Canvas charts
├── tests/
│   └── test_system.py      # Automated tests for all 5 monitoring & fault scenarios
├── results.csv             # Timestamped monitoring snapshot output
├── prompt.txt              # Project specification summary
├── requirements.txt        # Python dependencies
├── .gitignore              # Git exclusions for venv, cache, and temporary files
└── README.md               # Documentation
```

---

## Installation Instructions

1. **Clone the repository**
   ```bash
   git clone <your-repository-url>
   cd iot-fleet-connectivity-monitor
   ```

2. **Create and activate a virtual environment**
   - **Windows (PowerShell)**:
     ```powershell
     python -m venv .venv
     .\.venv\Scripts\Activate.ps1
     ```
   - **macOS / Linux**:
     ```bash
     python3 -m venv .venv
     source .venv/bin/activate
     ```

3. **Install dependencies**
   ```bash
   pip install -r requirements.txt
   ```

---

## Run Commands

Start the Flask web server locally:

```bash
python app.py
```

Then open your browser and navigate to:

```text
http://127.0.0.1:5000
```

---

## Testing the Scenarios

### Automated Tests (`pytest`)
Run the automated test suite covering normal operation, disconnection, missing telemetry, incorrect MQTT topic, simultaneous multi-faults, repeated recovery, CSV logging, and Flask API endpoints:

```bash
pytest -v
```

### Interactive Dashboard Walkthrough
1. Click **Start Simulation** to run the fixed-step simulation loop (`1s` per step, default timeout `4s`).
2. **Normal Operation**: Observe `D1`, `D2`, and `D3` reporting `ONLINE`, valid temperature/humidity, valid MQTT topics, and `NORMAL` fault status.
3. **Device Disconnection**: Select `D1` and click **Simulate Device Disconnection**. After the heartbeat timeout elapses, `D1` transitions to `OFFLINE` and a critical fault is logged.
4. **Missing Telemetry (Connected Device)**: Select `D2` and click **Simulate Missing Telemetry**. `D2` remains `ONLINE` (heartbeats active) while telemetry status becomes `MISSING_TELEMETRY`.
5. **Incorrect MQTT Topic**: Select `D3` and click **Simulate Incorrect MQTT Topic**. `D3` publishes to `fleet/invalid/D3/telemetry` and is flagged `TOPIC_MISMATCH`.
6. **Multiple Simultaneous Faults**: Click **Simulate Multi-Fault** (or trigger faults on multiple devices in parallel) and observe all three fault types detected simultaneously.
7. **Restore & Repeat**: Click **Restore Normal Operation** to recover all devices, and repeat any scenario as needed. Click **Export CSV** to download `fleet_monitoring_results.csv`.

---

## Screenshots

<img width="1920" height="1080" alt="Screenshot (566)" src="https://github.com/user-attachments/assets/7d7a77d1-8fa0-4fa6-959f-ee3f441039ab" />
<img width="1920" height="1080" alt="Screenshot (568)" src="https://github.com/user-attachments/assets/da0dcad2-63a6-4c99-b97f-b260b9464862" />



- **Dashboard Overview & Normal Fleet Operation**: `![Dashboard Overview](docs/screenshots/dashboard-overview.png)`
- **Simultaneous Multi-Fault Detection**: `![Multi-Fault View](docs/screenshots/multi-fault.png)`
- **Charts & Fault Monitoring Log**: `![Charts and Fault Log](docs/screenshots/charts-faults.png)`

- ## Team Members
- Ananya Singh
- Rakshanda Karanje
- Kartik Suttraway 
