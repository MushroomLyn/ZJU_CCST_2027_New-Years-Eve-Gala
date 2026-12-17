const state = {
  value: null,
  listeners: [],
  eventVersion: 0,
};

async function fetchState({ signal, skipUnchanged = false } = {}) {
  const eventVersion = state.eventVersion;
  const response = await fetch('/api/state', { cache: 'no-store', signal });
  if (!response.ok) throw new Error('暂时无法获取现场状态');
  const value = await response.json();
  if (eventVersion !== state.eventVersion) return state.value;
  if (skipUnchanged && JSON.stringify(value) === JSON.stringify(state.value)) return state.value;
  state.value = value;
  state.listeners.forEach((listener) => listener(state.value));
  return state.value;
}

function subscribe(listener) {
  state.listeners.push(listener);
  return () => {
    state.listeners = state.listeners.filter((item) => item !== listener);
  };
}

function startEvents() {
  const events = new EventSource('/api/events');
  events.onmessage = (event) => {
    state.value = JSON.parse(event.data);
    state.eventVersion += 1;
    state.listeners.forEach((listener) => listener(state.value));
  };
  events.onerror = () => {
    events.close();
    setTimeout(startEvents, 1500);
  };
}

function startScreenUpdates() {
  async function refresh() {
    const request = new AbortController();
    const timeout = setTimeout(() => request.abort(), 3000);
    try {
      await fetchState({ signal: request.signal, skipUnchanged: true });
    } catch (_) {
      // Keep showing the latest state while waiting for a successful update.
    } finally {
      clearTimeout(timeout);
      setTimeout(refresh, 2000);
    }
  }
  refresh();
  startEvents();
}

function qrUrl(target, { dark = '000000', light = 'ffffff', margin = 4 } = {}) {
  const code = qrcode(0, 'M');
  code.addData(target);
  code.make();
  const count = code.getModuleCount();
  const size = count + margin * 2;
  const cells = [];
  for (let row = 0; row < count; row++) {
    for (let col = 0; col < count; col++) {
      if (code.isDark(row, col)) cells.push(`M${col + margin},${row + margin}h1v1h-1z`);
    }
  }
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="640" height="640" viewBox="0 0 ${size} ${size}" shape-rendering="crispEdges"><path fill="#${light}" d="M0,0h${size}v${size}H0z"/><path fill="#${dark}" d="${cells.join('')}"/></svg>`;
  return 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(svg);
}

function api(path, options = {}) {
  return fetch(path, {
    headers: { 'Content-Type': 'application/json', ...(options.headers || {}) },
    ...options,
  }).then(async (response) => {
    const value = await response.json();
    if (!response.ok) throw Object.assign(new Error(value.error || '请求失败'), { status: response.status });
    return value;
  });
}

function createPresenceQr(headers, render, endpoint = '/api/screen/presence') {
  let current = null;
  let refreshTimer;
  let expiryTimer;

  async function refresh(context) {
    const request = new AbortController();
    context.request = request;
    const startedAt = performance.now();
    const timeout = setTimeout(() => request.abort(), 6000);
    let nextDelay = 1800;
    try {
      const query = context.scope.startsWith('game')
        ? `scope=${context.scope}` : `round=${context.scope.slice(5)}`;
      const value = await api(`${endpoint}?${query}`, {
        headers, cache: 'no-store', signal: request.signal,
      });
      if (current !== context) return;

      const validMs = (value.expires_in ?? 30) * 1000 - (performance.now() - startedAt);
      if (validMs <= 0) return;
      clearTimeout(expiryTimer);
      context.hasCode = true;
      render(context.scope, location.origin + value.path);
      expiryTimer = setTimeout(() => {
        if (current !== context) return;
        context.hasCode = false;
        render(context.scope, '', '二维码正在刷新，请稍候');
      }, validMs);
      nextDelay = Math.max(500, value.refresh_after * 1000 + 250);
    } catch (error) {
      if (current !== context) return;
      if (!context.hasCode) {
        render(context.scope, '', error.status === 401 ? error.message : '二维码连接暂时不稳定，正在重试');
      }
      if (error.status === 401) nextDelay = null;
    } finally {
      clearTimeout(timeout);
      if (current === context && nextDelay !== null) {
        refreshTimer = setTimeout(() => refresh(context), nextDelay);
      }
    }
  }

  return (scope, runId = '') => {
    if ((!scope && !current) || (current?.scope === scope && current.runId === runId)) return;
    current?.request?.abort();
    clearTimeout(refreshTimer);
    clearTimeout(expiryTimer);
    current = scope ? { scope, runId, hasCode: false } : null;
    render(scope, '', scope ? '正在生成现场二维码…' : '扫码暂未开放');
    if (current) refresh(current);
  };
}

async function checkinWithRetry(body) {
  for (const delay of [0, 600, 1400]) {
    if (delay) await new Promise((resolve) => setTimeout(resolve, delay + Math.random() * 300));
    const request = new AbortController();
    const timeout = setTimeout(() => request.abort(), 5000);
    try {
      return await api('/api/presence/checkin', {
        method: 'POST', body: JSON.stringify(body), signal: request.signal,
      });
    } catch (error) {
      if ((error.status && error.status < 500) || delay === 1400) throw error;
    } finally {
      clearTimeout(timeout);
    }
  }
}

function checkinFailure(error) {
  if (error.status === 403) {
    return { button: '二维码已过期，请重新扫描', message: error.message };
  }
  if (error.status === 409) {
    return { button: '本环节暂未开放扫码', message: error.message };
  }
  return { button: '验证失败，请刷新重试', message: '连接暂时不稳定，请刷新页面重试。' };
}
