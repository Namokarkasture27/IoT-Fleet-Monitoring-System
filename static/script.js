/**
 * Frontend controller for the IoT Fleet Connectivity Monitoring System.
 * Handles API communication, automatic polling while simulation runs,
 * interactive fault-injection controls, and Canvas chart rendering.
 */

let pollTimer = null;
let latestState = null;

const elements = {
  simStatusDot: document.getElementById("sim-status-dot"),
  simStatusText: document.getElementById("sim-status-text"),
  simStepCount: document.getElementById("sim-step-count"),
  toastBanner: document.getElementById("toast-banner"),

  cardTotal: document.getElementById("card-total-devices"),
  cardOnline: document.getElementById("card-online-devices"),
  cardOffline: document.getElementById("card-offline-devices"),
  cardFaults: document.getElementById("card-fault-devices"),

  deviceTableBody: document.getElementById("device-table-body"),
  faultLogContainer: document.getElementById("fault-log-container"),
  mqttStreamContainer: document.getElementById("mqtt-stream-container"),

  targetDeviceSelect: document.getElementById("target-device-select"),
  hbTimeoutInput: document.getElementById("input-hb-timeout"),
  telTimeoutInput: document.getElementById("input-tel-timeout"),

  btnStart: document.getElementById("btn-start"),
  btnStop: document.getElementById("btn-stop"),
  btnStep: document.getElementById("btn-step"),
  btnReset: document.getElementById("btn-reset"),
  btnFaultDisconnect: document.getElementById("btn-fault-disconnect"),
  btnFaultTelemetry: document.getElementById("btn-fault-telemetry"),
  btnFaultTopic: document.getElementById("btn-fault-topic"),
  btnFaultMulti: document.getElementById("btn-fault-multi"),
  btnRestoreNormal: document.getElementById("btn-restore-normal"),
  btnApplyConfig: document.getElementById("btn-apply-config"),

  faultBarCanvas: document.getElementById("fault-bar-chart"),
  timelineCanvas: document.getElementById("timeline-chart"),

  sidebar: document.getElementById("sidebar"),
  menuToggle: document.getElementById("menu-toggle"),
};

/* ============================================================
   Utilities
   ============================================================ */

