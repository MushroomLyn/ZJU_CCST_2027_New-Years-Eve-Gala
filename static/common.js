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

function qrUrl(target) {
  return `https://quickchart.io/qr?text=${encodeURIComponent(target)}&size=520&margin=2`;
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
