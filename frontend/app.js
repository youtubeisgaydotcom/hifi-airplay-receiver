"use strict";

const $ = (id) => document.getElementById(id);

const state = {
  status: null,
  dsp: null,
  speakers: [],
  meters: { L: -60, R: -60 },
  needle: { L: 0, R: 0 },
  peakHold: { L: 0, R: 0 },
  volumeDebounce: null,
  dspDebounce: null,
  lowLatency: localStorage.getItem("lowLatency") === "1",
};

// ---------- API helpers ----------
async function api(path, options = {}) {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...options,
    body: options.body ? JSON.stringify(options.body) : undefined,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail || `Request failed (${res.status})`);
  return data;
}

function message(text, isError = false) {
  const el = $("message");
  el.textContent = text || "";
  el.classList.toggle("err", isError);
}

// ---------- Devices ----------
async function scanSpeakers() {
  const sel = $("speakerSelect");
  sel.innerHTML = '<option value="">Scanning network…</option>';
  message("Searching for HomePod / AirPlay speakers…");
  try {
    const { devices } = await api("/api/devices/airplay?timeout=4");
    state.speakers = devices;
    if (!devices.length) {
      sel.innerHTML = '<option value="">No speakers found</option>';
      message("No AirPlay speakers found. Check that this PC and your HomePod are on the same Wi-Fi.", true);
      return;
    }
    const remembered = localStorage.getItem("speakerId");
    sel.innerHTML = devices
      .map((d) => `<option value="${d.identifier}">${d.name} (${d.model})${d.requires_pairing ? " 🔒" : ""}</option>`)
      .join("");
    if (remembered && devices.some((d) => d.identifier === remembered)) sel.value = remembered;
    updatePairButton();
    message(`Found ${devices.length} speaker${devices.length > 1 ? "s" : ""}.`);
  } catch (err) {
    sel.innerHTML = '<option value="">Scan failed</option>';
    message(err.message, true);
  }
}

async function loadSources() {
  const sel = $("sourceSelect");
  try {
    const { devices } = await api("/api/devices/audio");
    if (!devices.length) {
      sel.innerHTML = '<option value="">No loopback devices</option>';
      return;
    }
    sel.innerHTML = devices
      .map((d) => `<option value="${d.index}" ${d.is_default ? "selected" : ""}>${d.is_default ? "★ " : ""}${d.name}</option>`)
      .join("");
  } catch (err) {
    sel.innerHTML = '<option value="">Unavailable</option>';
    message(err.message, true);
  }
}

// ---------- Power / connect ----------
async function togglePower() {
  const s = state.status?.state;
  if (s === "STREAMING" || s === "CONNECTING") {
    await api("/api/disconnect", { method: "POST" });
    message("Disconnected.");
    return;
  }
  const speakerId = $("speakerSelect").value;
  if (!speakerId) return message("Select a speaker first.", true);
  const sourceVal = $("sourceSelect").value;
  localStorage.setItem("speakerId", speakerId);
  message("Connecting…");
  try {
    await api("/api/connect", {
      method: "POST",
      body: {
        speaker_id: speakerId,
        audio_device_index: sourceVal === "" ? null : Number(sourceVal),
        low_latency: state.lowLatency,
      },
    });
    message(
      state.lowLatency
        ? "Streaming in Low-Latency mode (~0.3s buffer)."
        : "Streaming Windows audio to your speaker. Allow ~1.5 s for AirPlay buffering."
    );
  } catch (err) {
    message(err.message, true);
    const sp = state.speakers.find((d) => d.identifier === speakerId);
    if (sp?.requires_pairing) message(`${err.message} — this speaker may need pairing first.`, true);
  }
}

// ---------- Pairing ----------
async function startPairing() {
  const speakerId = $("speakerSelect").value;
  if (!speakerId) return message("Select a speaker first.", true);
  try {
    const info = await api("/api/pair/start", { method: "POST", body: { speaker_id: speakerId } });
    $("pairHint").textContent = info.device_provides_pin
      ? "Enter the 4-digit code shown or spoken by your speaker."
      : "Enter the AirPlay password configured for this speaker.";
    $("pinInput").value = "";
    $("pairDialog").showModal();
    $("pinInput").focus();
  } catch (err) {
    message(err.message, true);
  }
}