function escapeHtml(value) {
  const str = String(value ?? "");
  return str
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function formatTimestamp(isoString) {
  if (!isoString || isoString === "Never") return "Never";
  const parsed = new Date(isoString);
  if (Number.isNaN(parsed.getTime())) return isoString;
  return parsed.toLocaleTimeString([], { hour12: false });
}

let toastTimeoutId = null;
function showToast(message, isWarning = false) {
  const banner = elements.toastBanner;
  banner.textContent = message;
  banner.classList.remove("hidden", "warning");
  if (isWarning) {
    banner.classList.add("warning");
  }
  clearTimeout(toastTimeoutId);
  toastTimeoutId = setTimeout(() => {
    banner.classList.add("hidden");
  }, 4500);
}

async function apiRequest(url, method = "GET", body = null) {
  const options = {
    method,
    headers: { "Content-Type": "application/json" },
  };
  if (body !== null) {
    options.body = JSON.stringify(body);
  }
  const response = await fetch(url, options);
  const data = await response.json();
  if (!response.ok) {
    throw new Error(data.error || `Request failed (${response.status})`);
  }
  return data;
}

/* ============================================================
   Dashboard Rendering
   ============================================================ */

function renderState(state) {
  latestState = state;
  const { simulation, summary, devices, fault_logs, recent_messages, timeline } = state;

  // Simulation indicator
  elements.simStatusDot.classList.toggle("running", Boolean(simulation.running));
  elements.simStatusText.textContent = simulation.running ? "Running" : "Paused";
  elements.simStepCount.textContent = simulation.step_count;
  elements.btnStart.disabled = Boolean(simulation.running);
  elements.btnStop.disabled = !simulation.running;

  // Sync threshold inputs unless user is actively typing in them
  if (document.activeElement !== elements.hbTimeoutInput) {
    elements.hbTimeoutInput.value = simulation.heartbeat_timeout;
  }
  if (document.activeElement !== elements.telTimeoutInput) {
    elements.telTimeoutInput.value = simulation.telemetry_timeout;
  }

  // Summary cards
  elements.cardTotal.textContent = summary.total_devices;
  elements.cardOnline.textContent = summary.online_devices;
  elements.cardOffline.textContent = summary.offline_devices;
  elements.cardFaults.textContent = summary.devices_with_faults;

  renderDeviceTable(devices);
  renderFaultLogs(fault_logs);
  renderMqttStream(recent_messages);
  drawFaultBarChart(summary);
  drawTimelineChart(timeline);

  // Manage polling automatically while running
  syncPolling(Boolean(simulation.running));
}

function renderDeviceTable(devices) {
  const rowsHtml = devices
    .map((d) => {
      const connBadge =
        d.connection_status === "ONLINE"
          ? `<span class="badge badge-online">ONLINE</span>`
          : `<span class="badge badge-offline">OFFLINE</span>`;

      const tempText = d.temperature !== null && d.temperature !== undefined ? `${Number(d.temperature).toFixed(1)} °C` : "--";
      const humText = d.humidity !== null && d.humidity !== undefined ? `${Number(d.humidity).toFixed(1)} %` : "--";

      let telStatusBadge = `<span class="badge badge-normal">OK</span>`;
      if (d.telemetry_status === "MISSING_TELEMETRY") {
        telStatusBadge = `<span class="badge badge-warning">MISSING_TELEMETRY</span>`;
      } else if (d.telemetry_status === "STALE_OFFLINE") {
        telStatusBadge = `<span class="badge badge-muted">NO DATA (OFFLINE)</span>`;
      }

      const topicClass = d.topic_status === "TOPIC_MISMATCH" ? "topic-pill invalid" : "topic-pill";

      let faultBadgesHtml = `<span class="badge badge-normal">NORMAL</span>`;
      if (d.active_faults && d.active_faults.length > 0) {
        faultBadgesHtml = d.active_faults
          .map((fault) => {
            if (fault === "OFFLINE") return `<span class="badge badge-critical">OFFLINE</span>`;
            if (fault === "MISSING_TELEMETRY") return `<span class="badge badge-warning">MISSING_TELEMETRY</span>`;
            if (fault === "TOPIC_MISMATCH") return `<span class="badge badge-error">TOPIC_MISMATCH</span>`;
            return `<span class="badge badge-muted">${escapeHtml(fault)}</span>`;
          })
          .join("");
      }

      return `
        <tr>
          <td>
            <div class="device-cell">
              <span class="device-id-badge">${escapeHtml(d.device_id)}</span>
              <span class="sim-mode-tag">Mode: ${escapeHtml(d.simulation_mode || "Normal")}</span>
            </div>
          </td>
          <td>${connBadge}</td>
          <td><strong>${escapeHtml(tempText)}</strong></td>
          <td><strong>${escapeHtml(humText)}</strong></td>
          <td>
            ${escapeHtml(formatTimestamp(d.last_heartbeat))}
            <span class="sub-meta">${d.steps_since_heartbeat}s ago</span>
          </td>
          <td>
            ${telStatusBadge}
            <span class="sub-meta">${escapeHtml(formatTimestamp(d.last_telemetry))} (${d.steps_since_telemetry}s ago)</span>
          </td>
          <td><span class="${topicClass}">${escapeHtml(d.mqtt_topic)}</span></td>
          <td><div class="fault-badge-stack">${faultBadgesHtml}</div></td>
        </tr>
      `;
    })
    .join("");

  elements.deviceTableBody.innerHTML = rowsHtml;
}

function renderFaultLogs(faultLogs) {
  if (!faultLogs || faultLogs.length === 0) {
    elements.faultLogContainer.innerHTML =
      `<div class="empty-state">No faults detected. All fleet devices are operating normally.</div>`;
    return;
  }

  const itemsHtml = faultLogs
    .map((f) => {
      let typeBadgeClass = "badge-warning";
      if (f.fault_type === "OFFLINE") typeBadgeClass = "badge-critical";
      if (f.fault_type === "TOPIC_MISMATCH") typeBadgeClass = "badge-error";

      return `
        <div class="fault-item sev-${escapeHtml(f.severity)}">
          <div class="fault-item-main">
            <div class="fault-item-header">
              <strong>Device ${escapeHtml(f.device_id)}</strong>
              <span class="badge ${typeBadgeClass}">${escapeHtml(f.fault_type)}</span>
              <span class="badge badge-muted">Step ${escapeHtml(f.sim_step)}</span>
            </div>
            <div class="fault-item-desc">${escapeHtml(f.description)}</div>
          </div>
          <div class="fault-item-time">${escapeHtml(formatTimestamp(f.timestamp))}</div>
        </div>
      `;
    })
    .join("");

  elements.faultLogContainer.innerHTML = itemsHtml;
}

function renderMqttStream(messages) {
  if (!messages || messages.length === 0) {
    elements.mqttStreamContainer.innerHTML =
      `<div class="empty-state">No MQTT JSON messages published yet.</div>`;
    return;
  }

  elements.mqttStreamContainer.innerHTML = messages
    .map(
      (msg) => `
      <div class="mqtt-card">
        <div class="mqtt-card-topic">TOPIC: ${escapeHtml(msg.topic)}</div>
        <div class="mqtt-card-json">${escapeHtml(msg.raw_json)}</div>
      </div>
    `
    )
    .join("");
}

/* ============================================================
   Canvas Charts (Zero External Dependencies)
   ============================================================ */

function drawFaultBarChart(summary) {
  const canvas = elements.faultBarCanvas;
  if (!canvas) return;
  const ctx = canvas.getContext("2d");
  const w = canvas.width;
  const h = canvas.height;
  ctx.clearRect(0, 0, w, h);

  const active = summary.active_fault_counts || {};
  const hist = summary.historical_fault_counts || {};

  const categories = [
    { label: "Normal", value: active.NORMAL || 0, color: "#16a34a" },
    { label: "Offline (Active)", value: active.OFFLINE || 0, color: "#dc2626" },
    { label: "Missing Tel.", value: active.MISSING_TELEMETRY || 0, color: "#d97706" },
    { label: "Topic Mismatch", value: active.TOPIC_MISMATCH || 0, color: "#7c3aed" },
    { label: "Total Logged Faults", value: (hist.OFFLINE || 0) + (hist.MISSING_TELEMETRY || 0) + (hist.TOPIC_MISMATCH || 0), color: "#2563eb" },
  ];

  const pad = { top: 24, right: 20, bottom: 44, left: 42 };
  const plotW = w - pad.left - pad.right;
  const plotH = h - pad.top - pad.bottom;
  const maxVal = Math.max(3, ...categories.map((c) => c.value));

  // Grid lines
  ctx.strokeStyle = "#e2e8f0";
  ctx.fillStyle = "#64748b";
  ctx.font = "11px Inter, sans-serif";
  ctx.lineWidth = 1;

  const gridSteps = Math.min(maxVal, 5);
  for (let i = 0; i <= gridSteps; i++) {
    const val = Math.round((maxVal * i) / gridSteps);
    const y = pad.top + plotH - (val / maxVal) * plotH;
    ctx.beginPath();
    ctx.moveTo(pad.left, y);
    ctx.lineTo(w - pad.right, y);
    ctx.stroke();
    ctx.fillText(String(val), 12, y + 4);
  }

  // Bars
  const slotW = plotW / categories.length;
  const barW = Math.min(48, slotW * 0.56);

  categories.forEach((cat, idx) => {
    const x = pad.left + idx * slotW + (slotW - barW) / 2;
    const barH = (cat.value / maxVal) * plotH;
    const y = pad.top + plotH - barH;

    ctx.fillStyle = cat.color;
    ctx.beginPath();
    ctx.roundRect(x, y, barW, Math.max(2, barH), [6, 6, 0, 0]);
    ctx.fill();

    // Value label
    ctx.fillStyle = "#0f172a";
    ctx.font = "bold 12px Inter, sans-serif";
    ctx.textAlign = "center";
    ctx.fillText(String(cat.value), x + barW / 2, y - 6);

    // X-axis label
    ctx.fillStyle = "#475569";
    ctx.font = "11px Inter, sans-serif";
    ctx.fillText(cat.label, x + barW / 2, h - 16);
  });
  ctx.textAlign = "left";
}

function drawTimelineChart(timeline) {
  const canvas = elements.timelineCanvas;
  if (!canvas) return;
  const ctx = canvas.getContext("2d");
  const w = canvas.width;
  const h = canvas.height;
  ctx.clearRect(0, 0, w, h);

  const pad = { top: 28, right: 20, bottom: 38, left: 42 };
  const plotW = w - pad.left - pad.right;
  const plotH = h - pad.top - pad.bottom;

  // Legend
  const series = [
    { key: "online", label: "Online", color: "#16a34a" },
    { key: "offline", label: "Offline", color: "#dc2626" },
    { key: "faults", label: "With Faults", color: "#d97706" },
  ];

  let legendX = pad.left;
  ctx.font = "11px Inter, sans-serif";
  series.forEach((s) => {
    ctx.fillStyle = s.color;
    ctx.fillRect(legendX, 8, 12, 10);
    ctx.fillStyle = "#334155";
    ctx.fillText(s.label, legendX + 16, 17);
    legendX += 92;
  });

  // Y Grid (0..3 devices)
  const maxDevices = 3;
  ctx.strokeStyle = "#e2e8f0";
  ctx.fillStyle = "#64748b";
  for (let v = 0; v <= maxDevices; v++) {
    const y = pad.top + plotH - (v / maxDevices) * plotH;
    ctx.beginPath();
    ctx.moveTo(pad.left, y);
    ctx.lineTo(w - pad.right, y);
    ctx.stroke();
    ctx.fillText(String(v), 16, y + 4);
  }

  if (!timeline || timeline.length === 0) return;

  const count = timeline.length;
  const xForIndex = (i) => {
    if (count === 1) return pad.left + plotW / 2;
    return pad.left + (i / (count - 1)) * plotW;
  };
  const yForValue = (val) => pad.top + plotH - (val / maxDevices) * plotH;

  series.forEach((s) => {
    ctx.strokeStyle = s.color;
    ctx.lineWidth = 2.4;
    ctx.beginPath();
    timeline.forEach((point, i) => {
      const x = xForIndex(i);
      const y = yForValue(point[s.key] || 0);
      if (i === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    });
    ctx.stroke();

    // Points
    ctx.fillStyle = s.color;
    timeline.forEach((point, i) => {
      const x = xForIndex(i);
      const y = yForValue(point[s.key] || 0);
      ctx.beginPath();
      ctx.arc(x, y, 3, 0, Math.PI * 2);
      ctx.fill();
    });
  });

  // Step labels on X axis (first, middle, last)
  ctx.fillStyle = "#64748b";
  ctx.textAlign = "center";
  const indices = count === 1 ? [0] : [0, Math.floor((count - 1) / 2), count - 1];
  indices.forEach((idx) => {
    ctx.fillText(`Step ${timeline[idx].sim_step}`, xForIndex(idx), h - 12);
  });
  ctx.textAlign = "left";
}

/* ============================================================
   Polling & Control Handlers
   ============================================================ */

function syncPolling(isRunning) {
  if (isRunning && !pollTimer) {
    pollTimer = setInterval(refreshStatus, 1000);
  } else if (!isRunning && pollTimer) {
    clearInterval(pollTimer);
    pollTimer = null;
  }
}

async function refreshStatus() {
  try {
    const state = await apiRequest("/api/status");
    renderState(state);
  } catch (err) {
    console.error("Failed to fetch status:", err);
  }
}

async function handleAction(url, method = "POST", body = null, customMessage = null) {
  try {
    const result = await apiRequest(url, method, body);
    if (result.state) {
      renderState(result.state);
    } else {
      await refreshStatus();
    }
    const msg = customMessage || result.message;
    if (msg) {
      const isPausedWarning =
        latestState && !latestState.simulation.running && url.includes("/api/control/fault/");
      showToast(
        isPausedWarning
          ? `${msg} (Simulation is paused — click Start Simulation or Step (+1s) to trigger timeout detection.)`
          : msg,
        isPausedWarning
      );
    }
  } catch (err) {
    showToast(`Error: ${err.message}`, true);
  }
}

function attachEventListeners() {
  elements.btnStart.addEventListener("click", () =>
    handleAction("/api/control/start", "POST", null, "Simulation started.")
  );

  elements.btnStop.addEventListener("click", () =>
    handleAction("/api/control/stop", "POST", null, "Simulation stopped.")
  );

  elements.btnStep.addEventListener("click", () =>
    handleAction("/api/control/step", "POST", null)
  );

  elements.btnReset.addEventListener("click", () =>
    handleAction("/api/control/reset", "POST", null, "Simulation and CSV logs reset to baseline.")
  );

  elements.btnFaultDisconnect.addEventListener("click", () => {
    const deviceId = elements.targetDeviceSelect.value;
    handleAction("/api/control/fault/disconnect", "POST", { device_id: deviceId });
  });

  elements.btnFaultTelemetry.addEventListener("click", () => {
    const deviceId = elements.targetDeviceSelect.value;
    handleAction("/api/control/fault/missing-telemetry", "POST", { device_id: deviceId });
  });

  elements.btnFaultTopic.addEventListener("click", () => {
    const deviceId = elements.targetDeviceSelect.value;
    handleAction("/api/control/fault/wrong-topic", "POST", { device_id: deviceId });
  });

  elements.btnFaultMulti.addEventListener("click", () =>
    handleAction("/api/control/fault/multi", "POST")
  );

  elements.btnRestoreNormal.addEventListener("click", () =>
    handleAction("/api/control/restore", "POST", { device_id: "ALL" }, "Normal operation restored for all devices (D1, D2, D3).")
  );

  elements.btnApplyConfig.addEventListener("click", () => {
    const hb = parseInt(elements.hbTimeoutInput.value, 10) || 4;
    const tel = parseInt(elements.telTimeoutInput.value, 10) || 4;
    handleAction(
      "/api/config",
      "POST",
      { heartbeat_timeout: hb, telemetry_timeout: tel },
      `Thresholds updated (Heartbeat: ${hb}s, Telemetry: ${tel}s).`
    );
  });

  // Sidebar navigation active highlighting & mobile drawer
  document.querySelectorAll(".nav-link").forEach((link) => {
    link.addEventListener("click", () => {
      document.querySelectorAll(".nav-link").forEach((l) => l.classList.remove("active"));
      link.classList.add("active");
      elements.sidebar.classList.remove("open");
    });
  });

  elements.menuToggle.addEventListener("click", () => {
    elements.sidebar.classList.toggle("open");
  });
}

document.addEventListener("DOMContentLoaded", () => {
  attachEventListeners();
  refreshStatus();
});
