/**
 * SteamVN Desktop UI Controller & Backend Bridge (đã nối REST API thật)
 * Backend: app.py — control server http://127.0.0.1:8328
 *   GET  /api/status, /api/logs?after=n
 *   POST /api/engine, /api/sysproxy, /api/steam, /api/exit
 */

/* ==========================================================================
   Backend Bridge (REST)
   ========================================================================== */
const API = location.origin;

function jget(url) {
  return fetch(API + url).then((r) => r.json());
}
function jpost(url, body) {
  return fetch(API + url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body || {}),
  }).then((r) => r.json());
}

const SteamVNBridge = {
  async toggleBypass(enable) {
    const r = await jpost('/api/engine', { on: enable });
    return { running: r.running !== undefined ? r.running : enable };
  },

  async setSystemProxy(enable) {
    const r = await jpost('/api/sysproxy', { on: enable });
    return { proxyEnabled: !!r.sysproxy };
  },

  async openSteamWeb() {
    await jpost('/api/steam', { mode: 'web' });
  },

  async openSteamClient() {
    await jpost('/api/steam', { mode: 'client' });
  },

  async quitAndDisableProxy() {
    try {
      await jpost('/api/exit', {});
    } catch (e) {
      /* backend đã thoát — vẫn ổn */
    }
  },
};

/* ==========================================================================
   Application State
   ========================================================================== */
const state = {
  running: true,
  proxyEnabled: false,
  connections: 0,
  dataMB: 0,
  uptimeSec: 0,
  trafficPoints: [0, 0, 0, 0, 0, 0],
  logs: [],
};

let lastSeq = -1;          // log đã lấy tới đâu
let lastBytes = 0;         // để tính tốc độ KB/s
let backendExited = false;
let loggedDisconnect = false;

/* ==========================================================================
   DOM References
   ========================================================================== */
const dom = {
  appWindow: document.getElementById('appWindow'),
  btnToggleBypass: document.getElementById('btnToggleBypass'),
  heroTitle: document.getElementById('heroTitle'),
  steamWebStatus: document.getElementById('steamWebStatus'),
  proxyStateLabel: document.getElementById('proxyStateLabel'),
  toggleProxy: document.getElementById('toggleProxy'),
  btnOpenSteamWeb: document.getElementById('btnOpenSteamWeb'),
  btnOpenSteamClient: document.getElementById('btnOpenSteamClient'),
  btnQuit: document.getElementById('btnQuitAndDisableProxy'),
  statConnections: document.getElementById('statConnections'),
  statData: document.getElementById('statData'),
  statUptime: document.getElementById('statUptime'),
  logsList: document.getElementById('logsList'),
  liveBadge: document.getElementById('liveBadge'),
  chartCanvas: document.getElementById('trafficChart'),
};

/* ==========================================================================
   Formatting & Render Functions
   ========================================================================== */
function formatUptime(totalSeconds) {
  if (totalSeconds < 60) return `${totalSeconds}s`;
  const h = Math.floor(totalSeconds / 3600);
  const m = Math.floor((totalSeconds % 3600) / 60);
  const s = totalSeconds % 60;
  if (h > 0) return `${h}h ${m}m`;
  return `${m}m ${s}s`;
}

function formatData(mb) {
  if (mb >= 1024) return `${(mb / 1024).toFixed(2)} GB`;
  if (mb >= 1) return `${mb.toFixed(1)} MB`;
  return `${(mb * 1024).toFixed(0)} KB`;
}

function renderStatus() {
  dom.appWindow.dataset.state = state.running ? 'running' : 'stopped';
  dom.btnToggleBypass.setAttribute('aria-pressed', String(state.running));
  dom.heroTitle.textContent = state.running ? 'BYPASS HOẠT ĐỘNG' : 'BYPASS ĐÃ TẮT';
  dom.steamWebStatus.textContent = state.running ? 'Steam Web sẵn sàng' : 'Chưa kích hoạt bypass';

  dom.proxyStateLabel.textContent = state.proxyEnabled ? 'BẬT' : 'TẮT';
  dom.proxyStateLabel.className = state.proxyEnabled ? 'accent-green' : 'accent-muted';
  dom.toggleProxy.checked = state.proxyEnabled;
}

function renderStats() {
  dom.statConnections.textContent = String(state.connections);
  dom.statData.textContent = formatData(state.dataMB);
  dom.statUptime.textContent = formatUptime(state.uptimeSec);
}