$("pairForm").addEventListener("submit", async (e) => {
  const action = e.submitter?.value;
  if (action !== "ok") return;
  const speakerId = $("speakerSelect").value;
  try {
    const res = await api("/api/pair/finish", { method: "POST", body: { speaker_id: speakerId, pin: $("pinInput").value.trim() } });
    message(res.paired ? "Paired successfully. You can now connect." : "Pairing was not accepted.", !res.paired);
    if (res.paired) scanSpeakers();
  } catch (err) {
    message(err.message, true);
  }
});

// ---------- Knobs ----------
function setupKnob(el, onChange) {
  const min = Number(el.dataset.min);
  const max = Number(el.dataset.max);
  const indicator = el.querySelector(".indicator");
  const render = () => {
    const v = Number(el.dataset.value);
    const angle = -135 + ((v - min) / (max - min)) * 270;
    indicator.style.transform = `rotate(${angle}deg)`;
  };
  const setValue = (v, emit = true) => {
    const clamped = Math.min(max, Math.max(min, v));
    el.dataset.value = String(clamped);
    render();
    if (emit) onChange(clamped);
  };
  let startY = 0;
  let startVal = 0;
  el.addEventListener("pointerdown", (e) => {
    el.setPointerCapture(e.pointerId);
    startY = e.clientY;
    startVal = Number(el.dataset.value);
  });
  el.addEventListener("pointermove", (e) => {
    if (!el.hasPointerCapture(e.pointerId)) return;
    const delta = ((startY - e.clientY) / 180) * (max - min);
    setValue(startVal + delta);
  });
  el.addEventListener("wheel", (e) => {
    e.preventDefault();
    const step = (max - min) / 50;
    setValue(Number(el.dataset.value) + (e.deltaY < 0 ? step : -step));
  }, { passive: false });
  el.addEventListener("dblclick", () => setValue((min + max) / 2));
  render();
  return setValue;
}

const setVolumeKnob = setupKnob($("volumeKnob"), (v) => {
  $("volumeVal").textContent = Math.round(v);
  clearTimeout(state.volumeDebounce);
  state.volumeDebounce = setTimeout(() => api("/api/volume", { method: "POST", body: { level: v } }).catch(() => {}), 120);
});

const setBalanceKnob = setupKnob($("balanceKnob"), (v) => {
  $("balanceVal").textContent = balanceText(v);
  pushDsp({ balance: v });
});

function balanceText(v) {
  if (Math.abs(v) < 0.03) return "C";
  return `${v < 0 ? "L" : "R"}${Math.round(Math.abs(v) * 100)}`;
}

// ---------- EQ ----------
function pushDsp(partial) {
  clearTimeout(state.dspDebounce);
  state.pendingDsp = { ...(state.pendingDsp || {}), ...partial };
  state.dspDebounce = setTimeout(async () => {
    const body = state.pendingDsp;
    state.pendingDsp = null;
    try {
      state.dsp = await api("/api/dsp", { method: "POST", body });
      renderDsp();
    } catch (err) {
      message(err.message, true);
    }
  }, 60);
}

function formatFreq(f) {
  return f >= 1000 ? `${(f / 1000).toFixed(f % 1000 ? 1 : 0)}k` : `${f}`;
}

