/* Tracker screen. TWScreens.tracker.mount(el) / .unmount() / .onMessage(topic, data) / .pin(mmsi)
 * Up to six pinned vessels: tracks on a Leaflet map, three charts on one time axis, voyage legs with CSV copy.
 */
(function () {
  'use strict';
  const MAX_PINS = 6, STORE = 'tankerwatch.tracker.pins', LIVE_MS = 1000, FLEET_MS = 60000;
  const HOUR = 3600000, DAY = 24 * HOUR;
  const COLORS = ['#C00000', '#000080', '#FFB000', '#800080', '#1084D0', '#000000'];  // one per slot, kept while pinned
  const TICK = {3: 6 * HOUR, 7: DAY, 14: DAY, 30: 3 * DAY, 60: 7 * DAY};  // map timestamp spacing per range
  const X_STEPS = [5 / 60, 0.25, 0.5, 1, 3, 6, 12, 24, 48, 72, 120, 168, 336].map(n => n * HOUR);
  const VENDOR = '/vendor/';
  const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  const HEAD = ['Vessel', 'From', 'To', 'Departed (UTC)', 'Arrived (UTC)', 'Distance (nm)', 'Avg speed (kn)', 'Cargo (bbl)', 'State'];
  const CHARTS = [
    {key: 'sog', title: 'Speed (kn)', none: 'NO SPEED DATA IN THIS RANGE', format: v => v.toFixed(1), y: ([, hi]) => [0, Math.max(hi, 5)]},
    {key: 'draught', title: 'Draught (m)', none: 'NO DRAUGHT REPORTED IN THIS RANGE', format: v => v.toFixed(1),
      y: ([lo, hi]) => hi - lo >= 2 ? [lo, hi] : [(lo + hi) / 2 - 1, (lo + hi) / 2 + 1]},
    {key: 'laden', title: 'Laden fraction (%)', none: 'NO CARGO ESTIMATE IN THIS RANGE', format: v => `${Math.round(v * 100)}%`, y: () => [0, 1]},
  ];
  const CSS = `
.tw-tk .tw-mc-body{grid-template-columns:minmax(0,1fr)}
.tw-tk .tw-mc-main{gap:10px}
.tw-tk .tw-mc-main>*{flex:none}
.tw-tk-find{position:relative;flex:0 1 330px;min-width:220px}
.tw-tk-find .tw-mc-field{width:100%}
.tw-tk-drop{position:absolute;z-index:20;left:0;top:100%;width:max(100%,320px);background:#fff;border:1px solid #000}
.tw-tk-drop button{display:flex;justify-content:space-between;gap:12px;width:100%;font:inherit;text-align:left;color:#000;background:#fff;border:0;padding:6px 8px;cursor:pointer}
.tw-tk-drop button:hover,.tw-tk-drop button:focus{background:var(--nv);color:#fff;outline:1px dotted #fff;outline-offset:-3px}
.tw-tk-drop button:disabled{background:#fff;color:#4A4A4A;outline:0;cursor:default}
.tw-tk-drop p{margin:0;padding:6px 8px}
.tw-tk-drop span:last-child{white-space:nowrap}
.tw-tk-pins{display:flex;flex-wrap:wrap;gap:8px;margin:0;padding:0;list-style:none}
.tw-tk-pins li{display:flex;align-items:center;gap:8px;max-width:100%;padding:4px 4px 4px 8px;background:var(--g);border:2px solid;border-color:#fff var(--gd) var(--gd) #fff}
.tw-tk-pins .tw-mc-btn{padding:0 7px}
.tw-tk-pins .bad{color:var(--dn);font-weight:bold;background:#fff;border:1px solid var(--dn);padding:0 5px}
.tw-tk-num{display:inline-block;flex:none;width:22px;height:22px;border:1px solid #000;color:#fff;font:bold 1rem/20px Tahoma,Verdana,sans-serif;text-align:center}
.tw-tk-num.dark{color:#000}
.tw-tk-row{display:flex;flex-wrap:wrap;align-items:center;gap:6px 14px}
.tw-tk-row .hint{color:#4A4A4A;font-size:1rem}
.tw-tk .tw-tk-map{height:380px;isolation:isolate;background:var(--teal,#008080);border:2px solid;border-color:var(--gd) #fff #fff var(--gd);font:1rem/1.4 Tahoma,Verdana,sans-serif}
.tw-tk .tw-tk-map:focus-visible{outline:2px dotted #000;outline-offset:1px}
.tw-tk-map>p{margin:0;padding:12px;background:#fff}
.tw-tk-map .tw-tk-land{shape-rendering:crispEdges}
.tw-tk .tw-tk-map .leaflet-bar{border:0;border-radius:0;box-shadow:none}
.tw-tk .tw-tk-map .leaflet-bar a{width:28px;height:28px;font:bold 18px/22px Tahoma,Verdana,sans-serif;text-indent:0;color:#000;background:var(--g);border:2px solid;border-color:#fff var(--gd) var(--gd) #fff;border-radius:0}
.tw-tk .tw-tk-map .leaflet-bar a:focus-visible{outline:1px dotted #000;outline-offset:-5px}
.tw-tk .tw-tk-map .leaflet-bar a.leaflet-disabled{color:#4A4A4A}
.tw-tk .tw-tk-map .leaflet-tooltip{border:1px solid #000;border-radius:0;box-shadow:none;background:#FFFFFF;color:#000;padding:4px 7px;font-size:1rem}
.tw-tk .tw-tk-map .leaflet-tooltip::before{display:none}
.tw-tk-tick i{display:block;width:7px;height:7px;background:#fff;border:1px solid #000}
.tw-tk-tick span{position:absolute;padding:0 3px;background:#fff;border:1px solid #000;color:#000;font:1rem/1.3 "Courier New","Lucida Console",monospace;white-space:nowrap}
.tw-tk-stop i{display:block;width:13px;height:13px;background:#fff;border:3px solid;outline:1px solid #000}
.tw-tk .tw-mc-plot.short{height:170px;margin-top:2px}
.tw-tk-table td{white-space:nowrap}
.tw-tk-table .tw-tk-num{margin-right:7px;vertical-align:middle}
.tw-tk-manual{width:100%;height:110px;font:1rem "Courier New","Lucida Console",monospace}`;

  let S = null, pins = null, notice = '', assets = null;

  const h = (tag, attrs, ...kids) => {
    const e = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (k.startsWith('on')) e.addEventListener(k.slice(2), v);
      else if (v === true) e.setAttribute(k, '');
      else if (v !== false && v != null) e.setAttribute(k, v);
    }
    e.append(...kids.flat().filter(k => k != null));
    return e;
  };
  async function api(url) {
    let r;
    try { r = await fetch(url); } catch (e) { throw new Error('The TankerWatch server did not answer.'); }
    const data = await r.json().catch(() => null);
    if (!r.ok) throw new Error(data && typeof data.detail === 'string' ? data.detail : `Request failed (${r.status})`);
    if (data == null) throw new Error('The server sent an unreadable answer.');
    return data;
  }
  const two = n => String(n).padStart(2, '0');
  const dayText = t => { const d = new Date(t); return `${d.getUTCDate()} ${MONTHS[d.getUTCMonth()]}`; };
  const timeText = t => { const d = new Date(t); return `${dayText(t)} ${two(d.getUTCHours())}:${two(d.getUTCMinutes())}`; };
  const finite = v => typeof v === 'number' && isFinite(v);
  const fixed = (v, d) => finite(v) ? v.toFixed(d) : '–';
  const className = c => c && c !== 'UNKNOWN' ? String(c) : '';
  const label = p => p.name || `MMSI ${p.mmsi}`;
  const badge = p => { const e = h('span', {class: `tw-tk-num${p.slot === 2 || p.slot === 4 ? ' dark' : ''}`}, String(p.slot + 1)); e.style.background = COLORS[p.slot]; return e; };

  // ---- pins: they outlive the screen, so pin() works before mount
  function loadPins() {
    if (pins) return pins;
    pins = [];
    let saved = [];
    try { saved = JSON.parse(localStorage.getItem(STORE)) || []; } catch (e) { /* storage blocked or damaged: start empty */ }
    for (const p of Array.isArray(saved) ? saved : []) if (p && validMmsi(p.mmsi)) addPin(p);
    return pins;
  }
  function savePins() {
    try { localStorage.setItem(STORE, JSON.stringify(pins)); } catch (e) { /* pins then last until the page closes */ }
  }
  const validMmsi = m => /^\d{1,9}$/.test(String(m)) && +m > 0;
  function addPin(p) {
    const mmsi = +p.mmsi, free = COLORS.map((c, i) => i).filter(i => !pins.some(q => q.slot === i));
    if (!free.length || pins.some(q => q.mmsi === mmsi)) return null;
    const pin = {mmsi, slot: free.includes(p.slot) ? p.slot : free[0], name: String(p.name || ''), cls: String(p.cls || '')};
    pins.push(pin);
    pins.sort((a, b) => a.slot - b.slot);
    return pin;
  }
  function pin(mmsi, info) {
    loadPins();
    notice = '';
    let ok = true;
    if (!validMmsi(mmsi)) { notice = 'That is not a valid MMSI number.'; ok = false; }
    else if (!pins.some(p => p.mmsi === +mmsi)) {
      const known = info || (S && S.fleet.find(v => v.mmsi === +mmsi)) || {};
      const p = addPin({mmsi, name: known.name, cls: known.cls});
      if (p) { savePins(); if (S) load(p); }
      else { notice = `You can track ${MAX_PINS} vessels at a time. Remove one to pin another.`; ok = false; }
    }
    if (S) { S.error.textContent = notice; notice = ''; }
    return ok;
  }
  function unpin(p) {
    const s = S, at = pins.indexOf(p);
    pins.splice(at, 1); savePins();
    s.vessels.delete(p.mmsi);
    s.error.textContent = '';
    draw(true);
    const next = s.pinBox.querySelectorAll('[data-key^=remove]')[Math.min(at, pins.length - 1)];
    (next || s.input).focus();
  }

  // ---- screen
  function mount(root) {
    unmount();
    loadPins();
    if (!document.getElementById('tw-tracker-css')) document.head.append(h('style', {id: 'tw-tracker-css'}, CSS));
    const s = S = {root, days: 7, vessels: new Map(), fleet: [], fleetAt: 0, fleetState: 'loading', charts: [], legs: [],
      map: null, needFit: true, timer: 0, sayTimer: 0, pinKey: null, syncing: false, domain: null};
    s.input = h('input', {type: 'text', class: 'tw-mc-field', placeholder: 'Name, MMSI or class (VLCC…)', 'aria-label': 'Find a vessel to pin',
      autocomplete: 'off', spellcheck: 'false', oninput: search, onfocus: () => { fetchFleet(); search(); }, onkeydown: findKey});
    s.drop = h('div', {class: 'tw-tk-drop', hidden: true, onpointerdown: e => e.preventDefault(), onkeydown: findKey});
    const find = h('div', {class: 'tw-tk-find', onfocusout: e => { if (!find.contains(e.relatedTarget)) s.drop.hidden = true; }}, s.input, s.drop);
    s.range = h('select', {class: 'tw-mc-field', onchange: e => { s.days = +e.target.value; reload(); }},
      Object.keys(TICK).map(n => h('option', {value: n, selected: +n === s.days}, `${n} days`)));
    s.error = h('div', {class: 'tw-mc-error', role: 'alert'}, notice);
    notice = '';
    s.pinBox = h('ul', {class: 'tw-tk-pins', 'aria-label': 'Pinned vessels'});
    s.mapBox = h('div', {class: 'tw-tk-map', role: 'region', 'aria-label': 'Map of vessel tracks. Arrow keys pan, plus and minus zoom.'}, h('p', {}, 'Loading map…'));
    s.fitBtn = h('button', {type: 'button', class: 'tw-mc-btn', onclick: fit}, 'Fit tracks');
    s.legend = h('div', {class: 'tw-mc-legend'});
    const plots = CHARTS.map(c => h('div', {class: 'tw-mc-plot short'}));
    s.rows = h('tbody');
    s.copyBtn = h('button', {type: 'button', class: 'tw-mc-btn', onclick: copyCsv}, 'Copy CSV');
    s.said = h('span', {role: 'status'});
    s.manual = h('div', {hidden: true});
    root.replaceChildren(h('section', {class: 'tw-mc tw-tk', 'aria-label': 'Tracker'},
      h('div', {class: 'tw-mc-tools'}, h('span', {}, 'Pin a vessel'), find, h('label', {}, 'Show last ', s.range),
        h('button', {type: 'button', class: 'tw-mc-btn', onclick: reload}, 'Reload')),
      s.error,
      h('div', {class: 'tw-mc-body tracker'}, h('div', {class: 'tw-mc-main'},
        s.pinBox,
        h('div', {class: 'tw-tk-row'}, h('h2', {class: 'tw-mc-h'}, 'Tracks'), s.fitBtn,
          h('span', {class: 'hint'}, 'Numbered square = latest position · thick outlined square = stop · small square = time on track (UTC)')),
        s.mapBox,
        s.legend,
        CHARTS.map((c, i) => h('div', {}, h('h2', {class: 'tw-mc-h'}, c.title), plots[i])),
        h('div', {class: 'tw-tk-row'}, h('h2', {class: 'tw-mc-h'}, 'Voyage legs'), s.copyBtn, s.said),
        s.manual,
        h('div', {class: 'tw-mc-scroll-x'}, h('table', {class: 'tw-mc-table tw-tk-table'},
          h('thead', {}, h('tr', {}, HEAD.map((t, i) => h('th', {class: i > 4 && i < 8 ? 'num' : null}, t)))), s.rows))))));
    s.domain = span();
    s.charts = CHARTS.map((c, i) => makeChart(c, plots[i]));
    draw(true);
    fetchFleet();
    startMap(s);
    return reload();
  }
  function unmount() {
    if (!S) return;
    const s = S;
    S = null;
    clearTimeout(s.timer); clearTimeout(s.sayTimer);
    if (s.ro) s.ro.disconnect();
    if (s.map) s.map.remove();
    s.charts.forEach(c => c.handle.destroy());
    s.root.replaceChildren();
  }

  // ---- vessel search
  async function fetchFleet() {
    const s = S;
    if (s.fleetBusy || Date.now() - s.fleetAt < FLEET_MS) return;
    s.fleetBusy = true;
    try {
      const data = await api('/api/vessels'), list = Array.isArray(data) ? data : data.vessels || [];
      if (S !== s) return;
      s.fleet = list.filter(Boolean).map(v => {
        const st = v.static || {}, get = k => v[k] ?? st[k];
        return {mmsi: +get('mmsi'), name: String(get('name') || ''), cls: String(get('vessel_class') || '')};
      }).filter(v => validMmsi(v.mmsi)).sort((a, b) => a.name.localeCompare(b.name));
      s.fleetAt = Date.now(); s.fleetState = 'ok';
      let named = false;
      for (const p of pins) {
        const v = !p.name && s.fleet.find(x => x.mmsi === p.mmsi);
        if (v && v.name) { p.name = v.name; p.cls = v.cls; named = true; }
      }
      if (named) { savePins(); draw(true); }
    } catch (e) { if (S === s && !s.fleet.length) s.fleetState = `Could not load the vessel list. ${e.message}`; }
    if (S !== s) return;
    s.fleetBusy = false;
    if (document.activeElement === s.input) search();
  }
  function search() {
    const s = S, q = s.input.value.trim().toLowerCase();
    if (!q) { s.drop.hidden = true; s.drop.replaceChildren(); return; }
    const hits = s.fleet.filter(v => v.name.toLowerCase().includes(q) || String(v.mmsi).includes(q) || v.cls.toLowerCase().startsWith(q));
    hits.sort((a, b) => b.name.toLowerCase().startsWith(q) - a.name.toLowerCase().startsWith(q));  // stable: stays by name
    const rows = hits.slice(0, 8).map(v => {
      const on = pins.some(p => p.mmsi === v.mmsi);
      return h('button', {type: 'button', disabled: on, onclick: () => choose(v)}, h('span', {}, v.name || 'Unnamed vessel'),
        h('span', {}, [className(v.cls), v.mmsi, on && 'pinned'].filter(Boolean).join(' · ')));
    });
    if (hits.length > 8) rows.push(h('p', {}, `${hits.length - 8} more. Keep typing to narrow the list.`));
    if (!hits.length) {
      if (/^\d{9}$/.test(q)) rows.push(h('button', {type: 'button', onclick: () => choose({mmsi: +q})}, h('span', {}, `Pin MMSI ${q}`), h('span', {}, 'not in the list')));
      else rows.push(h('p', {}, s.fleetState === 'loading' ? 'Loading the vessel list…' : s.fleetState !== 'ok' ? s.fleetState
        : !s.fleet.length ? 'No vessels stored yet.' : 'No vessel matches. Try part of a name, an MMSI or a class.'));
    }
    s.drop.replaceChildren(...rows);
    s.drop.hidden = false;
  }
  function choose(v) { pin(v.mmsi, v); S.input.value = ''; S.input.focus(); search(); }
  function findKey(e) {
    const s = S, list = s.drop.hidden ? [] : [...s.drop.querySelectorAll('button:not(:disabled)')], at = list.indexOf(document.activeElement);
    if (e.key === 'Escape') { s.input.focus(); s.drop.hidden = true; }
    else if (e.key === 'Enter' && at < 0 && list.length) list[0].click();
    else if (e.key === 'ArrowDown' && list.length) list[Math.min(at + 1, list.length - 1)].focus();
    else if (e.key === 'ArrowUp' && at >= 0) (at ? list[at - 1] : s.input).focus();
    else return;
    e.preventDefault();
  }

  // ---- data
  const ok = p => p && finite(p.t) && finite(p.lat) && finite(p.lon) && Math.abs(p.lat) <= 90 && Math.abs(p.lon) <= 180;
  const point = p => ({t: p.t, lat: p.lat, lon: p.lon, live: p.live,
    sog: finite(p.sog_kn) && p.sog_kn < 102.2 ? p.sog_kn : null,  // AIS sends 102.3 for "not available" and draught 0 likewise
    draught: finite(p.draught_m) && p.draught_m > 0 ? p.draught_m : null, laden: finite(p.laden_fraction) ? p.laden_fraction : null});
  function reload() { S.needFit = true; S.domain = null; S.error.textContent = ''; return Promise.all(loadPins().map(load)); }
  async function load(p) {
    const s = S, v = s.vessels.get(p.mmsi) || {points: [], stops: [], legs: [], req: 0}, id = ++v.req;
    s.vessels.set(p.mmsi, v);
    v.loading = true; v.error = '';
    draw(true);
    const live = () => S === s && s.vessels.get(p.mmsi) === v && id === v.req;  // a newer request or a removed pin wins
    try {
      const d = await api(`/api/vessels/${p.mmsi}/legs?hours=${s.days * 24}`);
      if (!live()) return;
      const points = (d.points || []).filter(ok).map(point).sort((a, b) => a.t - b.t), last = points.length ? points[points.length - 1].t : -Infinity;
      v.points = points.concat(v.points.filter(q => q.live && q.t > last));  // ticks that arrived while the request was out
      v.stops = (d.stops || []).filter(q => q && finite(q.lat) && finite(q.lon)); v.legs = (d.legs || []).filter(Boolean);
      if (d.name && d.name !== p.name || d.vessel_class && d.vessel_class !== p.cls) { p.name = String(d.name || p.name); p.cls = String(d.vessel_class || p.cls); savePins(); }
    } catch (e) {
      if (!live()) return;
      v.error = e.message; v.points = []; v.stops = []; v.legs = [];
    }
    v.loading = false;
    s.needFit = true;
    draw(true);
  }
  function onMessage(topic, m) {
    if (!S || topic !== 'position' || !m) return;
    const v = S.vessels.get(+m.mmsi);
    if (!v) return;
    const ts = String(m.ts), t = Date.parse(/(Z|[+-]\d\d:?\d\d)$/i.test(ts) ? ts : ts + 'Z'), last = v.points[v.points.length - 1];
    const q = {t, lat: m.lat, lon: m.lon, sog_kn: m.sog_kn, draught_m: m.draught_m, live: true};
    if (!ok(q) || last && t <= last.t) return;
    v.points.push(point(q));
    if (!S.timer) S.timer = setTimeout(() => { S.timer = 0; draw(false); }, LIVE_MS);
  }

  function span() {
    let end = Date.now();
    for (const v of S.vessels.values()) if (v.points.length) end = Math.max(end, v.points[v.points.length - 1].t);
    return [end - S.days * DAY, end];
  }
  /** Repaint. all=false is the live path: legs and their table only change with a fresh load. */
  function draw(all) {
    const s = S;
    const old = s.domain, now = span();
    for (const v of s.vessels.values()) if (v.points.length && v.points[0].t < now[0]) v.points = v.points.filter(q => q.t >= now[0]);
    drawPins();
    drawCharts(old, now);
    drawMap();
    if (all) { drawLegend(); drawLegs(); }
  }
  function drawPins() {
    const s = S, info = pins.map(p => {
      const v = s.vessels.get(p.mmsi) || {points: []};
      return {p, bad: !!v.error, text: v.loading ? 'Loading…' : v.error ? `Could not load. ${v.error}` : v.points.length ? '' : `No positions in the last ${s.days} days`};
    });
    const key = JSON.stringify(info);
    if (key === s.pinKey) return;  // leave the buttons alone so focus and half-made clicks survive live updates
    s.pinKey = key;
    const held = s.pinBox.contains(document.activeElement) ? document.activeElement.dataset.key : null;
    s.pinBox.replaceChildren(...(info.length ? info.map(({p, bad, text}) => h('li', {}, badge(p),
      h('button', {type: 'button', class: 'tw-mc-link', 'data-key': `show${p.mmsi}`, title: 'Show the latest position on the map', onclick: () => show(p)}, label(p)),
      className(p.cls) ? h('span', {}, className(p.cls)) : null, text ? h('span', {class: bad ? 'bad' : null}, text) : null,
      h('button', {type: 'button', class: 'tw-mc-btn', 'data-key': `remove${p.mmsi}`, 'aria-label': `Remove ${label(p)}`, title: 'Remove', onclick: () => unpin(p)}, '✕')))
      : [h('li', {}, 'No vessels pinned. Type a name, MMSI or class in the box above and pick a vessel (up to 6).')]));
    if (held) { const b = s.pinBox.querySelector(`[data-key="${held}"]`); if (b) b.focus(); }
  }
  function drawLegend() {
    S.legend.hidden = !pins.length;
    S.legend.replaceChildren(...pins.map(p => h('span', {class: 'tw-mc-key'}, badge(p), label(p))),
      h('span', {class: 'hint'}, 'Wheel = zoom · drag = pan · double-click = reset · the three charts move together · times in UTC'));
  }

  // ---- charts
  function makeChart(def, el) {
    const s = S, opts = {interactive: true, xDomain: s.domain, xStep: DAY, xFormat: timeText, format: def.format, emptyText: def.none};
    const handle = TWMarketsChart.line(el, [], opts), chart = handle.chart, paint = chart.draw, redraw = chart.redraw;
    chart.canvas.setAttribute('aria-label', `${def.title} over time. Arrow keys pan, plus and minus zoom, 0 resets.`);
    chart.draw = function () {
      const want = (this.view[1] - this.view[0]) / Math.max(2, Math.min(10, this.plotW() / 110));
      opts.xStep = X_STEPS.find(x => x >= want) || X_STEPS[X_STEPS.length - 1];
      paint.call(this);
    };
    // Every change of view or mouse ends in redraw(), so this one hook keeps the three charts together.
    chart.redraw = function () {
      redraw.call(this);
      if (s.syncing) return;
      s.syncing = true;
      for (const c of s.charts) {
        if (c.chart === this) continue;
        c.chart.view = this.view.slice();
        c.chart.mouse = this.mouse && !this.drag ? {x: this.mouse.x, y: -1} : null;  // y off the plot: vertical line only
        c.chart.redraw();
      }
      s.syncing = false;
    };
    return {def, handle, chart, opts};
  }
  function nearest(points, x) {
    let a = 0, b = points.length - 1;
    while (a < b) { const m = (a + b) >> 1; if (points[m][0] < x) a = m + 1; else b = m; }
    return a && x - points[a - 1][0] < points[a][0] - x ? points[a - 1] : points[a];
  }
  function drawCharts(old, now) {
    const s = S, view = s.charts[0].chart.view, wide = view[1] - view[0];
    let next = now;
    if (old && (view[0] > old[0] || view[1] < old[1])) next = view[1] >= old[1] ? [now[1] - wide, now[1]] : view;  // zoomed in: stay, or follow the live edge
    s.domain = now;
    s.syncing = true;
    for (const c of s.charts) {
      c.opts.xDomain = now;
      const series = pins.map(p => ({name: label(p), color: COLORS[p.slot],
        points: (s.vessels.get(p.mmsi) || {points: []}).points.filter(q => q[c.def.key] != null).map(q => [q.t, q[c.def.key]])})).filter(x => x.points.length);
      c.handle.setData(series);
      const m = c.chart.model, range = m.yRange;
      m.minSpan = HOUR;
      m.yRange = v => c.def.y(range.call(m, v));
      // Vessels report at different moments, so read each one at its own nearest report instead of one shared x.
      m.pick = x => ({x, lines: fmt => [{text: `${timeText(x)} UTC`}, ...series.map(r => {
        const q = nearest(r.points, x), near = Math.abs(q[0] - x) <= Math.max(3 * HOUR, (c.chart.view[1] - c.chart.view[0]) / 60);
        return {color: r.color, text: `${r.name}: ${near ? fmt(q[1]) : 'no report'}`};
      })]});
      c.chart.setView(next[0], next[1]);
    }
    s.syncing = false;
  }

  // ---- map
  function script(src) {
    return new Promise((done, fail) => {
      const e = h('script', {src, onload: done, onerror: () => { e.remove(); fail(new Error(src)); }});
      document.head.append(e);
    });
  }
  function loadAssets() {
    if (!assets) {
      const lf = `${VENDOR}leaflet-1.9.4/dist/leaflet`;
      const css = [...document.querySelectorAll('link[rel=stylesheet]')].some(l => /leaflet[^/]*\.css/.test(l.href)) ? null : new Promise((done, fail) => {
        const e = h('link', {rel: 'stylesheet', href: `${lf}.css`, onload: done, onerror: () => { e.remove(); fail(new Error('leaflet.css')); }});
        document.head.append(e);
      });
      assets = Promise.all([api(`${VENDOR}world-atlas-2.0.2/land-110m.json`), css, window.L ? null : script(`${lf}.js`),
        window.topojson ? null : script(`${VENDOR}topojson-client-3.1.0/dist/topojson-client.min.js`)]).then(r => r[0]);
      assets.catch(() => { assets = null; });  // try again on the next visit
    }
    return assets;
  }
  /** Atlas rings cross 180° by jumping to -180°. Let them run on instead; the one around Antarctica is closed below the map edge. */
  function outlines(world) {
    const fill = [], coast = [];
    for (const f of topojson.feature(world, world.objects.land).features) {
      for (const poly of f.geometry.type === 'Polygon' ? [f.geometry.coordinates] : f.geometry.coordinates) {
        fill.push(poly.map(ring => {
          let prev = ring[0][0];
          const run = ring.map(([lon, lat]) => [prev = lon + 360 * Math.round((prev - lon) / 360), lat]);
          coast.push(run);
          return Math.abs(prev - ring[0][0]) > 180 ? [...run, [prev, -89], [ring[0][0], -89]] : run;
        }));
      }
    }
    return {fill, coast};
  }
  async function startMap(s) {
    let world;
    try { world = await loadAssets(); }
    catch (e) { if (S === s) s.mapBox.replaceChildren(h('p', {}, 'The map files could not be loaded. The charts and voyage legs below still work.')); return; }
    if (S !== s) return;
    s.mapBox.replaceChildren();
    const map = s.map = L.map(s.mapBox, {attributionControl: false, minZoom: 1, maxZoom: 12, maxBounds: [[-85, -540], [85, 540]], maxBoundsViscosity: 1,
      fadeAnimation: false, zoomAnimation: false, markerZoomAnimation: false}).setView([20, 40], 1);
    map.createPane('land').style.zIndex = 200;
    const land = L.svg({pane: 'land', padding: 0.3}), {fill, coast} = outlines(world);
    const style = {renderer: land, pane: 'land', interactive: false, className: 'tw-tk-land'};
    for (const dx of [-720, -360, 0, 360, 720]) {  // worlds side by side, so a Pacific crossing has land on both sides
      const at = rings => rings.map(r => r.map(c => [c[1], c[0] + dx]));
      L.polygon(fill.map(at), {...style, stroke: false, fillColor: '#C0C0C0', fillOpacity: 1}).addTo(map);
      L.polyline(at(coast), {...style, color: '#000000', weight: 1}).addTo(map);
    }
    s.tracks = L.layerGroup().addTo(map);
    s.ticks = L.layerGroup().addTo(map);
    map.on('zoomend', () => { if (S === s) drawTicks(); });
    s.ro = new ResizeObserver(() => { map.invalidateSize({pan: false}); if (s.needFit) fit(); });
    s.ro.observe(s.mapBox);
    drawMap();
  }
  /** Longitudes that run on past ±180 instead of jumping, with every vessel on the same copy of the world. */
  function unwrap() {
    let home = null;
    const out = [];
    for (const p of pins) {
      const pts = (S.vessels.get(p.mmsi) || {points: []}).points;
      if (!pts.length) continue;
      let prev = pts[0].lon, lo = prev, hi = prev;
      const lons = pts.map(q => { prev = q.lon + 360 * Math.round((prev - q.lon) / 360); lo = Math.min(lo, prev); hi = Math.max(hi, prev); return prev; });
      const mid = (lo + hi) / 2, off = 360 * Math.round(((home == null ? 0 : home) - mid) / 360);
      if (home == null) home = mid + off;
      out.push({p, pts, at: pts.map((q, i) => [q.lat, lons[i] + off])});
    }
    return out;
  }
  function tip(...lines) { return h('div', {}, lines.map(t => h('div', {}, t))); }
  function icon(cls, size, ...kids) { return L.divIcon({className: cls, iconSize: [size, size], html: h('div', {}, ...kids)}); }
  function drawMap() {
    const s = S;
    s.fitBtn.disabled = !pins.some(p => (s.vessels.get(p.mmsi) || {points: []}).points.length);
    if (!s.map) return;
    s.tracks.clearLayers();
    s.shown = unwrap();
    for (const {at} of s.shown) if (at.length > 1) L.polyline(at, {color: '#FFFFFF', weight: 5, interactive: false}).addTo(s.tracks);  // keeps every color legible on sea and land
    for (const {p, pts, at} of s.shown) {
      const color = COLORS[p.slot], last = pts.length - 1;
      if (last) L.polyline(at, {color, weight: 3, interactive: false}).addTo(s.tracks);
      for (const q of s.vessels.get(p.mmsi).stops) {
        let i = pts.findIndex(x => x.t >= q.arrived);
        if (i < 0) i = last;
        const box = h('i'); box.style.borderColor = color;
        L.marker([q.lat, q.lon + 360 * Math.round((at[i][1] - q.lon) / 360)], {icon: icon('tw-tk-stop', 13, box), keyboard: false, zIndexOffset: 500})
          .bindTooltip(tip(`${label(p)}: stop at ${q.port || 'Unknown'}`,
            `${finite(q.arrived) ? timeText(q.arrived) : 'Unknown'} to ${finite(q.departed) ? `${timeText(q.departed)} UTC` : 'now (still there)'}`)).addTo(s.tracks);
      }
      const q = pts[last];
      L.marker(at[last], {icon: icon('tw-tk-last', 20, badge(p)), keyboard: false, zIndexOffset: 1000})
        .bindTooltip(tip(label(p), `Latest position ${timeText(q.t)} UTC`, `${q.sog == null ? 'speed unknown' : `${q.sog.toFixed(1)} kn`}`)).addTo(s.tracks);
    }
    if (s.needFit) fit(); else drawTicks();
  }
  function drawTicks() {  // redone per zoom level: a label is dropped where it would cover another one
    const s = S, step = TICK[s.days], taken = [], px = ll => s.map.latLngToLayerPoint(ll);
    s.ticks.clearLayers();
    const hits = (x, y, w, t) => taken.some(b => x < b[0] + b[2] && b[0] < x + w && y < b[1] + b[3] && b[1] < y + t);
    for (const {at} of s.shown || []) { const c = px(at[at.length - 1]); taken.push([c.x - 11, c.y - 11, 22, 22]); }
    const marks = [];
    for (const {p, pts, at} of s.shown || []) {
      let near = null, i = 1;
      for (let t = Math.ceil(pts[0].t / step) * step; t < pts[pts.length - 1].t; t += step) {
        while (pts[i].t < t) i++;
        const a = pts[i - 1], b = pts[i];
        if (!a || b.t - a.t > step) continue;  // no report near that moment, so no claim about where it was
        const f = (t - a.t) / (b.t - a.t), ll = [0, 1].map(k => at[i - 1][k] + (at[i][k] - at[i - 1][k]) * f), c = px(ll);
        if (near && Math.hypot(c.x - near.x, c.y - near.y) < 12) continue;
        near = c;
        marks.push({p, t, ll, c});
        taken.push([c.x - 4, c.y - 4, 8, 8]);
      }
    }
    for (const {p, t, ll, c} of marks) {
      const text = step < DAY ? timeText(t) : dayText(t), w = text.length * 8.2 + 10;   // 13.5px Courier New is ~8.1px per glyph
      const side = [[6, -11], [-w / 2, -29], [-w / 2, 7], [-w - 6, -11]].find(([dx, dy]) => !hits(c.x + dx, c.y + dy, w, 22));  // right, above, below, left
      const tag = side && h('span', {}, text);
      if (side) { taken.push([c.x + side[0], c.y + side[1], w, 22]); tag.style.cssText = `left:${side[0] + 5}px;top:${side[1] + 4}px`; }
      L.marker(ll, {icon: icon('tw-tk-tick', 7, h('i'), tag), keyboard: false})
        .bindTooltip(tip(label(p), `${timeText(t)} UTC`)).addTo(s.ticks);
    }
  }
  function fit() {
    const s = S;
    if (!s.map || !s.shown) return;
    const all = s.shown.flatMap(v => v.at);
    if (!all.length || !s.mapBox.clientWidth) return drawTicks();
    s.needFit = false;
    s.map.fitBounds(L.latLngBounds(all), {padding: [36, 36], maxZoom: 9, animate: false});
    drawTicks();
  }
  function show(p) {
    const s = S, v = s.map && (s.shown || []).find(x => x.p === p);
    if (v) s.map.setView(v.at[v.at.length - 1], Math.max(s.map.getZoom(), 6), {animate: false});
  }

  // ---- voyage legs
  function drawLegs() {
    const s = S;
    s.legs = pins.flatMap(p => (s.vessels.get(p.mmsi) || {legs: []}).legs.map(l => ({p, l})).reverse());  // newest first
    s.copyBtn.disabled = !s.legs.length;
    s.manual.hidden = true;
    const when = t => finite(t) ? timeText(t) : '–', busy = [...s.vessels.values()].some(v => v.loading);
    s.rows.replaceChildren(...(s.legs.length ? s.legs.map(({p, l}) => h('tr', {},
      h('td', {}, badge(p), label(p)), h('td', {}, l.from || 'Unknown'), h('td', {}, l.to || 'Unknown'),
      h('td', {}, when(l.departed)), h('td', {}, l.arrived == null ? 'under way' : when(l.arrived)),
      h('td', {class: 'num'}, finite(l.distance_nm) ? Math.round(l.distance_nm).toLocaleString('en-US') : '–'), h('td', {class: 'num'}, fixed(l.avg_speed_kn, 1)),
      h('td', {class: 'num'}, finite(l.cargo_bbl) ? TWMarketsChart.compact(l.cargo_bbl) : '–'), h('td', {}, l.state || 'unknown')))
      : [h('tr', {}, h('td', {colspan: HEAD.length}, !pins.length ? 'Pin a vessel to see its voyages.' : busy ? 'Loading…' : `No voyage legs found in the last ${s.days} days.`))]));
  }
  function csv() {
    const cell = v => { const t = v == null ? '' : String(v); return `"${(/^\s*[=+\-@]/.test(t) ? "'" + t : t).replace(/"/g, '""')}"`; };  // a leading ' stops spreadsheets running it
    const iso = t => finite(t) ? new Date(t).toISOString().slice(0, 16).replace('T', ' ') : '';
    const rows = S.legs.map(({p, l}) => [p.name, p.mmsi, p.cls, l.from || 'Unknown', l.to || 'Unknown', iso(l.departed), l.arrived == null ? 'under way' : iso(l.arrived),
      l.distance_nm, l.avg_speed_kn, l.cargo_bbl, l.state]);
    return [['Vessel', 'MMSI', 'Class', 'From', 'To', 'Departed (UTC)', 'Arrived (UTC)', 'Distance (nm)', 'Average speed (kn)', 'Cargo (bbl)', 'State'], ...rows]
      .map(r => r.map(cell).join(',')).join('\r\n');
  }
  async function copyCsv() {
    const s = S, n = s.legs.length, text = csv();
    let done = false;
    try { await navigator.clipboard.writeText(text); done = true; } catch (e) { /* blocked or missing: use the old way */ }
    if (S !== s) return;
    const area = h('textarea', {class: 'tw-mc-field tw-tk-manual', readonly: true, 'aria-label': 'Voyage legs as CSV'});
    if (!done) {
      area.value = text;
      s.manual.replaceChildren(area);
      s.manual.hidden = false;
      area.select();
      try { done = document.execCommand('copy'); } catch (e) { /* shown for copying by hand */ }
      if (done) { s.manual.hidden = true; s.copyBtn.focus(); }
    }
    s.said.textContent = done ? `Copied ${n} ${n === 1 ? 'leg' : 'legs'} to the clipboard.` : 'Copying is blocked here. Press Ctrl+C to copy the text below.';
    clearTimeout(s.sayTimer);
    if (done) s.sayTimer = setTimeout(() => { s.said.textContent = ''; }, 5000);
  }

  (window.TWScreens = window.TWScreens || {}).tracker = {title: 'TANKER.WATCH / TRACKER', mount, unmount, onMessage, pin: mmsi => pin(mmsi)};
  if (window.TW && window.TW.registerScreen) {
    window.TW.registerScreen('tracker', {init() {}, enter() { return mount(document.querySelector('#screen-tracker .planned-body')); },
      leave: unmount, refresh() {}, onWs: onMessage});
  }
})();