function createLogRow({ time, tag, message }) {
  const row = document.createElement('div');
  row.className = 'log-row';

  const badgeClass =
    tag === 'BYPASS'
      ? 'log-badge-bypass'
      : tag === 'WARN'
      ? 'log-badge-warn'
      : tag === 'ERROR'
      ? 'log-badge-error'
      : 'log-badge-info';

  const elTime = document.createElement('span');
  elTime.className = 'log-time';
  elTime.textContent = time;

  const elBadge = document.createElement('span');
  elBadge.className = `log-badge ${badgeClass}`;
  elBadge.textContent = tag;

  const elMsg = document.createElement('span');
  elMsg.className = 'log-message';
  elMsg.title = message;
  elMsg.textContent = message;

  row.append(elTime, elBadge, elMsg);
  return row;
}

function appendLogRow(entry) {
  state.logs.push(entry);
  if (state.logs.length > 200) state.logs.shift();
  dom.logsList.appendChild(createLogRow(entry));
  dom.logsList.scrollTop = dom.logsList.scrollHeight;
}

/**
 * Public API cho backend push (được poll loop gọi)
 */
window.SteamVNUI = {
  pushLog(tag, message, time) {
    const d = new Date();
    appendLogRow({ time: time || d.toTimeString().slice(0, 8), tag, message });
  },

  updateStats({ connections, dataMB, uptimeSec, trafficSample }) {
    if (typeof connections === 'number') state.connections = connections;
    if (typeof dataMB === 'number') state.dataMB = dataMB;
    if (typeof uptimeSec === 'number') state.uptimeSec = uptimeSec;
    if (typeof trafficSample === 'number') {
      state.trafficPoints.push(trafficSample);
      if (state.trafficPoints.length > 16) state.trafficPoints.shift();
      drawTrafficChart();
    }
    renderStats();
  },

  setStatus({ running, proxyEnabled }) {
    if (typeof running === 'boolean') state.running = running;
    if (typeof proxyEnabled === 'boolean') state.proxyEnabled = proxyEnabled;
    renderStatus();
    drawTrafficChart();
  },
};

/* ==========================================================================
   Smooth Glowing Area Sparkline (HiDPI Canvas)
   ========================================================================== */
function drawTrafficChart() {
  const canvas = dom.chartCanvas;
  if (!canvas) return;

  const dpr = window.devicePixelRatio || 1;
  const rect = canvas.getBoundingClientRect();
  if (rect.width === 0 || rect.height === 0) return;

  canvas.width = Math.round(rect.width * dpr);
  canvas.height = Math.round(rect.height * dpr);

  const ctx = canvas.getContext('2d');
  ctx.scale(dpr, dpr);

  const w = rect.width;
  const h = rect.height;
  const padTop = 10;
  const padBottom = 6;
  const points = state.trafficPoints;
  const maxVal = Math.max(100, ...points);

  const coords = points.map((v, i) => ({
    x: (i / (points.length - 1)) * w,
    y: padTop + (1 - (state.running ? v : 4) / maxVal) * (h - padTop - padBottom),
  }));

  ctx.clearRect(0, 0, w, h);

  // Build smooth cubic Bezier curve
  const buildCurve = () => {
    ctx.beginPath();
    ctx.moveTo(coords[0].x, coords[0].y);
    for (let i = 0; i < coords.length - 1; i++) {
      const p0 = coords[i === 0 ? i : i - 1];
      const p1 = coords[i];
      const p2 = coords[i + 1];
      const p3 = coords[i + 2 < coords.length ? i + 2 : i + 1];

      const cp1x = p1.x + (p2.x - p0.x) / 6;
      const cp1y = p1.y + (p2.y - p0.y) / 6;
      const cp2x = p2.x - (p3.x - p1.x) / 6;
      const cp2y = p2.y - (p3.y - p1.y) / 6;
      ctx.bezierCurveTo(cp1x, cp1y, cp2x, cp2y, p2.x, p2.y);
    }
  };

  // Gradient area under curve
  buildCurve();
  ctx.lineTo(w, h);
  ctx.lineTo(0, h);
  ctx.closePath();

  const areaGrad = ctx.createLinearGradient(0, 0, 0, h);
  if (state.running) {
    areaGrad.addColorStop(0, 'rgba(84, 204, 255, 0.34)');
    areaGrad.addColorStop(0.7, 'rgba(54, 152, 232, 0.08)');
    areaGrad.addColorStop(1, 'rgba(15, 22, 32, 0)');
  } else {
    areaGrad.addColorStop(0, 'rgba(142, 161, 183, 0.14)');
    areaGrad.addColorStop(1, 'rgba(15, 22, 32, 0)');
  }
  ctx.fillStyle = areaGrad;
  ctx.fill();

  // Glowing stroke line
  buildCurve();
  ctx.lineWidth = 2.4;
  ctx.strokeStyle = state.running ? '#63d2ff' : '#64768c';
  ctx.shadowColor = state.running ? 'rgba(88, 204, 255, 0.65)' : 'transparent';
  ctx.shadowBlur = 10;
  ctx.stroke();
}