function buildEq(dsp) {
  const faders = $("faders");
  dsp.frequencies.forEach((f, i) => {
    const wrap = document.createElement("div");
    wrap.className = "fader";
    wrap.innerHTML = `<input type="range" min="-12" max="12" step="0.5" value="0" data-band="${i}" />
      <label>${formatFreq(f)}Hz</label><output data-band-out="${i}">0</output>`;
    faders.appendChild(wrap);
  });
  faders.querySelectorAll("input[data-band]").forEach((input) => {
    input.addEventListener("input", () => {
      const bands = [...faders.querySelectorAll("input[data-band]")].map((x) => Number(x.value));
      faders.querySelector(`[data-band-out="${input.dataset.band}"]`).textContent = input.value;
      document.querySelectorAll(".preset-btn").forEach((b) => b.classList.remove("on"));
      pushDsp({ bands_db: bands });
    });
    input.addEventListener("dblclick", () => { input.value = 0; input.dispatchEvent(new Event("input")); });
  });

  $("preamp").addEventListener("input", (e) => {
    $("preampVal").textContent = e.target.value;
    pushDsp({ preamp_db: Number(e.target.value) });
  });

  const presets = $("presets");
  dsp.presets.forEach((name) => {
    const b = document.createElement("button");
    b.className = "preset-btn";
    b.textContent = name.toUpperCase();
    b.dataset.preset = name;
    b.addEventListener("click", () => {
      document.querySelectorAll(".preset-btn").forEach((x) => x.classList.remove("on"));
      b.classList.add("on");
      pushDsp({ preset: name });
    });
    presets.appendChild(b);
  });

  if (dsp.bands_db[0] === 1 && dsp.bands_db[1] === -1.5 && dsp.bands_db[4] === 3) {
    const defBtn = presets.querySelector('[data-preset="Crisp & Clear"]');
    if (defBtn) defBtn.classList.add("on");
  }

  $("bypassBtn").addEventListener("click", () => pushDsp({ bypass: !state.dsp.bypass }));
}

function renderDsp() {
  const dsp = state.dsp;
  document.querySelectorAll("input[data-band]").forEach((input) => {
    const i = Number(input.dataset.band);
    if (document.activeElement !== input) input.value = dsp.bands_db[i];
    document.querySelector(`[data-band-out="${i}"]`).textContent = dsp.bands_db[i];
  });
  $("preamp").value = dsp.preamp_db;
  $("preampVal").textContent = dsp.preamp_db;
  $("bypassBtn").classList.toggle("on", dsp.bypass);
  setBalanceKnob(dsp.balance, false);
  $("balanceVal").textContent = balanceText(dsp.balance);
}

// ---------- VU meters ----------
function dbToNeedle(db) {
  // Map -40..+3 dBFS onto 0..1 with VU-like curvature
  const clamped = Math.max(-40, Math.min(3, db));
  return Math.pow((clamped + 40) / 43, 1.6);
}

function drawVu(canvas, value) {
  const ctx = canvas.getContext("2d");
  const w = canvas.width, h = canvas.height;
  ctx.clearRect(0, 0, w, h);
  const cx = w / 2, cy = h + 30, r = h + 5;
  const a0 = Math.PI * 1.25 + 0.25, a1 = Math.PI * 1.75 - 0.25;

  // Scale arc
  ctx.lineWidth = 2;
  ctx.strokeStyle = "#3b2a10";
  ctx.beginPath(); ctx.arc(cx, cy, r - 30, a0, a0 + (a1 - a0) * 0.78); ctx.stroke();
  ctx.strokeStyle = "#c0281e"; ctx.lineWidth = 5;
  ctx.beginPath(); ctx.arc(cx, cy, r - 30, a0 + (a1 - a0) * 0.78, a1); ctx.stroke();

  // Ticks + labels
  const marks = [-20, -10, -7, -5, -3, 0, 3];
  ctx.fillStyle = "#3b2a10";
  ctx.font = "bold 13px Segoe UI";
  ctx.textAlign = "center";
  marks.forEach((m) => {
    const t = dbToNeedle(m - 3 + 0) ; // VU 0 ≈ -3 dBFS
    const a = a0 + (a1 - a0) * t;
    const x1 = cx + Math.cos(a) * (r - 30), y1 = cy + Math.sin(a) * (r - 30);
    const x2 = cx + Math.cos(a) * (r - 20), y2 = cy + Math.sin(a) * (r - 20);
    ctx.strokeStyle = m >= 0 ? "#c0281e" : "#3b2a10";
    ctx.lineWidth = 2;
    ctx.beginPath(); ctx.moveTo(x1, y1); ctx.lineTo(x2, y2); ctx.stroke();
    ctx.fillStyle = m >= 0 ? "#c0281e" : "#3b2a10";
    ctx.fillText(m > 0 ? `+${m}` : `${m}`, cx + Math.cos(a) * (r - 6), cy + Math.sin(a) * (r - 6) + 4);
  });
  ctx.font = "bold 16px Segoe UI";
  ctx.fillStyle = "#3b2a10";
  ctx.fillText("VU", cx, h - 40);

  // Needle
  const a = a0 + (a1 - a0) * value;
  ctx.strokeStyle = "#111";
  ctx.lineWidth = 2;
  ctx.beginPath();
  ctx.moveTo(cx, cy);
  ctx.lineTo(cx + Math.cos(a) * (r - 14), cy + Math.sin(a) * (r - 14));
  ctx.stroke();
}

