const state = {
  value: null,
  listeners: [],
};

async function fetchState() {
  const response = await fetch('/api/state', { cache: 'no-store' });
  state.value = await response.json();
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
    state.listeners.forEach((listener) => listener(state.value));
  };
  events.onerror = () => {
    events.close();
    setTimeout(startEvents, 1500);
  };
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
    if (!response.ok) throw new Error(value.error || '请求失败');
    return value;
  });
}