/* ==========================================================================
   Backend Polling (1 giây / lần)
   ========================================================================== */
function tagFor(text) {
  if (/^BYPASS/i.test(text)) return 'BYPASS';
  if (/loi|fail|khong|error/i.test(text)) return 'ERROR';
  if (/Thoat|OFF|dung lai/i.test(text)) return 'WARN';
  return 'INFO';
}

let pollTimer = null;

async function pollOnce() {
  if (backendExited) return;
  try {
    const st = await jget('/api/status');
    loggedDisconnect = false;

    window.SteamVNUI.setStatus({ running: !!st.engine, proxyEnabled: !!st.sysproxy });

    // tốc độ KB/s = chênh lệch bytes giữa 2 lần poll
    const rate = Math.max(0, (st.bytes - lastBytes) / 1024);
    lastBytes = st.bytes;

    window.SteamVNUI.updateStats({
      connections: st.conns,
      dataMB: st.bytes / 1048576,
      uptimeSec: state.running ? st.uptime : 0,
      trafficSample: rate,
    });

    const lg = await jget('/api/logs?after=' + lastSeq);
    if (lg.lines && lg.lines.length) {
      lastSeq = lg.last;
      for (const l of lg.lines) window.SteamVNUI.pushLog(tagFor(l.text), l.text, l.t);
    }
  } catch (e) {
    if (!backendExited && !loggedDisconnect) {
      loggedDisconnect = true;
      window.SteamVNUI.setStatus({ running: false });
      appendLogRow({
        time: new Date().toTimeString().slice(0, 8),
        tag: 'ERROR',
        message: 'Mất kết nối tới backend (127.0.0.1:8328)',
      });
    }
  }
}

/* ==========================================================================
   Event Listeners
   ========================================================================== */
dom.btnToggleBypass.addEventListener('click', async () => {
  const next = !state.running;
  try {
    const res = await SteamVNBridge.toggleBypass(next);
    state.running = res.running;
  } catch (e) {
    pollOnce();
    return;
  }
  if (!state.running) state.uptimeSec = 0;
  renderStatus();
  drawTrafficChart();
  window.SteamVNUI.pushLog(
    'INFO',
    state.running ? 'Đã khởi động bypass engine (127.0.0.1:8327)' : 'Đã tạm dừng bypass engine'
  );
});

dom.toggleProxy.addEventListener('change', async (e) => {
  const next = e.target.checked;
  try {
    const res = await SteamVNBridge.setSystemProxy(next);
    state.proxyEnabled = res.proxyEnabled;
  } catch (err) {
    pollOnce();
    return;
  }
  renderStatus();
  window.SteamVNUI.pushLog(
    'INFO',
    state.proxyEnabled ? 'Proxy hệ thống: BẬT (127.0.0.1:8327)' : 'Proxy hệ thống: TẮT'
  );
});

dom.btnOpenSteamWeb.addEventListener('click', () => SteamVNBridge.openSteamWeb());
dom.btnOpenSteamClient.addEventListener('click', () => SteamVNBridge.openSteamClient());

dom.btnQuit.addEventListener('click', async () => {
  dom.btnQuit.disabled = true;
  await SteamVNBridge.quitAndDisableProxy();
  backendExited = true;
  if (pollTimer) clearInterval(pollTimer);
  state.running = false;
  state.proxyEnabled = false;
  renderStatus();
  window.SteamVNUI.pushLog('WARN', 'Đã tắt proxy hệ thống và thoát backend. Bạn có thể đóng cửa sổ.');
  // backend sẽ tự đóng cửa sổ này khi thoát
});

window.addEventListener('resize', drawTrafficChart);

/* ==========================================================================
   Init
   ========================================================================== */
renderStatus();
renderStats();
drawTrafficChart();
pollOnce();
pollTimer = setInterval(pollOnce, 1000);