function animateMeters() {
  ["L", "R"].forEach((ch) => {
    const target = dbToNeedle(state.meters[ch]);
    const cur = state.needle[ch];
    // Ballistics: fast attack, slower release
    const k = target > cur ? 0.35 : 0.08;
    state.needle[ch] = cur + (target - cur) * k;
  });
  drawVu($("vuLeft"), state.needle.L);
  drawVu($("vuRight"), state.needle.R);
  requestAnimationFrame(animateMeters);
}

// ---------- Telemetry ----------
function renderStatus(s) {
  state.status = s;
  const led = $("powerLed");
  led.className = "led " + s.state.toLowerCase();
  $("oledState").textContent = s.state;
  $("oled").classList.toggle("error", s.state === "ERROR");
  $("oledTarget").textContent = s.target_name ? `▶ ${s.target_name}` : "NO SPEAKER";
  $("oledSource").textContent = s.state === "ERROR" && s.error ? `ERR: ${s.error}` : `SOURCE: ${s.source_name || "—"}`;
  $("oledFormat").textContent = `${(s.sample_rate / 1000).toFixed(1)} kHz / ${s.bit_depth}-bit PCM / STEREO`;

  state.meters.L = s.meters.left_rms_db;
  state.meters.R = s.meters.right_rms_db;
  $("peakL").classList.toggle("on", s.meters.left_peak_db > -1);
  $("peakR").classList.toggle("on", s.meters.right_peak_db > -1);
}

function connectTelemetry() {
  const ws = new WebSocket(`ws://${location.host}/ws/telemetry`);
  ws.onmessage = (e) => renderStatus(JSON.parse(e.data));
  ws.onclose = () => setTimeout(connectTelemetry, 1000);
}

function updatePairButton() {
  const sp = state.speakers.find((d) => d.identifier === $("speakerSelect").value);
  const btn = $("pairBtn");
  if (!sp) {
    btn.disabled = true;
    btn.textContent = "PAIR SPEAKER…";
    return;
  }
  btn.disabled = !sp.requires_pairing;
  btn.textContent = sp.requires_pairing ? "PAIR SPEAKER…" : "NO PAIRING NEEDED";
}

function renderLowLatency() {
  $("lowLatencyBtn").classList.toggle("on", state.lowLatency);
}

async function toggleLowLatency() {
  state.lowLatency = !state.lowLatency;
  localStorage.setItem("lowLatency", state.lowLatency ? "1" : "0");
  renderLowLatency();
  const s = state.status?.state;
  if (s === "STREAMING" || s === "CONNECTING") {
    await api("/api/disconnect", { method: "POST" }).catch(() => {});
    await togglePower();
  }
}

// ---------- Init ----------
async function init() {
  $("powerBtn").addEventListener("click", togglePower);
  $("scanBtn").addEventListener("click", scanSpeakers);
  $("pairBtn").addEventListener("click", startPairing);
  $("speakerSelect").addEventListener("change", updatePairButton);
  $("lowLatencyBtn").addEventListener("click", toggleLowLatency);
  renderLowLatency();

  try {
    state.dsp = await api("/api/dsp");
    buildEq(state.dsp);
    renderDsp();
  } catch (err) {
    message(err.message, true);
  }

  try {
    const s = await api("/api/status");
    renderStatus(s);
    setVolumeKnob(s.volume, false);
    $("volumeVal").textContent = Math.round(s.volume);
  } catch (_) {}

  connectTelemetry();
  requestAnimationFrame(animateMeters);
  loadSources();
  scanSpeakers();
}

init();
