/* Simulation screen (SPEC Addendum 3): watch the simulated fleet and the research sweeps run, and set their speed.
   Adds its own page through TW.registerScreen. Uses /api/sim/*, /api/research/* and the `sim`, `research` and `position`
   WebSocket topics. Read-only as far as trading goes: nothing here can place an order. */
(function () {
  'use strict';
  const SPEEDS = [1, 2, 5, 10, 20, 30, 60, 120, 200, 300, 450, 600];
  const TRAILS = {6: '6 hours', 24: '1 day', 72: '3 days', 168: '7 days', 336: '14 days'};
  const GRIDS = {default: 'Default', wide: 'Wide'};
  const SCENARIOS = {sim: 'Simulated fleet', stress: 'Stress', bootstrap: 'Reshuffled real prices'};
  const CAP = 2000, DRAWN = 300, KEEP_RUNS = 60, KEEP_LOG = 200;   // trail points stored and drawn per vessel, curves, log lines
  const INK = {laden: '#C00000', ballast: '#008080', other: '#4A4A4A', run: '#1084D0', hold: '#C04A00', pick: '#000000', grid: '#DFDFDF', zero: '#808080'};
  const CSS = `.tw-sim{color:#000;font:1rem/1.4 Tahoma,Verdana,"MS Sans Serif","Segoe UI",sans-serif;background:#F0F0F0;padding:8px;display:grid;gap:8px;grid-template-columns:15.5em minmax(0,1fr) 22em;align-items:start}
.tw-sim *{box-sizing:border-box;border-radius:0}.tw-sim [hidden]{display:none!important}
.tw-sim>.warn,.tw-sim>.log{grid-column:1/-1}.tw-sim .warn{background:#FFB000;padding:4px 9px}
.tw-sim .col{display:flex;flex-direction:column;gap:8px;min-width:0}
.tw-sim .group{background:#C0C0C0;border:2px solid;border-color:#fff #808080 #808080 #fff;padding:7px 9px;min-width:0}
.tw-sim .rows{display:flex;flex-direction:column;gap:6px}.tw-sim h3{font-size:1rem;margin:0}
.tw-sim .bar{display:flex;flex-wrap:wrap;gap:5px 8px;align-items:center}.tw-sim label{display:flex;align-items:center;gap:6px}.tw-sim .field{justify-content:space-between}
.tw-sim input[type=number],.tw-sim select{font:inherit;color:#000;background:#fff;border:2px solid;border-color:#808080 #fff #fff #808080;padding:2px 4px;height:auto;min-width:0;max-width:100%}
.tw-sim input[type=number]{width:6em}.tw-sim input[type=range]{width:100%;height:1.6rem;margin:0;accent-color:#000080}
.tw-sim button{font:inherit;color:#000;background:#C0C0C0;border:2px solid;border-color:#fff #808080 #808080 #fff;padding:2px 10px;min-width:0}
.tw-sim button:active:enabled,.tw-sim button[aria-pressed=true]{border-color:#808080 #fff #fff #808080}.tw-sim button:disabled,.tw-sim :disabled+span{color:#4A4A4A}
.tw-sim :focus-visible{outline:2px solid #000080;outline-offset:1px}
.tw-sim dl{margin:0;display:grid;grid-template-columns:auto 1fr;gap:2px 8px}.tw-sim dd{margin:0;text-align:right;font-weight:bold;font-variant-numeric:tabular-nums;overflow-wrap:anywhere}
.tw-sim .note{background:#fff;border:2px solid #C00000;padding:4px 8px}.tw-sim .muted{color:#4A4A4A}.tw-sim .group .muted{color:#333}
.tw-sim progress{width:100%;height:1.2em;accent-color:#000080}
.tw-sim .well{background:#fff;border:2px solid;border-color:#808080 #fff #fff #808080;position:relative;min-width:0}
.tw-sim .map{height:max(230px,calc(100vh - 41rem));overflow:hidden}.tw-sim .plot{height:190px}
.tw-sim .plot canvas{position:absolute;inset:0;width:100%;height:100%;cursor:crosshair}
.tw-sim .key{display:flex;flex-wrap:wrap;gap:2px 14px}.tw-sim .key span{display:inline-flex;align-items:center;gap:5px}.tw-sim .key i{width:20px;border-top:3px solid}
.tw-sim table{border-collapse:collapse;width:100%;font-size:1rem}.tw-sim th{text-align:right;font-weight:bold;background:#C0C0C0;padding:3px 2px}.tw-sim td{text-align:right;padding:3px 2px;border-top:1px solid #DFDFDF;font-variant-numeric:tabular-nums;white-space:nowrap}
.tw-sim th:first-child,.tw-sim td:first-child{text-align:left}.tw-sim td button{all:unset;cursor:pointer;color:#000080;text-decoration:underline}.tw-sim td button:focus-visible{outline:2px solid #000080}
.tw-sim tr.on td{background:#000080;color:#fff}.tw-sim tr.on td button{color:#fff}
.tw-sim pre,.tw-sim ol{margin:0;padding:5px 8px;overflow:auto;font:1rem/1.4 "Courier New","Lucida Console",monospace;white-space:pre-wrap;overflow-wrap:anywhere}
.tw-sim pre{max-height:15rem}.tw-sim ol{height:7.5rem;list-style:none;background:#000;color:#33FF33;border:2px solid;border-color:#808080 #fff #fff #808080}
@media(max-width:1100px){.tw-sim{grid-template-columns:15.5em minmax(0,1fr)}.tw-sim>.results{grid-column:1/-1}}
@media(max-width:800px){.tw-sim{grid-template-columns:minmax(0,1fr)}}`;

  const h = (tag, attrs, ...kids) => {
    const e = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (k.startsWith('on')) e.addEventListener(k.slice(2), v);
      else if (v === true) e.setAttribute(k, '');
      else if (v !== false && v != null) e.setAttribute(k, v);
    }
    e.append(...kids.flat(2).filter(k => k != null));
    return e;
  };
  const obj = v => v !== null && typeof v === 'object' && !Array.isArray(v) ? v : {};
  const num = v => v === null || v === '' || typeof v === 'boolean' || !Number.isFinite(+v) ? null : +v;
  const first = (o, keys) => { for (const k of keys) { const v = num(o[k] ?? null); if (v != null) return v; } return null; };
  const pct = (v, sign) => v == null ? 'n/a' : `${sign && v > 0 ? '+' : ''}${(v * 100).toFixed(1)}%`.replace(/^-0\.0%$/, '0.0%');
  const words = o => Object.entries(obj(o)).filter(([k]) => k !== 'weights' || !obj(o).weights_profile).map(([k, v]) => `${k.replace(/_/g, ' ')} ${v !== null && typeof v === 'object' ? JSON.stringify(v) : v}`).join(', ');
  const ms = v => typeof v === 'number' ? (v < 1e11 ? v * 1000 : v) : Date.parse(v);
  const stamp = t => Number.isFinite(t) ? new Date(t).toISOString().slice(0, 16).replace('T', ' ') + ' UTC' : 'n/a';
  const span = s => s == null ? 'n/a' : s < 90 ? `${Math.round(s)} s` : s < 5400 ? `${Math.round(s / 60)} min` : `${(s / 3600).toFixed(1)} h`;

  /* Kept while you visit other screens, so coming back does not lose the trails, curves or settings. */
  const want = {grid: 'default', runs: 200, days: 120, jobs: 2, scenarios: new Set(['sim']), hours: '24', follow: ''};
  const trails = new Map();    // mmsi -> [{t, u, v, laden}] with u, v in 0..1 Web Mercator
  const runs = new Map();      // run_id -> {id, scenario, params, metrics, curve, hold}
  const lines = [];
  let S = null, visit = 0, bench = null;   // bench: holding USO, sent when a sweep starts

  function log(text) {
    lines.push(`${new Date().toISOString().slice(11, 19)}  ${text}`);
    if (lines.length > KEEP_LOG) lines.shift();
    if (S) showLog(S);
  }
  function showLog(s) { const end = s.log.scrollHeight - s.log.scrollTop - s.log.clientHeight < 60; s.log.replaceChildren(...lines.map(t => h('li', {}, t))); if (end) s.log.scrollTop = s.log.scrollHeight; }

  /* ---------- server ---------- */
  /** `missing` means this version of the app has no such route (the static file server answers 404, or 405 to a POST). */
  async function call(path, body) {
    const r = await fetch(path, body ? {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)} : undefined);
    const d = await r.json().catch(() => ({}));
    if (r.status === 405 || (r.status === 404 && (typeof d.detail !== 'string' || d.detail === 'Not Found'))) return {missing: true};
    if (!r.ok) throw new Error(typeof d.detail === 'string' ? d.detail : Array.isArray(d.detail) && d.detail[0] ? `${(d.detail[0].loc || []).slice(1).join(' ')}: ${d.detail[0].msg}` : `Request failed (${r.status})`);
    return d;
  }
  async function send(side, path, body, said) {
    const s = S;
    try {
      const d = await call(path, body);
      if (S !== s) return;
      if (d.missing) s.has[side] = false;
      else { fail(s); log(said); }
      await poll(true);
      return !d.missing;
    } catch (e) { if (S === s) { fail(s, `That did not work. ${e.message}`); log(`Refused: ${e.message}`); } }
  }
  const fail = (s, text) => { s.err.hidden = !text; s.err.textContent = text || ''; };

  /** Status every 3 s while a sweep runs, every 9 s otherwise, every 30 s for a side whose routes are missing. */
  async function poll(now) {
    const s = S;
    if (!s) return;
    const n = now === true ? 0 : ++s.ticks;
    const ask = async (side, path, every, use) => {
      if (n % (s.has[side] === false ? 10 : every)) return;
      try {
        const d = await call(path);
        if (S !== s) return;
        s.has[side] = !d.missing;
        if (!d.missing) use(d);
        if (s.offline) { s.offline = false; fail(s); }
      } catch (e) { if (S === s) { s.offline = true; fail(s, `Could not reach the app. ${e.message}`); } }
    };
    await Promise.all([ask('sim', '/api/sim/status', 3, d => { useSim(s, d); }), ask('research', '/api/research/status', s.job.running ? 1 : 3, d => { s.job = {paused: d.running && s.job.paused, ...d}; })]);
    if (S === s) render();
  }
  async function loadHistory(s) {
    try {
      const [sum, past] = await Promise.all([call('/api/research/summary'), call('/api/research/runs?limit=200')]);
      if (S !== s) return;
      s.brief.textContent = sum.missing ? 'The findings are not in this version of the app yet.' : plainBrief(typeof sum.brief === 'string' ? sum.brief : '') || 'No findings have been written yet.';
      for (const r of (past.runs || []).slice().reverse()) if (obj(r).metrics && !(runs.get(String(r.run_id ?? r.id)) || {}).curve) addRun(r);
      render();
    } catch (e) { if (S === s) s.brief.textContent = `Could not load the findings. ${e.message}`; }
  }

  /* The brief is written as markdown for the repo; on screen it reads as plain text: no #, **, backticks or file paths. */
  function plainBrief(text) {
    const isPath = l => /^\s*(?:[-*]\s*)?`?(?:data\/|docs\/|tankerwatch\/|KNOWLEDGE\.md|knowledge\.json|BRIEF\.md)/.test(l) || /git-ignored|proprietary/i.test(l);
    return String(text || '').split('\n').filter(l => !isPath(l))
      .map(l => l.replace(/^\s*#{1,6}\s*/, '').replace(/\*\*/g, '').replace(/`+/g, '').replace(/^\s*[-*]\s+/, '• '))
      .join('\n').replace(/\n{3,}/g, '\n\n').trim();
  }
  function useSim(s, d) {
    const t = ms(d.sim_time), at = performance.now(), was = s.clock;
    // Report the pace actually measured between two clock readings, not just the number asked for.
    if (Number.isFinite(t) && was && was.factor === d.factor && !d.paused && at - was.at > 1500) { s.pace = (t - was.t) / (at - was.at); s.clock = {t, at, factor: d.factor}; }
    else if (Number.isFinite(t) && (!was || was.factor !== d.factor || d.paused)) { s.clock = {t, at, factor: d.factor}; s.pace = null; }
    if (num(d.measured_sim_s_per_real_s) != null) s.pace = +d.measured_sim_s_per_real_s;
    s.sim = {...s.sim, ...d};
  }

  /* ---------- runs ---------- */
  function curve(raw) {
    const pts = (Array.isArray(raw) ? raw : []).map(p => [typeof p[0] === 'number' ? p[0] : Date.parse(p[0]), num(p[1])]).filter(p => Number.isFinite(p[0]) && p[1] != null);
    if (pts.length < 2 || !(pts[0][1] > 0)) return null;
    const day = Math.abs(pts[pts.length - 1][0]) > 1e11 ? 864e5 : Math.abs(pts[pts.length - 1][0]) > 1e8 ? 86400 : 1;   // ms, seconds, or already days
    return pts.map(([t, v]) => [(t - pts[0][0]) / day, v / pts[0][1] - 1]);
  }
  function addRun(r) {
    const m = {...r, ...obj(r.metrics)}, id = String(r.run_id ?? r.id ?? `${r.scenario || 'run'} ${r.seed ?? runs.size + 1}`);
    const ret = first(m, ['total_return', 'return', 'ret']), vs = first(m, ['vs_benchmark', 'vs_uso', 'excess_return']);
    const bench = first(m, ['benchmark_return', 'uso_return', 'buy_hold_return']);
    const dd = first(m, ['max_drawdown', 'drawdown', 'max_dd']);
    const flight = (S && Array.isArray(S.job.current) ? S.job.current : []).find(c => String(c.run_id) === id);
    runs.delete(id);      // re-added at the end: insertion order is age
    runs.set(id, {id, scenario: typeof r.scenario === 'string' ? r.scenario : String(obj(r.scenario).kind || ''), params: r.params || (flight && flight.params), ret, dd: dd == null ? null : Math.abs(dd), sharpe: first(m, ['sharpe']),
      vs: vs ?? (ret != null && bench != null ? ret - bench : null), curve: curve(r.equity), hold: curve(r.benchmark)});
    if (runs.size > 5000) runs.delete(runs.keys().next().value);
    return runs.get(id);
  }
  /** The latest runs, plus the chosen one however old it is. */
  const drawn = () => { const all = [...runs.values()].filter(r => r.curve), cut = all.length - KEEP_RUNS; return all.filter((r, i) => i >= cut || (S && r.id === S.pick)); };
  const board = () => [...runs.values()].filter(r => r.vs != null).sort((a, b) => b.vs - a.vs);

  function onWs(topic, data) {
    const s = S;
    if (!s || !data) return;
    if (topic === 'position') for (const p of Array.isArray(data) ? data : [data]) { const v = window.TW.store.vessels.get(Number(p.mmsi)); addPoint(p, v && v.state); s.stale = true; }
    else if (topic === 'sim') { s.has.sim = true; if (s.sim.paused !== undefined && !!s.sim.paused !== !!data.paused) log(data.paused ? 'Fleet paused.' : 'Fleet running.'); useSim(s, data); s.dirty = true; }
    else if (topic === 'research') {
      s.has.research = true; s.dirty = true;
      if (data.event === 'sweep_started') { bench = curve(data.benchmark); log(`Sweep started: ${data.total ?? 'n/a'} runs.`); poll(true); }
      else if (data.event === 'run_done') {
        // fast sweeps batch several runs into one message: this one, and the others under `runs`
        for (const d of [data, ...(Array.isArray(data.runs) ? data.runs : [])]) {
          const r = addRun(d);
          log(`Run ${r.id} (${SCENARIOS[r.scenario] || r.scenario || 'unnamed'}): return ${pct(r.ret, true)}, against holding USO ${pct(r.vs, true)}, worst drop ${pct(r.dd)}`);
        }
        if (num(data.done) != null) Object.assign(s.job, {done: data.done, total: data.total, rate_per_min: data.rate_per_min, eta_s: data.eta_s});
      } else if (data.event === 'finished' || data.event === 'stopped') { log(`Sweep ${data.event}: ${data.done ?? 'n/a'} of ${data.total ?? 'n/a'} runs.`); loadHistory(s); poll(true); }
      else if (data.event === 'paused' || data.event === 'resumed') { log(`Sweep ${data.event}.`); poll(true); }
      else if (data.event === 'error') { const t = `The sweep had a problem. ${data.message || ''}`; fail(s, t); log(t); }
    }
  }

  /* ---------- trails ---------- */
  function addPoint(p, state) {
    const lat = num(p.lat), lon = num(p.lon), t = ms(p.ts), id = Number(p.mmsi);
    if (lat == null || lon == null || Math.abs(lat) > 85 || !Number.isFinite(t)) return;
    let list = trails.get(id);
    if (!list) trails.set(id, list = []);
    if (list.length && t <= list[list.length - 1].t) return;
    const sin = Math.sin(lat * Math.PI / 180);
    list.push({t, visit, u: lon / 360 + .5, v: .5 - Math.log((1 + sin) / (1 - sin)) / (4 * Math.PI), kind: state === 'laden' || state === 'ballast' ? state : 'other'});
    if (list.length > CAP) list.splice(0, list.length - CAP);
  }
  async function follow(mmsi) {
    const s = S;
    want.follow = mmsi; s.stale = true;
    if (!mmsi) return;
    const id = Number(mmsi), v = window.TW.store.vessels.get(id), map = window.TWMap && window.TWMap.getMap();
    if (v && map) map.setView([v.lat, v.lon], Math.max(map.getZoom(), 4), {animate: false});
    try {
      const past = await call(`/api/vessels/${id}/track?hours=336&limit=2000`);
      const mine = trails.get(id) || [], state = v && v.state;
      trails.set(id, []);
      for (const p of Array.isArray(past) ? past : []) addPoint(p, 'past');     // the stored track does not say laden or ballast
      for (const p of mine) { const list = trails.get(id); while (list.length && list[list.length - 1].t >= mine[0].t) list.pop(); break; }
      trails.get(id).push(...mine);
      if (S === s) { s.stale = true; log(`Following ${(v && v.name) || id}${state ? `, ${state}` : ''}.`); }
    } catch (e) { if (S === s) fail(s, `Could not load that vessel's track. ${e.message}`); }
  }
  function layer(s) {
    const map = window.TWMap && window.TWMap.getMap && window.TWMap.getMap();
    if (!map || !window.L) return;
    const pane = map.getPane('tw-sim-trails') || map.createPane('tw-sim-trails');
    pane.style.zIndex = 445; pane.style.pointerEvents = 'none';
    const c = h('canvas', {style: 'position:absolute'}), draw = () => drawTrails(s), hide = () => { c.style.visibility = 'hidden'; };
    pane.append(c); s.map = map; s.trail = c;
    map.on('moveend zoomend resize viewreset', draw); map.on('zoomstart', hide);
    s.offMap = () => { map.off('moveend zoomend resize viewreset', draw); map.off('zoomstart', hide); c.remove(); };
  }
  function drawTrails(s) {
    const {map, trail: c} = s;
    if (!map) return;
    const {x: W, y: H} = map.getSize(), dpr = window.devicePixelRatio || 1;
    if (!W || !H) return;
    if (c.width !== Math.round(W * dpr) || c.height !== Math.round(H * dpr)) { c.width = Math.round(W * dpr); c.height = Math.round(H * dpr); c.style.width = `${W}px`; c.style.height = `${H}px`; }
    window.L.DomUtil.setPosition(c, map.containerPointToLayerPoint([0, 0]));
    c.style.visibility = '';
    const g = c.getContext('2d'), size = 256 * 2 ** map.getZoom(), org = map.getPixelBounds().min, mid = (org.x + W / 2) / size, pinned = Number(want.follow) || null;
    g.setTransform(dpr, 0, 0, dpr, 0, 0); g.clearRect(0, 0, W, H); g.lineJoin = 'round';
    let last = 0;
    for (const l of trails.values()) last = Math.max(last, l[l.length - 1] ? l[l.length - 1].t : 0);
    const from = last - want.hours * 3600e3, paths = {};
    for (const [id, list] of trails) {
      let i = 0;
      while (i < list.length && list[i].t < from) i++;
      const jump = Math.max(1, Math.ceil((list.length - i) / (id === pinned ? CAP : DRAWN)));
      let prev = null;
      for (; i < list.length; i = i === list.length - 1 ? list.length : Math.min(i + jump, list.length - 1)) {
        const p = list[i], u = p.u + Math.round(mid - p.u), x = u * size - org.x, y = p.v * size - org.y;   // the world copy nearest the middle
        if (prev && prev.visit === p.visit && Math.abs(u - prev.u) < .5 && (x > -50 || prev.x > -50) && (x < W + 50 || prev.x < W + 50)) {
          const key = (id === pinned ? 'pin ' : 'all ') + p.kind, path = paths[key] || (paths[key] = new Path2D());
          path.moveTo(prev.x, prev.y); path.lineTo(x, y);
        }
        prev = {u, x, y, visit: p.visit};
      }
    }
    for (const who of ['all ', 'pin ']) for (const under of [true, false]) for (const kind of ['other', 'ballast', 'laden']) {
      const path = paths[who + kind], pin = who === 'pin ';
      if (!path) continue;
      g.strokeStyle = under ? '#FFFFFF' : INK[kind]; g.lineWidth = (pin ? 3.5 : pinned ? 1 : 1.3) + (under ? 2 : 0);   // unpinned trails: thinner, never faded   // white edge: teal would vanish on the sea
      g.stroke(path);
    }
    g.globalAlpha = 1;
    const at = pinned && (trails.get(pinned) || []).slice(-1)[0];
    if (at) for (const [color, width] of [['#FFFFFF', 5], ['#000000', 2]]) {     // ring the followed vessel
      g.strokeStyle = color; g.lineWidth = width; g.beginPath(); g.arc((at.u + Math.round(mid - at.u)) * size - org.x, at.v * size - org.y, 11, 0, 7); g.stroke();
    }
  }

  /* ---------- equity curves ---------- */
  function paint() {
    const s = S, c = s && s.canvas, W = c && c.clientWidth, H = c && c.clientHeight;
    if (!W || !H) return;
    const dpr = window.devicePixelRatio || 1, g = c.getContext('2d'), em = parseFloat(getComputedStyle(document.documentElement).fontSize) || 13.5;
    if (c.width !== Math.round(W * dpr) || c.height !== Math.round(H * dpr)) { c.width = Math.round(W * dpr); c.height = Math.round(H * dpr); }
    g.setTransform(dpr, 0, 0, dpr, 0, 0); g.clearRect(0, 0, W, H);
    g.font = `${em}px Tahoma, Verdana, sans-serif`; g.fillStyle = '#000'; g.lineJoin = 'round';
    const list = drawn(), on = list.find(r => r.id === (s.hover || s.pick));
    if (!list.length && !bench) { s.geo = null; g.textAlign = 'center'; g.fillText('Runs that finish while this page is open draw their line here.', W / 2, H / 2); return; }
    let lo = -.02, hi = .02, days = 1;
    const shown = on || list[list.length - 1] || {curve: bench, hold: bench};
    for (const r of list.length ? list : [shown]) for (const l of [r.curve, r.hold || []]) for (const [d, v] of l) { lo = Math.min(lo, v); hi = Math.max(hi, v); days = Math.max(days, d); }
    const end = holdEnd(shown), lastDay = shown.curve[shown.curve.length - 1][0];
    if (end != null) { lo = Math.min(lo, end); hi = Math.max(hi, end); }
    const rough = (hi - lo) / 4, mag = 10 ** Math.floor(Math.log10(rough)), tick = [1, 2, 5, 10].map(m => m * mag).find(m => m >= rough);
    lo = Math.floor(lo / tick) * tick; hi = Math.ceil(hi / tick) * tick;
    const left = 4.2 * em, top = .8 * em, w = W - left - 1.4 * em, ht = H - top - 1.9 * em, X = d => left + d / days * w, Y = v => top + (hi - v) / (hi - lo) * ht;
    s.geo = {list, X, Y};
    g.textAlign = 'right'; g.textBaseline = 'middle'; g.lineWidth = 1;
    for (let i = Math.round(lo / tick); i * tick <= hi + tick / 2; i++) {
      const y = Math.round(Y(i * tick)) + .5;
      g.strokeStyle = i ? INK.grid : INK.zero; g.beginPath(); g.moveTo(left, y); g.lineTo(left + w, y); g.stroke();
      g.fillText(`${i > 0 ? '+' : ''}${+(i * tick * 100).toFixed(2)}%`, left - 5, y);
    }
    g.textBaseline = 'top'; g.textAlign = 'center';
    for (let i = 0; i <= 4; i++) g.fillText(i ? Math.round(days * i / 4) : 'Day 0', X(days * i / 4), top + ht + 4);
    const line = (pts, color, width, alpha) => { g.strokeStyle = color; g.lineWidth = width; g.globalAlpha = alpha; g.beginPath(); for (const [d, v] of pts) g.lineTo(X(d), Y(v)); g.stroke(); g.globalAlpha = 1; };
    list.forEach((r, i) => { const last = i === list.length - 1 && !on; if (r !== on) line(r.curve, last ? INK.run : INK.zero, last ? 2.2 : 1.3, 1); });   // older runs: solid grey, latest: blue
    if (shown.hold) { line(shown.hold, '#FFFFFF', 6, .9); line(shown.hold, INK.hold, 3, 1); }
    else if (end != null) { g.fillStyle = INK.hold; const x = X(lastDay), y = Y(end); g.beginPath(); g.moveTo(x, y - 6); g.lineTo(x + 6, y); g.lineTo(x, y + 6); g.lineTo(x - 6, y); g.fill(); }
    if (on) { line(on.curve, '#FFFFFF', 5, .9); line(on.curve, INK.pick, 2.4, 1); }
  }
  const holdEnd = r => r.hold ? r.hold[r.hold.length - 1][1] : r.ret != null && r.vs != null ? r.ret - r.vs : null;
  function nearest(e) {
    const g = S.geo;
    let best = null, gap = 25;
    for (const r of g ? g.list : []) for (const [d, v] of r.curve) { const q = Math.hypot(g.X(d) - e.offsetX, g.Y(v) - e.offsetY); if (q < gap) { gap = q; best = r.id; } }
    return best;
  }
  function choose(id) { S.pick = S.pick === id ? null : id; S.hover = null; render(); }
  function keys(e) {
    const list = drawn(), step = {ArrowRight: 1, ArrowUp: 1, ArrowLeft: -1, ArrowDown: -1}[e.key];
    if (e.key === 'Escape') { S.pick = null; render(); }
    else if (step && list.length) { const i = list.findIndex(r => r.id === S.pick); S.pick = list[i < 0 ? list.length - 1 : (i + step + list.length) % list.length].id; render(); }
    else return;
    e.preventDefault();
  }

  /* ---------- screen ---------- */
  function mount(root) {
    unmount();
    if (!document.getElementById('tw-sim-css')) document.head.append(h('style', {id: 'tw-sim-css'}, CSS));
    visit++;      // nothing is recorded while you are elsewhere, so a trail must not bridge that gap
    const s = S = {root, has: {}, sim: {}, job: {}, ticks: 0, hover: null, pick: null};
    const button = (t, f) => h('button', {type: 'button', onclick: f}, t);
    const facts = o => h('dl', {}, Object.entries(o).map(([k, t]) => [h('dt', {}, t), s[k] = h('dd', {}, 'n/a')]));
    const select = (options, value, f) => { const e = h('select', {onchange: () => f(e.value)}, Object.entries(options).map(([k, t]) => h('option', {value: k}, t))); e.value = value; return e; };
    const number = (k, attrs) => { const e = h('input', {type: 'number', required: true, step: 1, value: want[k], ...attrs, oninput: () => { want[k] = +e.value; }}); return e; };
    const missing = t => h('div', {class: 'note', role: 'status', hidden: true}, t);

    s.noSim = missing('Fleet speed control is not in this version of the app yet, so these buttons are off. The map still shows the fleet at its normal pace.');
    s.speed = h('input', {type: 'range', min: 0, max: SPEEDS.length - 1, step: 1, 'aria-label': 'Fleet speed', oninput: () => {
      s.held = performance.now(); showSpeed(s, SPEEDS[s.speed.value]); clearTimeout(s.wait);
      s.wait = setTimeout(() => send('sim', '/api/sim/speed', {factor: SPEEDS[s.speed.value]}, `Fleet speed set to ${speedLabel(SPEEDS[s.speed.value])}.`), 200); }});
    s.speedText = h('b'); s.paceText = h('div', {class: 'muted'});
    s.simPause = button('Pause', () => send('sim', '/api/sim/pause', {paused: !s.sim.paused}, s.sim.paused ? 'Fleet resume asked for.' : 'Fleet pause asked for.'));
    s.fleetSet = h('fieldset', {class: 'rows', style: 'border:0;padding:0;margin:0;min-width:0'}, h('div', {}, 'Speed ', s.speedText), s.speed, s.paceText, h('div', {class: 'bar'}, s.simPause));

    s.noJob = missing('Research sweeps are not in this version of the app yet, so these controls are off.');
    s.go = h('button', {type: 'submit'}, 'Start');
    s.jobPause = button('Pause', () => { const paused = !s.job.paused; send('research', '/api/research/pause', {paused}, paused ? 'Sweep pause asked for.' : 'Sweep resume asked for.').then(ok => { if (ok && S === s) { s.job.paused = paused; render(); } }); });
    s.jobStop = button('Stop', () => send('research', '/api/research/stop', {}, 'Sweep stop asked for.'));
    s.fields = h('fieldset', {class: 'rows', style: 'border:0;padding:0;margin:0;min-width:0'},
      h('label', {class: 'field'}, 'Grid', select(GRIDS, want.grid, v => { want.grid = v; })),
      h('label', {class: 'field'}, 'Runs', number('runs', {min: 1, max: 100000})), h('label', {class: 'field'}, 'Days', number('days', {min: 10, max: 5000})),
      h('label', {class: 'field', title: 'How many run at once. Each one keeps a processor core busy.'}, 'At once', number('jobs', {min: 1, max: 64})),
      h('div', {role: 'group', 'aria-label': 'Scenarios'}, Object.entries(SCENARIOS).map(([k, t]) => { const c = h('input', {type: 'checkbox', checked: want.scenarios.has(k), onchange: () => { if (c.checked) want.scenarios.add(k); else want.scenarios.delete(k); }}); return h('label', {}, c, h('span', {}, t)); })));
    const form = h('form', {class: 'rows', onsubmit: e => { e.preventDefault(); start(); }}, s.fields, h('div', {class: 'bar'}, s.go, s.jobPause, s.jobStop));
    s.progress = h('progress', {max: 1, value: 0, 'aria-label': 'Sweep progress'});

    s.err = h('div', {class: 'note', role: 'alert', hidden: true});
    s.pin = h('select', {'aria-label': 'Follow a vessel', onchange: () => follow(s.pin.value)}, h('option', {value: ''}, 'Nobody'));
    s.canvas = h('canvas', {tabindex: 0, role: 'img', onmousemove: e => { const id = nearest(e); if (id !== s.hover) { s.hover = id; render(); } }, onmouseleave: () => { s.hover = null; render(); }, onclick: e => choose(nearest(e)), onkeydown: keys});
    s.read = h('div', {}); s.body = h('tbody'); s.brief = h('pre', {tabindex: 0}, 'Loading.'); s.log = h('ol', {tabindex: 0, 'aria-label': 'Log'});
    s.boardNote = h('div', {class: 'muted'});
    const key = (color, t) => h('span', {}, h('i', {style: `border-color:${color}`}), t);
    root.replaceChildren(h('div', {class: 'tw-sim'},
      h('div', {class: 'warn'}, h('b', {}, 'Simulated results. '), 'They show how the rules behave and how much is luck. They do not predict profit. This page never places orders.'),
      h('div', {class: 'col'},
        h('div', {class: 'group rows'}, h('h3', {}, 'Fleet simulator'), s.noSim, s.fleetSet, facts({vessels: 'Vessels', clockText: 'Clock'})),
        h('div', {class: 'group rows'}, h('h3', {}, 'Research sweeps'), s.noJob, form, s.progress, facts({done: 'Done', rate: 'Runs a minute', eta: 'Time left'}))),
      h('div', {class: 'col'}, s.err,
        h('div', {class: 'bar'}, h('label', {}, 'Follow', s.pin), h('label', {}, 'Trail', select(TRAILS, want.hours, v => { want.hours = v; s.stale = true; })),
          h('div', {class: 'key'}, key(INK.laden, 'Laden'), key(INK.ballast, 'Ballast'), key(INK.other, 'Not known'))),
        h('div', {class: 'well map', id: 'sim-map-slot'}),
        h('div', {class: 'key'}, h('b', {}, 'Account value'), key(INK.run, 'Runs (newest brightest)'), key(INK.hold, 'Holding USO'), key(INK.pick, 'Chosen')),
        h('div', {class: 'well plot'}, s.canvas), s.read),
      h('div', {class: 'col results'},
        h('div', {class: 'group rows'}, h('h3', {}, 'Best runs so far'), h('div', {class: 'well', style: 'overflow-x:auto'}, h('table', {},
          h('thead', {}, h('tr', {}, ['Run', 'vs USO', 'Return', 'Drop', 'Sharpe'].map(t => h('th', {scope: 'col'}, t)))), s.body)), s.boardNote),
        h('div', {class: 'group rows'}, h('h3', {}, 'What the runs taught us'), h('div', {class: 'well'}, s.brief))),
      h('div', {class: 'log'}, s.log)));
    s.speed.value = SPEEDS.indexOf(60); s.speedText.textContent = 'not known';
    window.TW.mapBridge.moveTo('sim-map-slot');
    s.planes = !!(window.TWMap && window.TWMap._layers && window.TWMap._layers.aircraft);
    window.TW.mapBridge.setLayer('aircraft', false);     // only ships matter here; put back on leaving
    layer(s);
    s.size = new ResizeObserver(paint); s.size.observe(s.canvas);
    s.poll = setInterval(poll, 3000);
    s.draw = setInterval(() => { if (s.dirty) { s.dirty = false; render(); } if (s.stale) { s.stale = false; keepUp(s); drawTrails(s); } }, 500);
    showLog(s); s.log.scrollTop = s.log.scrollHeight;
    vessels(s); render(); drawTrails(s);
    loadHistory(s);
    if (!window.TW.store.vessels.size) window.TW.screens.map.refresh().then(() => { if (S === s) { vessels(s); s.stale = s.dirty = true; } });
    return poll(true);
  }
  function unmount() {
    const s = S;
    if (!s) return;
    S = null;
    clearInterval(s.poll); clearInterval(s.draw); clearTimeout(s.wait); s.size.disconnect();
    if (s.offMap) s.offMap();
    window.TW.mapBridge.setLayer('aircraft', s.planes);
    // The map is shared: hand it back before this page is cleared, or it would be thrown away with it.
    window.TW.mapBridge.moveTo('dash-map-slot');
    s.root.replaceChildren();
  }

  function start() {
    if (!want.scenarios.size) return fail(S, 'Choose at least one scenario.');
    const body = {grid: want.grid, runs: want.runs, days: want.days, scenarios: [...want.scenarios], jobs: want.jobs};
    return send('research', '/api/research/sweep', body, `Sweep asked for: ${body.runs} runs of ${body.days} days.`);
  }
  /* The factor is fleet-MINUTES per real second (api_sim.py), so x60 means one fleet hour every second: say so. */
  const speedLabel = f => `${f} fleet-min per second (1 s = ${f >= 60 && f % 60 === 0 ? `${f / 60} h` : f === 1 ? '1 min' : `${f} min`})`;
  function showSpeed(s, f) { s.speedText.textContent = speedLabel(f); s.speed.setAttribute('aria-valuetext', speedLabel(f)); }
  function vessels(s) {
    const all = [...window.TW.store.vessels.values()].filter(v => num(v.lat) != null);
    for (const v of all) if (!trails.has(v.mmsi)) addPoint(v, v.state);
    if (s.pin.options.length === all.length + 1 || document.activeElement === s.pin) return;
    s.pin.replaceChildren(h('option', {value: ''}, 'Nobody'), ...all.sort((a, b) => String(a.name || a.mmsi).localeCompare(String(b.name || b.mmsi))).map(v => h('option', {value: v.mmsi}, v.name || `MMSI ${v.mmsi}`)));
    s.pin.value = want.follow;
  }
  /** Keep the followed vessel in view, but only move the map when it nears an edge. */
  function keepUp(s) {
    vessels(s);
    const v = want.follow && window.TW.store.vessels.get(Number(want.follow));
    if (!v || !s.map || !s.map.getSize().x) return;
    if (!s.map.getBounds().pad(-.2).contains([v.lat, v.lon])) s.map.panTo([v.lat, v.lon], {animate: false});
  }

  function render() {
    const s = S;
    if (!s) return;
    const {sim, job} = s, live = window.TW.store.dataMode === 'live';
    s.noSim.hidden = s.has.sim !== false; s.fleetSet.disabled = !s.has.sim || live;
    s.noJob.hidden = s.has.research !== false;
    s.simPause.textContent = sim.paused ? 'Resume' : 'Pause';
    if (num(sim.factor) != null && !(performance.now() - s.held < 1500)) {
      s.speed.value = SPEEDS.reduce((b, f, i) => Math.abs(f - sim.factor) < Math.abs(SPEEDS[b] - sim.factor) ? i : b, 0);
      showSpeed(s, sim.factor);
    }
    s.paceText.textContent = live ? 'The app is on live data, so there is no simulated fleet to speed up.' : sim.paused ? 'Paused.' : s.pace > 0 ? `Measured: about ${span(s.pace)} of fleet time each second.` : '';
    s.vessels.textContent = num(sim.vessels) ?? window.TW.store.vessels.size;
    s.clockText.textContent = stamp(ms(sim.sim_time));

    const on = !!job.running, total = num(job.total) || 0, done = num(job.done) || 0, off = !s.has.research;
    s.fields.disabled = off || on; s.go.disabled = off || on; s.jobPause.disabled = s.jobStop.disabled = off || !on;
    s.jobPause.textContent = on && job.paused ? 'Resume' : 'Pause';
    s.progress.max = total || 1; s.progress.value = done;
    s.done.textContent = total ? `${done} of ${total}` : on ? 'Getting ready' : 'None yet';
    s.rate.textContent = on && num(job.rate_per_min) != null ? Math.round(job.rate_per_min) : 'n/a';
    s.eta.textContent = on ? span(num(job.eta_s)) : 'n/a';

    const top = board(), count = runs.size;
    s.body.replaceChildren(...(top.length ? top.slice(0, 10).map(r => h('tr', {class: r.id === s.pick ? 'on' : null, title: words(r.params) || null},
      h('td', {}, h('button', {type: 'button', 'data-run': r.id, onclick: () => { choose(r.id); const b = [...s.body.querySelectorAll('button')].find(x => x.dataset.run === r.id); if (b) b.focus(); }}, r.id.length > 7 ? `${r.id.slice(0, 6)}…` : r.id)),
      h('td', {}, pct(r.vs, true)), h('td', {}, pct(r.ret, true)), h('td', {}, pct(r.dd)), h('td', {}, r.sharpe == null ? 'n/a' : r.sharpe.toFixed(2)))) : [h('tr', {}, h('td', {colspan: 5}, 'No runs yet.'))]));
    const ahead = top.filter(r => r.vs > 0).length;
    s.boardNote.textContent = top.length ? `${ahead} of ${top.length} loaded runs beat holding USO. The top of a long list is partly luck.` : '';

    const r = runs.get(s.hover || s.pick), flying = Array.isArray(job.current) ? job.current : [];
    s.read.textContent = r ? `Run ${r.id}, ${SCENARIOS[r.scenario] || r.scenario || 'scenario not stated'}: return ${pct(r.ret, true)}, holding USO ${pct(holdEnd(r), true)}, worst drop ${pct(r.dd)}.${words(r.params) ? ` Settings: ${words(r.params)}.` : ''}`
      : `${on ? `${flying.length} running now${flying.length ? `: ${flying.slice(0, 4).map(c => c.run_id).join(', ')}${flying.length > 4 ? ' and more' : ''}` : ''}. ` : ''}Point at a line or use the arrow keys to read a run.${count ? ' The orange mark is where holding USO ended for the newest run.' : ''}`;
    s.canvas.setAttribute('aria-label', `Account value of the latest ${drawn().length} runs, in percent from the start. Arrow keys choose a run.`);
    paint();
  }

  /* Tabs: this file's live view, plus research.js and replay.js when they are installed. */
  const TABS = {live: 'Live runs', replay: 'Replay', research: 'Findings'};
  const part = k => k === 'live' ? {mount, unmount} : (window.TWScreens || {})[k];
  let tab = 'live';
  const have = () => Object.keys(TABS).filter(part);
  function leave() { for (const k of have()) part(k).unmount(); }
  function enter(root) {
    leave();
    if (have().length === 1) return mount(root);
    if (!part(tab)) tab = 'live';
    const area = h('div', {role: 'tabpanel'});
    const tabs = have().map(k => h('button', {type: 'button', role: 'tab', 'aria-selected': String(tab === k), style: `font:inherit;padding:5px 14px;${tab === k ? 'font-weight:bold;border-style:inset' : ''}`,
      onclick: () => { tab = k; enter(root); root.querySelector('[aria-selected="true"]').focus(); }}, TABS[k]));
    root.replaceChildren(h('div', {role: 'tablist', 'aria-label': 'Simulation', style: 'display:flex;gap:4px;padding:8px 8px 0;background:#F0F0F0'}, tabs), area);
    return part(tab).mount(area);
  }

  (window.TWScreens = window.TWScreens || {}).simulation = {title: 'TANKER.WATCH / SIMULATION', mount: enter, unmount: leave, onMessage: onWs};
  if (window.TW && window.TW.registerScreen) {
    if (!document.getElementById('screen-simulation')) {
      const after = document.getElementById('screen-tracker') || document.querySelector('.screen:last-of-type');
      after.after(h('section', {class: 'screen', id: 'screen-simulation', 'data-screen': 'simulation', 'aria-labelledby': 'h-simulation'},
        h('header', {class: 'module-header'}, h('h2', {id: 'h-simulation'}, 'TANKER.WATCH/SIMULATION')), h('div', {class: 'planned-body'})));
    }
    window.TW.registerScreen('simulation', {init() {}, enter() { return enter(document.querySelector('#screen-simulation .planned-body')); }, leave,
      refresh() { if (S) { loadHistory(S); return poll(true); } if (tab !== 'live' && part(tab)) return part(tab).refresh(); }, onWs}, {label: 'Simulation', icon: 'chart', key: 'L'});
  }
})();
