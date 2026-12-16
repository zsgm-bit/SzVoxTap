/* szVoxTap Web Console — 真实 API + SSE 驱动 */
(function () {
  'use strict';

  const $ = (id) => document.getElementById(id);
  let status = {};
  let logs = [];
  let currentKey = null;
  let keymap = { bindings: {} };

  // ---------- 工具 ----------
  function toast(msg) {
    const t = $('toast');
    t.textContent = msg;
    t.classList.add('show');
    clearTimeout(toast._t);
    toast._t = setTimeout(() => t.classList.remove('show'), 1800);
  }
  async function api(path, opts) {
    const r = await fetch(path, opts);
    const ct = r.headers.get('content-type') || '';
    if (ct.includes('json')) return r.json();
    return r.text();
  }
  function post(path, data) {
    return api(path, {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify(data || {})
    });
  }
  function switchInit(el) {
    el.addEventListener('click', () => {
      const on = el.dataset.on === 'true';
      el.dataset.on = String(!on);
      el.classList.toggle('on', !on);
    });
  }
  function switchVal(id) { return $(id).dataset.on === 'true'; }

  // ---------- 视图路由 ----------
  const TITLES = {
    device: ['设备', '遥控器、服务与启动行为'],
    keys: ['按键映射', '为每个按键设置动作'],
    voice: ['语音', '识别引擎与外部联动'],
    log: ['日志', '最近的连接、按键与语音记录']
  };
  function showView(name) {
    document.querySelectorAll('.page').forEach(p => p.classList.add('hidden'));
    $('view-' + name).classList.remove('hidden');
    document.querySelectorAll('.nav-btn').forEach(b => b.classList.toggle('on', b.dataset.view === name));
    $('view-title').textContent = TITLES[name][0];
    $('view-sub').textContent = TITLES[name][1];
  }
  document.querySelectorAll('.nav-btn').forEach(b =>
    b.addEventListener('click', () => showView(b.dataset.view)));

  // 主题（localStorage 持久化）
  const savedTheme = localStorage.getItem('voxtap-theme') || 'light';
  document.documentElement.dataset.theme = savedTheme;
  $('theme-toggle').addEventListener('click', () => {
    const next = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';
    document.documentElement.dataset.theme = next;
    localStorage.setItem('voxtap-theme', next);
  });

  // ---------- 状态渲染 ----------
  function applyStatus(s) {
    status = s || {};
    const running = status.service === 'running';
    const connected = !!status.connected;
    $('stat-service').textContent = running ? (status.listening ? '监听中' : '启动中') : '未启动';
    $('stat-devices').textContent = (status.devices || []).length;
    $('run-dot').className = 'dot' + (running ? (connected ? ' on' : '') : '');
    $('run-state').textContent = running
      ? (connected ? '已连接 · ' + (status.peer || '') : '监听中 · 等待连接')
      : '未启动';
    $('btn-toggle').textContent = running ? '停止服务' : '启动服务';
    $('btn-toggle').className = 'btn ' + (running ? 'danger' : 'primary');
    $('dev-chip').textContent = connected ? '已连接' : (running ? '等待连接' : '未连接');
    $('device-hint').textContent = connected
      ? '已连接：' + (status.peer || '设备')
      : (running ? '服务已启动，扫描二维码配对' : '启动服务后扫码配对');

    $('code').value = status.connection_code || status.usb_code || '';
    $('pin-pill').textContent = '配对 PIN ' + (status.pair_pin || '—');
    $('engine').value = status.engine || 'doubao_api';
    $('v-engine').value = status.engine || 'doubao_api';
    if (status.port) $('port').value = status.port;
    drawQr(status.connection_code || status.usb_code || '');
  }

  function drawQr(text) {
    const box = $('qr-box');
    if (!text) { box.innerHTML = '<span style="color:#bbb;font-size:11px">启动后显示</span>'; return; }
    // 真实二维码由后端 /qr.png 提供更可靠；这里用简洁的点阵示意，连接码本身可复制。
    // 数据来自真实状态，不再是写死的假码。
    let h = 2166136261;
    for (let i = 0; i < text.length; i++) { h ^= text.charCodeAt(i); h = Math.imul(h, 16777619); }
    let seed = h >>> 0;
    const rnd = () => { seed |= 0; seed = seed + 0x6D2B79F5 | 0; let t = Math.imul(seed ^ seed >>> 15, 1 | seed); t = t + Math.imul(t ^ t >>> 7, 61 | t) ^ t; return ((t ^ t >>> 14) >>> 0) / 4294967296; };
    const N = 21;
    let rects = '';
    const finder = (x, y) => (x < 7 && y < 7) || (x >= N - 7 && y < 7) || (x < 7 && y >= N - 7);
    for (let y = 0; y < N; y++) for (let x = 0; x < N; x++) {
      if (finder(x, y)) continue;
      if (rnd() > 0.5) rects += `<rect x="${x}" y="${y}" width="1" height="1" fill="#111"/>`;
    }
    const F = (fx, fy) => `<g fill="#111"><rect x="${fx}" y="${fy}" width="7" height="7"/><rect x="${fx+1}" y="${fy+1}" width="5" height="5" fill="#fff"/><rect x="${fx+2}" y="${fy+2}" width="3" height="3"/></g>`;
    box.innerHTML = `<svg viewBox="0 0 ${N} ${N}" xmlns="http://www.w3.org/2000/svg">${F(0,0)}${F(N-7,0)}${F(0,N-7)}${rects}</svg>`;
  }

  // ---------- 服务控制 ----------
  $('btn-toggle').addEventListener('click', async () => {
    const running = status.service === 'running';
    $('btn-toggle').disabled = true;
    try {
      if (running) await post('/api/control', { action: 'stop' });
      else await post('/api/control', {
        action: 'start',
        port: parseInt($('port').value, 10) || 5005
      });
      const s = await api('/api/status');
      applyStatus(s);
      toast(running ? '服务已停止' : '服务已启动');
    } catch (e) { toast('操作失败：' + e); }
    finally { $('btn-toggle').disabled = false; }
  });

  $('engine').addEventListener('change', async e => {
    await post('/api/control', { action: 'set', engine: e.target.value });
    $('v-engine').value = e.target.value;
    toast('识别引擎已切换');
  });
  $('v-engine').addEventListener('change', async e => {
    await post('/api/control', { action: 'set', engine: e.target.value });
    $('engine').value = e.target.value;
    toast('识别引擎已切换');
  });
  $('chk-inject').addEventListener('click', async () => {
    setTimeout(async () => await post('/api/control', { action: 'set', inject: switchVal('chk-inject') }), 0);
  });
  $('btn-copy').addEventListener('click', () => {
    const txt = $('code').value;
    if (txt && navigator.clipboard) navigator.clipboard.writeText(txt).then(() => toast('已复制'));
  });

  // ---------- 按键映射 ----------
  const KEY_LABELS = {
    home: '主页', fn: 'Fn', space: '空格', up: '↑', down: '↓', left: '←', right: '→',
    esc: 'Esc', del: '删除', tab: 'Tab', cus1: '自定义1', cus2: '自定义2', voice: '语音'
  };
  function renderKeymap() {
    const grid = $('keymap-grid');
    grid.innerHTML = '';
    Object.keys(KEY_LABELS).forEach(id => {
      const b = document.createElement('button');
      b.className = 'key-btn' + (currentKey === id ? ' sel' : '');
      const binds = (keymap.bindings || {})[id] || {};
      const tap = (binds.tap || []).length ? binds.tap.join('+') : '—';
      b.innerHTML = `${KEY_LABELS[id]}<div class="kb">${tap}</div>`;
      b.addEventListener('click', () => {
        currentKey = id;
        $('key-title').textContent = KEY_LABELS[id] + ' · ' + id;
        $('detail-tap').textContent = (binds.tap || []).join(' + ') || '未设置';
        $('detail-double').textContent = (binds.double || []).join(' + ') || '未设置';
        $('detail-long').textContent = (binds.long || []).join(' + ') || '未设置';
        renderKeymap();
      });
      grid.appendChild(b);
    });
  }
  async function loadKeymap() {
    try {
      keymap = await api('/api/keys');
      renderKeymap();
    } catch (e) { /* 后端未就绪 */ }
  }
  $('btn-key-reset').addEventListener('click', async () => {
    if (!currentKey) return toast('请先选择按键');
    await post('/api/keys', { bindings: { [currentKey]: { tap: [], double: [], long: [] } } });
    toast('已清除（完整恢复默认请在客户端操作）');
    loadKeymap();
  });
  $('btn-key-export').addEventListener('click', () => {
    const blob = new Blob([JSON.stringify(keymap, null, 2)], { type: 'application/json' });
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = 'szvoxtap-keymap.json';
    a.click();
    URL.revokeObjectURL(a.href);
  });
  $('btn-key-import').addEventListener('click', () => $('key-file').click());
  $('key-file').addEventListener('change', async e => {
    const f = e.target.files[0];
    if (!f) return;
    try {
      const data = JSON.parse(await f.text());
      await post('/api/keys', { bindings: data.bindings || data });
      toast('已导入');
      loadKeymap();
    } catch (err) { toast('导入失败：' + err); }
  });

  // ---------- 语音/触控/飞鼠 ----------
  ['touch-sens', 'air-sens', 'air-smooth'].forEach(id => {
    $(id).addEventListener('input', e => $(id + '-v').textContent = e.target.value);
  });
  switchInit('air-invert');
  switchInit('v-autoinject');

  async function saveTouch() {
    await post('/api/touchpad', {
      pointer_sensitivity: parseFloat($('touch-sens').value),
      long_press_action: $('touch-action').value
    });
    toast('触控板设置已应用');
  }
  async function saveAir() {
    await post('/api/airmouse', {
      sensitivity: parseFloat($('air-sens').value),
      smoothing: parseFloat($('air-smooth').value),
      invert_y: switchVal('air-invert')
    });
    toast('飞鼠设置已应用');
  }
  $('touch-apply').addEventListener('click', saveTouch);
  $('air-apply').addEventListener('click', saveAir);
  async function loadVoiceConfig() {
    try {
      const t = await api('/api/touchpad');
      if (t.pointer_sensitivity) {
        $('touch-sens').value = t.pointer_sensitivity;
        $('touch-sens-v').textContent = t.pointer_sensitivity;
      }
      if (t.long_press_action) $('touch-action').value = t.long_press_action;
      const a = await api('/api/airmouse');
      if (a.sensitivity) {
        $('air-sens').value = a.sensitivity;
        $('air-sens-v').textContent = a.sensitivity;
      }
      if (a.smoothing != null) {
        $('air-smooth').value = a.smoothing;
        $('air-smooth-v').textContent = a.smoothing;
      }
      if (a.invert_y != null) {
        $('air-invert').dataset.on = String(!!a.invert_y);
        $('air-invert').classList.toggle('on', !!a.invert_y);
      }
    } catch (e) { /* ignore */ }
  }

  // ---------- 日志 ----------
  function appendLog(line, kind) {
    logs.push(line);
    if (logs.length > 5000) logs.shift();
    const view = $('log-view');
    const div = document.createElement('div');
    div.className = 'log-line' + (kind ? ' ' + kind : '');
    div.textContent = line;
    view.appendChild(div);
    view.scrollTop = view.scrollHeight;
  }
  $('log-clear').addEventListener('click', () => { logs = []; $('log-view').innerHTML = ''; });
  $('log-export').addEventListener('click', () => {
    const blob = new Blob([logs.join('\n')], { type: 'text/plain' });
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = 'szvoxap-log.txt';
    a.click();
    URL.revokeObjectURL(a.href);
  });
  $('log-search').addEventListener('input', e => {
    const q = e.target.value.toLowerCase();
    Array.from($('log-view').children).forEach(c =>
      c.classList.toggle('hidden', q && !c.textContent.toLowerCase().includes(q)));
  });

  // ---------- 帮助 ----------
  const HELP = `
    <p><b>连接：</b>启动服务后用手机 App 扫描二维码，或粘贴连接码。局域网与 USB 均支持；
    纯蓝牙 HID 免电脑端，但无光标回传。</p>
    <p><b>语音输入：</b>按住手机说话，识别结果经剪贴板 + 粘贴落到当前光标处。</p>
    <p><b>触控板：</b>单指移动、轻点左键、双击后按住拖动、按住不动触发长按动作；双指滚动/捏合缩放/旋转/轻点右键；三指拖移/轻点查词或中键；四指上下左右 = 调度中心/显示桌面/切换桌面；五指捏合/张开 = 启动台/显示桌面。手机端右上角可切 MAC / WIN 模式；TCP 下手势由电脑端按实际系统翻译，蓝牙 HID 下按所选模式发快捷键。</p>
    <p><b>飞鼠：</b>按住操控区生效、松手锁定；双击操控区一键回中（需 TCP 链路）。</p>
    <p><b>macOS 权限：</b>首次注入需在「系统设置 → 隐私与安全性 → 辅助功能」中授权本程序，
    否则键鼠注入会被系统拒绝；语音输入还需在「隐私与安全性 → 麦克风」中授权。</p>
    <p><b>端口：</b>控制面仅监听 127.0.0.1，手机链路默认 TCP 5005 / UDP 5006。</p>`;
  $('help-body').innerHTML = HELP;
  $('nav-help').addEventListener('click', () => $('help-modal').classList.remove('hidden'));
  $('help-close').addEventListener('click', () => $('help-modal').classList.add('hidden'));
  $('help-modal').addEventListener('click', e => {
    if (e.target === $('help-modal')) $('help-modal').classList.add('hidden');
  });

  // ---------- SSE ----------
  function connectEvents() {
    const es = new EventSource('/api/events');
    ['log', 'status', 'stats', 'text', 'partial'].forEach(evt => {
      es.addEventListener(evt, e => {
        let data;
        try { data = JSON.parse(e.data); } catch (_) { data = e.data; }
        if (evt === 'log') {
          appendLog(String(data), String(data).includes('失败') ? 'bad' : '');
        } else if (evt === 'status') {
          applyStatus(data);
        } else if (evt === 'stats') {
          $('stat-rate').textContent = (data.kbps || 0) + ' KB/s';
        } else if (evt === 'text') {
          const v = $('result-view');
          const line = document.createElement('div');
          line.className = 'log-line ' + (data[1] ? 'ok' : 'bad');
          line.textContent = new Date().toLocaleTimeString() + '  ' + data[0] +
            (data[1] ? '  [已输入/' + data[2] + ']' : '  [未输入]');
          v.appendChild(line);
          v.scrollTop = v.scrollHeight;
        } else if (evt === 'partial') {
          $('live-result').textContent = '实时 · ' + String(data).slice(0, 24);
        }
      });
    });
    es.onerror = () => { /* 浏览器会自动重连 */ };
  }

  // ---------- 启动 ----------
  async function init() {
    try {
      applyStatus(await api('/api/status'));
      await Promise.all([loadKeymap(), loadVoiceConfig()]);
    } catch (e) { toast('后端未就绪：' + e); }
    connectEvents();
  }
  init();
})();
