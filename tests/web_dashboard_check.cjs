const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

// Ejecuta el script real del panel, con fetch, DOM y Chart de prueba.
const html = fs.readFileSync(0, 'utf8');
const script = html.match(/<script>\s*([\s\S]*?)<\/script>/)?.[1];
assert.ok(script && html.includes('id="refreshNotice"'));

const nodes = new Map();
const charts = [];
const live = {
  status: 'Estado de prueba',
  calendar: {},
  decision: { action: 'Esperar', score: 50 },
  market: { VIX: 18, Yield_Curve_Spread: 0.25 },
  rotation: {},
};
const fixtures = {
  '/api/live': live,
  '/api/history': { score_timeline: [] },
  '/api/paper': { portfolio: { current_value: 100 } },
  '/api/track-record': { message: 'Sin historial de prueba' },
};
let liveFailure;
let scheduledRefresh;
let initialRefresh;
const ctx = {
  fetch: async path => {
    const failure = path === '/api/live' ? liveFailure : undefined;
    if (failure instanceof Error) throw failure;
    return failure
      ? { ok: false, status: failure.status, json: async () => failure.body }
      : { ok: true, status: 200, json: async () => fixtures[path] };
  },
  document: {
    getElementById(id) {
      if (!nodes.has(id)) nodes.set(id, { id, textContent: id === 'status' ? '—' : '' });
      return nodes.get(id);
    },
  },
  Chart: class {
    constructor(element, config) {
      this.id = element.id;
      this.data = config.data;
      charts.push(this);
    }
    update() {}
  },
  setInterval(fn) { scheduledRefresh = fn; },
};

// La asignación permite esperar la lectura inicial sin arrancar intervalos reales.
const context = vm.createContext(ctx);
vm.runInContext(script.replace(/\brefresh\(\);(?=\s*setInterval)/, 'globalThis.initialRefresh = refresh();'), context);
initialRefresh = context.initialRefresh;

async function run() {
  await initialRefresh;
  const vix = charts.find(chart => chart.id === 'vixChart');
  assert.equal(nodes.get('status').textContent, 'Estado de prueba');
  assert.equal(nodes.get('score').textContent, 'Score 50/100');
  assert.equal(vix.data.datasets[0].data.length, 1);

  liveFailure = { status: 503, body: { error: 'snapshot_busy', retry_after_seconds: 10 } };
  await scheduledRefresh();
  assert.match(nodes.get('refreshNotice').textContent, /Motor ocupado/);
  assert.equal(nodes.get('status').textContent, 'Estado de prueba');
  assert.equal(nodes.get('score').textContent, 'Score 50/100');
  assert.equal(vix.data.datasets[0].data.length, 1);

  for (const failure of [
    { status: 504, body: { error: 'snapshot_timeout' } },
    new Error('desconexión de prueba'),
  ]) {
    liveFailure = failure;
    await scheduledRefresh();
    assert.match(nodes.get('refreshNotice').textContent, /No se pudo actualizar/);
    assert.equal(nodes.get('status').textContent, 'Estado de prueba');
    assert.equal(vix.data.datasets[0].data.length, 1);
  }

  liveFailure = undefined;
  live.decision.score = 51;
  await scheduledRefresh();
  assert.equal(nodes.get('score').textContent, 'Score 51/100');
  assert.equal(nodes.get('refreshNotice').textContent, '');
  assert.equal(vix.data.datasets[0].data.length, 2);
}

run().catch(error => {
  process.stderr.write(error.stack + '\n');
  process.exitCode = 1;
});
