/* TankerWatch — application shell (plain ES2020, no build step).
 *
 * Responsibilities:
 *   - Win95 chrome behaviour: menus (Alt+letter accelerators), toolbar, Explorer tree (arrow keys),
 *     status bar (connector LEDs, data mode, WS state, message counter, UTC clock), modal dialogs.
 *   - Hash router for #dashboard #map #fleet #cargo #signals #trading #connectors #settings.
 *   - REST client for /api/* and a WebSocket client for /ws with exponential-backoff reconnect.
 *   - A single in-memory store (vessels / aircraft / prices / signal / portfolio / status / config)
 *     that screens render from. Position updates are batched and flushed to TWMap at most ~2×/s;
 *     tables are re-rendered on a throttle, never per message.
 *
 * It calls (but does not define) the TWMap and TWCharts globals from map.js / charts.js and the
 * TWIcons global from icons.js. Every call into them is guarded so the shell still renders when
 * a module is missing or the API is unreachable (empty states in Win95 message-box style).
 */
(function () {
  'use strict';

  /* ======================================================================
   * Small helpers
   * ==================================================================== */
  const $ = (sel, root) => (root || document).querySelector(sel);
  const $$ = (sel, root) => Array.from((root || document).querySelectorAll(sel));
  const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
  }[c]));
  const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));
  const isNum = (v) => typeof v === 'number' && Number.isFinite(v);
  /** Numeric coercion: null/undefined/''/NaN -> `d` (or null). Note Number(null) is 0, so guard it. */
  const num = (v, d) => {
    if (v === null || v === undefined || v === '' || typeof v === 'boolean') return d === undefined ? null : d;
    const n = Number(v); return Number.isFinite(n) ? n : (d === undefined ? null : d);
  };
  const icon = (name, size) => (window.TWIcons && TWIcons.svg ? TWIcons.svg(name, size || 16) : '');

  const COLORS = {
    navy: '#000080', navy2: '#1084D0', teal: '#008080', amber: '#FFB000', red: '#C00000',
    green: '#008000', magenta: '#800080', grey: '#808080', black: '#000000', phosphor: '#33FF33'
  };
  const STATE_COLOR = { laden: COLORS.red, ballast: COLORS.teal, partial: COLORS.amber, unknown: COLORS.grey };

  /** Number formatting (Courier-friendly, compact). */
  const fmt = {
    int(v) { v = num(v); return v === null ? '—' : Math.round(v).toLocaleString('en-US'); },
    fixed(v, d) { v = num(v); return v === null ? '—' : v.toFixed(d === undefined ? 2 : d); },
    compact(v, d) {
      v = num(v); if (v === null) return '—';
      const a = Math.abs(v);
      if (a >= 1e9) return (v / 1e9).toFixed(d === undefined ? 2 : d) + 'B';
      if (a >= 1e6) return (v / 1e6).toFixed(d === undefined ? 2 : d) + 'M';
      if (a >= 1e3) return (v / 1e3).toFixed(d === undefined ? 1 : d) + 'k';
      return v.toFixed(a >= 100 ? 0 : 1);
    },
    bbl(v) { const s = fmt.compact(v); return s === '—' ? s : s + ' bbl'; },
    money(v, d) {
      v = num(v); if (v === null) return '—';
      const sign = v < 0 ? '-' : '';
      return sign + '$' + Math.abs(v).toLocaleString('en-US', { minimumFractionDigits: d === undefined ? 2 : d, maximumFractionDigits: d === undefined ? 2 : d });
    },
    signed(v, d) { v = num(v); if (v === null) return '—'; return (v > 0 ? '+' : '') + v.toFixed(d === undefined ? 2 : d); },
    pct(v, d) { v = num(v); return v === null ? '—' : (v * 100).toFixed(d === undefined ? 0 : d) + '%'; },
    time(ts) {
      const d = toDate(ts); if (!d) return '—';
      return d.toISOString().slice(11, 19);
    },
    dateTime(ts) {
      const d = toDate(ts); if (!d) return '—';
      return d.toISOString().slice(0, 16).replace('T', ' ');
    },
    ago(ts) {
      const d = toDate(ts); if (!d) return '—';
      const s = Math.max(0, (nowMs() - d.getTime()) / 1000);
      if (s < 60) return Math.round(s) + 's ago';
      if (s < 3600) return Math.round(s / 60) + 'm ago';
      if (s < 86400) return (s / 3600).toFixed(1) + 'h ago';
      return (s / 86400).toFixed(1) + 'd ago';
    }
  };

  /** Server "now" in ms: wall clock plus the simulated-clock offset reported by /api/status. */
  let clockOffsetMs = 0;
  const nowMs = () => Date.now() + clockOffsetMs;

  function toDate(ts) {
    if (ts == null || ts === '') return null;
    if (ts instanceof Date) return isNaN(ts) ? null : ts;
    if (typeof ts === 'number') return new Date(ts < 1e12 ? ts * 1000 : ts);
    const d = new Date(ts);
    return isNaN(d) ? null : d;
  }
  const toMs = (ts) => { const d = toDate(ts); return d ? d.getTime() : null; };

  /** Accept a bare array or any of the usual {items:[...]} wrappers the API might use. */
  function asList(x, ...keys) {
    if (Array.isArray(x)) return x;
    if (x && typeof x === 'object') {
      for (const k of [...keys, 'items', 'data', 'results', 'rows', 'list']) {
        if (Array.isArray(x[k])) return x[k];
      }
    }
    return [];
  }

  /* ======================================================================
   * REST client
   * ==================================================================== */
  const api = {
    async request(method, path, body) {
      const opts = { method, headers: { Accept: 'application/json' } };
      if (body !== undefined) { opts.headers['Content-Type'] = 'application/json'; opts.body = JSON.stringify(body); }
      const res = await fetch(path, opts);
      let data = null;
      const text = await res.text();
      if (text) { try { data = JSON.parse(text); } catch (e) { data = { detail: text }; } }
      if (!res.ok) {
        const err = new Error((data && (data.detail || data.error || data.message)) || (res.status + ' ' + res.statusText));
        err.status = res.status; err.data = data;
        throw err;
      }
      return data;
    },
    get(path) { return api.request('GET', path); },
    post(path, body) { return api.request('POST', path, body === undefined ? {} : body); },
    put(path, body) { return api.request('PUT', path, body); }
  };
  /** GET that returns `fallback` on any failure (used for optional / not-yet-available endpoints). */
  async function tryGet(path, fallback) { try { return await api.get(path); } catch (e) { return fallback; } }

  /* ======================================================================
   * Store
   * ==================================================================== */
  const store = {
    vessels: new Map(),        // mmsi -> flat vessel record
    aircraft: new Map(),       // icao24 -> aircraft
    prices: {},                // symbol -> [{ts, close}]
    signal: null,
    signals: [],
    portfolio: null,
    orders: [],
    connectors: [],            // ConnectorStatus[]
    dataMode: null,
    config: null,
    summary: null,
    regions: [],
    backtest: null,
    selectedMmsi: null,        // selected vessel for #cargo (JS variable, not in the hash)
    wsMessages: 0,
    newMessages: 0,
    logLines: 0,
    apiOnline: null
  };

  /** Flat vessel record from an API item that may be nested {static,position,cargo} or flat. */
  function normVessel(item) {
    if (!item || typeof item !== 'object') return null;
    const st = item.static || item.vessel || item.info || null;
    const pos = item.position || item.pos || item.last_position || item.latest_position || null;
    const cg = item.cargo || item.estimate || item.cargo_estimate || null;
    const out = {};
    const take = (src, keys) => { if (!src) return; for (const k of keys) if (src[k] !== undefined && src[k] !== null) out[k] = src[k]; };
    const STATIC = ['mmsi', 'imo', 'name', 'ship_type', 'length_m', 'beam_m', 'design_draught_m', 'dwt_t', 'vessel_class', 'destination', 'eta', 'flag', 'updated_at'];
    const POS = ['mmsi', 'ts', 'lat', 'lon', 'sog_kn', 'cog_deg', 'heading_deg', 'nav_status', 'draught_m', 'source'];
    const CARGO = ['mmsi', 'draught_m', 'sog_kn', 'laden_fraction', 'cargo_tonnes', 'cargo_bbl', 'method', 'confidence', 'state'];
    if (st || pos || cg) {
      take(st, STATIC); take(pos, POS); take(cg, CARGO);
      if (cg && cg.ts) out.cargo_ts = cg.ts;
      if (pos && pos.ts) out.ts = pos.ts;
    } else {
      take(item, STATIC); take(item, POS); take(item, CARGO);
      if (item.cargo_ts) out.cargo_ts = item.cargo_ts;
      if (item.region) out.region = item.region;
    }
    if (item.region) out.region = item.region;
    if (out.mmsi === undefined) return null;
    out.mmsi = Number(out.mmsi);
    if (!out.state) out.state = 'unknown';
    return out;
  }

  function mergeVessel(partial) {
    if (!partial || partial.mmsi === undefined) return null;
    const mmsi = Number(partial.mmsi);
    let rec = store.vessels.get(mmsi);
    if (!rec) { rec = { mmsi, state: 'unknown' }; store.vessels.set(mmsi, rec); }
    for (const k of Object.keys(partial)) if (partial[k] !== undefined && partial[k] !== null) rec[k] = partial[k];
    return rec;
  }

  /** Flat record for the map module: everything TWMap could want, all on one object. */
  function vesselList() { return Array.from(store.vessels.values()).filter((v) => isNum(num(v.lat)) && isNum(num(v.lon))); }
  function aircraftList() { return Array.from(store.aircraft.values()); }

  /* ======================================================================
   * Map module bridge — one Leaflet instance, moved between screens
   * ==================================================================== */
  const mapBridge = {
    ready: false,
    init() {
      if (this.ready) return true;
      if (!(window.TWMap && typeof TWMap.init === 'function')) return false;
      try {
        TWMap.init('dash-map');
        this.ready = true;
        const ph = $('#map-placeholder'); if (ph) ph.remove();
        this.setVessels(); this.setAircraft();
      } catch (e) {
        log('map init failed: ' + e.message, 'error');
        const ph = $('#map-placeholder'); if (ph) ph.textContent = 'MAP MODULE ERROR';
      }
      return this.ready;
    },
    /** Reparent the map host into another slot (dashboard / map / cargo). */
    moveTo(slotId) {
      const host = $('#map-host'); const slot = document.getElementById(slotId);
      if (!host || !slot) return;
      if (host.parentElement !== slot) {
        // A vessel popup opened on one screen must not follow the shared map onto the next one.
        try { if (window.TWMap && typeof TWMap.select === 'function') TWMap.select(null); } catch (e) { /* ignore */ }
        slot.appendChild(host);
      }
      this.invalidate();
    },
    invalidate() {
      const run = () => {
        try {
          if (window.TWMap && typeof TWMap.invalidate === 'function') TWMap.invalidate();
          else if (window.TWMap && TWMap.map && typeof TWMap.map.invalidateSize === 'function') TWMap.map.invalidateSize();
          else window.dispatchEvent(new Event('resize'));
        } catch (e) { /* ignore */ }
      };
      requestAnimationFrame(run); setTimeout(run, 120);
    },
    setVessels() { if (this.ready) { try { TWMap.setVessels(vesselList()); } catch (e) { /* ignore */ } } },
    setAircraft() { if (this.ready) { try { TWMap.setAircraft(aircraftList()); } catch (e) { /* ignore */ } } },
    focus(mmsi, track) {
      if (!this.ready) return;
      try {
        if (track && typeof TWMap.setTrack === 'function') TWMap.setTrack(mmsi, track);
        TWMap.focus(mmsi);
      } catch (e) { /* ignore */ }
    },
    setLayer(name, on) { if (this.ready) { try { TWMap.setLayer(name, !!on); } catch (e) { /* ignore */ } } }
  };

  /* Batched map flush: many WS messages -> one setVessels call. */
  let flushTimer = null; let vesselsDirty = false; let aircraftDirty = false;
  function scheduleFlush() {
    if (flushTimer) return;
    flushTimer = setTimeout(() => {
      flushTimer = null;
      if (vesselsDirty) { vesselsDirty = false; mapBridge.setVessels(); screens.fleet.scheduleRender(); screens.dashboard.updateMapMeta(); screens.map.updateCount(); }
      if (aircraftDirty) { aircraftDirty = false; mapBridge.setAircraft(); screens.dashboard.updateMapMeta(); screens.map.updateCount(); }
    }, 450);
  }

  /* ======================================================================
   * Charts bridge (guards TWCharts)
   * ==================================================================== */
  const charts = {
    ok() { return !!(window.TWCharts); },
    line(el, series, opts) { if (el && this.ok() && TWCharts.line) { try { TWCharts.line(el, series, opts || {}); } catch (e) { /* ignore */ } } },
    bars(el, items) { if (el && this.ok() && TWCharts.bars) { try { TWCharts.bars(el, items); } catch (e) { /* ignore */ } } },
    spark(el, values) { if (el && this.ok() && TWCharts.spark) { try { TWCharts.spark(el, values); } catch (e) { /* ignore */ } } },
    gauge(el, value, label) { if (el && this.ok() && TWCharts.gauge) { try { TWCharts.gauge(el, value, label); } catch (e) { /* ignore */ } } }
  };

  /* ======================================================================
   * Generic widgets
   * ==================================================================== */
  /** Segmented Win95 progress bar; `frac` 0..1, `segments` count. */
  function renderProgress(el, frac, segments) {
    if (!el) return;
    segments = segments || 20;
    frac = clamp(num(frac, 0), 0, 1);
    const lit = Math.round(frac * segments);
    if (el.childElementCount !== segments) {
      el.innerHTML = '';
      for (let i = 0; i < segments; i++) el.appendChild(document.createElement('i'));
    }
    Array.from(el.children).forEach((seg, i) => seg.classList.toggle('off', i >= lit));
  }

  /** Win95 message-box styled empty state. */
  function emptyBox(el, text, opts) {
    if (!el) return;
    opts = opts || {};
    if (text === null) { el.innerHTML = ''; el.classList.add('hidden'); return; }
    el.classList.remove('hidden');
    el.innerHTML =
      '<div class="msgbox" role="note">' +
        '<div class="titlebar"><span class="title">' + esc(opts.title || 'TankerWatch') + '</span></div>' +
        '<div class="mb-body"><span class="mb-icon">' + icon(opts.icon || 'info', 24) + '</span>' +
        '<div class="mb-text">' + esc(text) + (opts.sub ? '<span class="mono">' + esc(opts.sub) + '</span>' : '') + '</div></div>' +
        (opts.button ? '<div class="mb-buttons"><button class="btn default" type="button">' + esc(opts.button) + '</button></div>' : '') +
      '</div>';
    if (opts.button && opts.onClick) $('button', el).addEventListener('click', opts.onClick);
  }
  const NO_DATA = 'No data yet — connectors starting…';

  let toastTimer = null;
  function toast(msg, isError) {
    const t = $('#toast'); if (!t) return;
    t.textContent = msg; t.classList.toggle('error', !!isError); t.classList.add('show');
    clearTimeout(toastTimer); toastTimer = setTimeout(() => t.classList.remove('show'), isError ? 6000 : 3000);
  }

  /** Modal dialog (Win95 message box). Resolves with the chosen button value, or {value, input}. */
  function dialog(opts) {
    opts = opts || {};
    const modal = $('#modal'); const titleEl = $('#dlg-title'); const textEl = $('#dlg-text');
    const iconEl = $('#dlg-icon'); const btns = $('#dlg-buttons'); const inWrap = $('#dlg-input-wrap'); const input = $('#dlg-input');
    const buttons = opts.buttons || [{ label: 'OK', value: true, default: true }, { label: 'Cancel', value: false }];
    const prevFocus = document.activeElement;
    titleEl.textContent = opts.title || 'TankerWatch';
    textEl.textContent = opts.message || '';
    iconEl.innerHTML = icon(opts.icon || 'question', 32);
    btns.innerHTML = '';
    inWrap.classList.toggle('hidden', !opts.input);
    input.value = ''; input.placeholder = (opts.input && opts.input.placeholder) || '';
    input.type = (opts.input && opts.input.password) ? 'password' : 'text';
    modal.classList.add('open');
    return new Promise((resolve) => {
      const finish = (value) => {
        modal.classList.remove('open');
        document.removeEventListener('keydown', onKey, true);
        if (prevFocus && prevFocus.focus) prevFocus.focus();
        resolve(opts.input ? { value, input: input.value } : value);
      };
      let defBtn = null;
      buttons.forEach((b) => {
        const el = document.createElement('button');
        el.type = 'button'; el.className = 'btn' + (b.default ? ' default' : ''); el.textContent = b.label;
        el.addEventListener('click', () => finish(b.value));
        btns.appendChild(el);
        if (b.default) defBtn = el;
      });
      const cancelVal = (buttons.find((b) => b.cancel) || { value: false }).value;
      $('#dlg-x').onclick = () => finish(cancelVal);
      function onKey(e) {
        if (e.key === 'Escape') { e.preventDefault(); finish(cancelVal); }
        else if (e.key === 'Enter' && !(e.target && e.target.tagName === 'BUTTON')) { e.preventDefault(); finish(defBtn ? buttons.find((b) => b.default).value : buttons[0].value); }
        else if (e.key === 'Tab') {
          const focusables = $$('button, input', modal).filter((x) => !x.classList.contains('hidden') && x.offsetParent !== null);
          if (!focusables.length) return;
          const i = focusables.indexOf(document.activeElement);
          if (e.shiftKey && (i <= 0)) { e.preventDefault(); focusables[focusables.length - 1].focus(); }
          else if (!e.shiftKey && i === focusables.length - 1) { e.preventDefault(); focusables[0].focus(); }
        }
      }
      document.addEventListener('keydown', onKey, true);
      setTimeout(() => { (opts.input ? input : (defBtn || btns.firstChild)).focus(); }, 0);
    });
  }
  /** The bot's internal order note ("signal oil_supply_composite long +0.26 | flatten") in plain words. */
  function plainOrderNote(o) {
    o = o || {}; const n = String(o.note || '').trim();
    const m = n.match(/^signal\s+(\S+)\s+(long|short|flat)\s+([+-]?\d+(?:\.\d+)?)(.*)$/i);
    if (!m) return n || '—';
    const dir = m[2].toLowerCase(); const score = m[3];
    let s = dir === 'flat' ? 'Signal went flat (score ' + score + ')' : 'Signal says ' + dir + ' (score ' + score + ')';
    const side = String(o.side || '').toLowerCase();
    if (/flatten/i.test(m[4]) || o.flatten) s += ' — closing the position';
    else if (/trim/i.test(m[4]) || o.kind === 'trim') s += ' — trimming to the size limit';
    else if ((dir === 'long' && side === 'sell') || (dir === 'short' && side === 'buy')) s += ' — resizing to the new score';
    return s;
  }
  const confirmBox = (title, message, okLabel, ic) => dialog({ title, message, icon: ic || 'question', buttons: [{ label: okLabel || 'OK', value: true, default: true }, { label: 'Cancel', value: false, cancel: true }] });
  const alertBox = (title, message, ic) => dialog({ title, message, icon: ic || 'info', buttons: [{ label: 'OK', value: true, default: true, cancel: true }] });

  /* ======================================================================
   * Terminal log
   * ==================================================================== */
  const MAX_LOG = 400;
  function log(msg, level, ts) {
    const lines = $('#terminal-lines'); const term = $('#terminal');
    if (!lines) return;
    const div = document.createElement('div');
    div.className = 'tline' + (level === 'warn' || level === 'warning' ? ' warn' : level === 'error' ? ' error' : level === 'debug' ? ' dim' : '');
    div.textContent = '[' + fmt.time(ts || new Date()) + '] ' + msg;
    const atBottom = term.scrollTop + term.clientHeight >= term.scrollHeight - 24;
    lines.appendChild(div);
    store.logLines++;
    while (lines.childElementCount > MAX_LOG) lines.removeChild(lines.firstChild);
    if (atBottom) term.scrollTop = term.scrollHeight;
    const c = $('#log-count'); if (c) c.textContent = lines.childElementCount + ' lines';
  }
  function logEvent(data) {
    if (data == null) return;
    if (typeof data === 'string') { log(data); return; }
    const level = data.level || data.levelname || 'info';
    const src = data.source || data.logger || data.name || '';
    const msg = data.message || data.msg || data.text || data.detail || JSON.stringify(data);
    log((src ? src + ': ' : '') + msg, String(level).toLowerCase(), data.ts || data.time);
  }

  /* ======================================================================
   * WebSocket client with backoff
   * ==================================================================== */
  const ws = {
    sock: null, attempt: 0, timer: null, closedByUs: false,
    url() { const proto = location.protocol === 'https:' ? 'wss:' : 'ws:'; return proto + '//' + location.host + '/ws'; },
    connect() {
      if (this.sock && (this.sock.readyState === WebSocket.OPEN || this.sock.readyState === WebSocket.CONNECTING)) return;
      let s;
      try { s = new WebSocket(this.url()); } catch (e) { this.scheduleReconnect(); return; }
      this.sock = s;
      setWsState('connecting');
      s.onopen = () => { this.attempt = 0; setWsState('live'); log('ws: connected to ' + this.url()); };
      s.onmessage = (ev) => { try { onWsMessage(JSON.parse(ev.data)); } catch (e) { /* malformed frame */ } };
      s.onerror = () => { /* onclose follows */ };
      s.onclose = () => { setWsState('offline'); this.sock = null; if (!this.closedByUs) this.scheduleReconnect(); };
    },
    scheduleReconnect() {
      if (this.timer) return;
      const delay = Math.min(30000, 1000 * Math.pow(2, this.attempt)) + Math.random() * 500;
      this.attempt = Math.min(this.attempt + 1, 6);
      if (this.attempt === 1) log('ws: disconnected — retrying with backoff', 'warn');
      this.timer = setTimeout(() => { this.timer = null; this.connect(); }, delay);
    }
  };
  function setWsState(state) {
    const led = $('#ws-led'); const txt = $('#ws-text');
    if (led) led.className = 'led ' + (state === 'live' ? 'green' : state === 'connecting' ? 'amber' : 'red');
    if (txt) txt.textContent = state === 'live' ? 'WS live' : state === 'connecting' ? 'WS connecting' : 'WS offline';
  }

  function onWsMessage(frame) {
    if (!frame || typeof frame !== 'object') return;
    const topic = frame.topic; const data = frame.data;
    store.wsMessages++; store.newMessages++;
    const mc = $('#msg-count'); if (mc) mc.textContent = fmt.int(store.newMessages);
    const cur = screens[current]; if (cur && typeof cur.onWs === 'function') { try { cur.onWs(topic, data); } catch (e) { /* screen bug must not kill the feed */ } }
    if (current === 'dashboard') fanOutToCards(topic, data);
    switch (topic) {
      case 'position': {
        const items = Array.isArray(data) ? data : [data];
        for (const p of items) { const v = normVessel(p); if (v) mergeVessel(v); }
        vesselsDirty = true; scheduleFlush();
        break;
      }
      case 'static': {
        const items = Array.isArray(data) ? data : [data];
        for (const s of items) { const v = normVessel(s); if (v) mergeVessel(v); }
        vesselsDirty = true; scheduleFlush();
        break;
      }
      case 'cargo': {
        const items = Array.isArray(data) ? data : [data];
        for (const c of items) { const v = normVessel(c); if (v) { if (c && c.ts) v.cargo_ts = c.ts; mergeVessel(v); } }
        vesselsDirty = true; scheduleFlush();
        if (current === 'cargo' && items.some((c) => c && Number(c.mmsi) === store.selectedMmsi)) screens.cargo.scheduleRefresh();
        break;
      }
      case 'aircraft': {
        const items = Array.isArray(data) ? data : [data];
        for (const a of items) if (a && a.icao24) store.aircraft.set(a.icao24, a);
        evictStaleAircraft();
        aircraftDirty = true; scheduleFlush();
        break;
      }
      case 'price': {
        const items = Array.isArray(data) ? data : [data];
        for (const p of items) if (p && p.symbol) pushPrice(p);
        screens.dashboard.renderWti();
        if (current === 'trading') screens.trading.scheduleRefresh();
        break;
      }
      case 'signal':
        if (data) { store.signal = data; store.signals.push(data); if (store.signals.length > 500) store.signals.shift(); }
        screens.dashboard.renderSignal();
        if (current === 'signals') screens.signals.renderSignal();
        log('signal: ' + (data && data.direction) + ' strength ' + fmt.pct(data && data.strength));
        break;
      case 'order':
        if (data) log('order ' + (data.id || '') + ': ' + data.side + ' ' + data.qty + ' ' + data.symbol + ' [' + data.status + ']');
        if (current === 'trading') screens.trading.scheduleRefresh();
        break;
      case 'fill':
        if (data) log('fill: ' + data.side + ' ' + data.qty + ' ' + data.symbol + ' @ ' + fmt.fixed(data.price));
        if (current === 'trading') screens.trading.scheduleRefresh();
        break;
      case 'status':
        if (data && data.name) {
          const i = store.connectors.findIndex((c) => c.name === data.name);
          if (i >= 0) store.connectors[i] = data; else store.connectors.push(data);
          renderLeds();
          if (current === 'connectors') screens.connectors.render();
        }
        break;
      case 'log':
        logEvent(data);
        break;
      default:
        break;
    }
  }

  function pushPrice(p) {
    const sym = p.symbol; const arr = store.prices[sym] || (store.prices[sym] = []);
    const close = num(p.close !== undefined ? p.close : p.price);
    if (close === null) return;
    const ts = toMs(p.ts) || nowMs();
    const last = arr[arr.length - 1];
    if (last && last.ts === ts) last.close = close; else arr.push({ ts, close });
    if (arr.length > 2000) arr.splice(0, arr.length - 2000);
  }

  /* ======================================================================
   * Status bar
   * ==================================================================== */
  function renderLeds() {
    const row = $('#led-row'); if (!row) return;
    const html = store.connectors.map((c) =>
      '<span class="ledwrap" title="' + esc(c.name + ': ' + c.state + (c.detail ? ' — ' + c.detail : '')) + '"><span class="led ' + esc(c.state || 'idle') + '"></span>' + esc(shortName(c.name)) + '</span>'
    ).join('');
    if (row.innerHTML !== html) row.innerHTML = html;
    const mode = $('#status-mode'); if (mode) mode.textContent = 'MODE: ' + (store.dataMode ? String(store.dataMode).toUpperCase() : '—');
  }
  const shortName = (n) => ({ aisstream: 'AIS', aishub: 'HUB', datalastic: 'DLT', flights: 'ADS-B', prices: 'PX', weather: 'WX', simulator: 'SIM', ai_analyst: 'AI', alpaca: 'ALP', ibkr: 'IB', paper: 'PAPER' }[n] || String(n).slice(0, 5).toUpperCase());
  function setStatusText(t) { const el = $('#status-text'); if (el) el.textContent = t; }

  function startClock() {
    const el = $('#clock');
    const tick = () => {
      if (!el) return;
      if (Math.abs(clockOffsetMs) > 60000) {
        // simulation mode: the fleet clock runs ahead of the wall clock; show the simulated date+time
        const d = new Date(nowMs()); el.textContent = 'SIM ' + d.toISOString().slice(5, 16).replace('T', ' ');
        el.title = 'Simulated clock (x' + ((store.config && store.config.connectors && store.config.connectors.simulator && store.config.connectors.simulator.speed_factor) || 60) + ' real time). Wall clock ' + new Date().toISOString().slice(11, 19) + ' UTC';
      } else { el.textContent = new Date().toISOString().slice(11, 19) + ' UTC'; el.title = ''; }
    };
    tick(); setInterval(tick, 1000);
  }

  /* ======================================================================
   * Chrome: menus, toolbar, tree, window buttons
   * ==================================================================== */
  const SCREENS = [
    { id: 'today', label: 'Today', icon: 'info', key: 'O' },
    { id: 'dashboard', label: 'Dashboard', icon: 'grid', key: 'D' },
    { id: 'map', label: 'Map', icon: 'globe', key: 'M' },
    { id: 'fleet', label: 'Fleet', icon: 'ship', key: 'F' },
    { id: 'cargo', label: 'Cargo', icon: 'barrel', key: 'C' },
    { id: 'signals', label: 'Signals', icon: 'signal', key: 'S' },
    { id: 'trading', label: 'Trading', icon: 'dollar', key: 'T' },
    { id: 'connectors', label: 'Connectors', icon: 'plug', key: 'N' },
    { id: 'settings', label: 'Settings', icon: 'gear', key: 'E' },
    /* SPEC.md Addendum 2 modules — routed here; the screen bodies plug in via TW.registerScreen(id, def). */
    { id: 'markets', label: 'Markets', icon: 'chart', key: 'K', planned: 'Watchlist of oil instruments + equities with live interactive candle/line charts (GET /api/markets/watchlist, /api/prices?symbol=&range=).' },
    { id: 'compare', label: 'Compare', icon: 'list', key: 'P', planned: 'Day cohorts (normal / up / down / tagged days) overlaid per metric with stats (GET /api/compare/days, /api/compare).' },
    { id: 'tracker', label: 'Tracker', icon: 'globe', key: 'R', planned: 'Up to 6 pinned vessels: trajectories on the map, synced speed/draught/laden charts, voyage legs (GET /api/vessels/{mmsi}/legs).' },
    { id: 'race', label: 'Race', icon: 'dollar', key: 'Y', planned: 'Three trading rules against just holding oil, with pretend money on live prices (GET /api/race).' }
  ];

  const MENUS = [
    { label: 'File', key: 'F', items: [
      { label: 'Save configuration', shortcut: 'Ctrl+S', action: () => screens.settings.save() },
      { label: 'Reload configuration', action: () => loadConfig(true) },
      { sep: true },
      { label: 'Export fleet as CSV', action: () => screens.fleet.exportCsv() },
      { sep: true },
      { label: 'Exit', shortcut: 'Alt+F4', action: () => closeWindow() }
    ] },
    { label: 'View', key: 'V', items: SCREENS.map((s) => ({ label: s.label, shortcut: 'Alt+' + s.key, action: () => navigate(s.id) })).concat([
      { sep: true },
      { label: 'Toggle CRT scanlines', action: () => setCrt(!document.body.classList.contains('crt'), true) },
      { label: 'Toggle large text', action: () => setLargeText(!document.documentElement.classList.contains('large-text')) },
      { label: 'Refresh current screen', shortcut: 'F5', action: () => refreshCurrent() }
    ]) },
    { label: 'Data', key: 'D', items: [
      { label: 'Start all connectors', action: () => screens.connectors.startAll() },
      { label: 'Stop all connectors', action: () => screens.connectors.stopAll() },
      { sep: true },
      { label: 'Recompute signal now', action: () => screens.signals.recompute() },
      { label: 'Run backtest', action: () => { navigate('signals'); screens.signals.runBacktest(); } }
    ] },
    { label: 'Trading', key: 'T', items: [
      { label: 'Start bot', action: () => screens.trading.startBot() },
      { label: 'Stop bot', action: () => screens.trading.stopBot() },
      { label: 'Reset paper account', action: () => screens.trading.resetBot() },
      { sep: true },
      { label: 'Live trading lock…', action: () => { navigate('trading'); screens.trading.toggleLive(); } }
    ] },
    { label: 'Help', key: 'H', items: [
      { label: 'Method (how cargo is estimated)', action: () => alertBox('TankerWatch — Method',
        'Displacement Δ = Cb · L · B · T · ρ (ρ = 1.025 t/m³).\nCargo ≈ Δ(T observed) − Δ(T ballast), scaled so design draught ⇒ ~97% of DWT.\nladen_fraction = (T − 0.42·T_design) / (0.58·T_design), clamped 0..1.\nSpeed is a secondary cue when AIS draught is missing or stale.\nBarrels = tonnes × 7.33 (configurable).', 'info') },
      { label: 'Keyboard shortcuts', action: () => alertBox('Keyboard', 'Alt+F/V/D/T/H  open menus\nAlt+D/M/F/C/S/T/N/E  jump to screen\n↑ ↓ in the tree  move, Enter opens\nF5  refresh screen\nEsc  close menu / dialog', 'info') },
      { sep: true },
      { label: 'About TankerWatch', action: () => alertBox('About TankerWatch', 'TankerWatch ' + (store.version || '0.1.0') + '\nTanker tracking, cargo-on-water estimation and paper trading of oil funds (USO/BNO) with practice money.\nFutures are reference prices only; real money is off. Simulation mode works fully offline.', 'ship') }
    ] }
  ];

  function withAccelerator(label, key) {
    const i = label.toUpperCase().indexOf(key.toUpperCase());
    if (i < 0) return esc(label);
    return esc(label.slice(0, i)) + '<u>' + esc(label[i]) + '</u>' + esc(label.slice(i + 1));
  }

  function buildMenubar() {
    const bar = $('#menubar'); if (!bar) return;
    bar.innerHTML = '';
    MENUS.forEach((m) => {
      const wrap = document.createElement('div'); wrap.className = 'menu';
      const btn = document.createElement('button'); btn.type = 'button'; btn.innerHTML = withAccelerator(m.label, m.key);
      btn.setAttribute('aria-haspopup', 'true'); btn.setAttribute('aria-expanded', 'false');
      const dd = document.createElement('div'); dd.className = 'menu-dropdown'; dd.setAttribute('role', 'menu');
      m.items.forEach((it) => {
        if (it.sep) { const s = document.createElement('div'); s.className = 'menu-sep'; dd.appendChild(s); return; }
        const b = document.createElement('button'); b.type = 'button'; b.className = 'menu-item'; b.setAttribute('role', 'menuitem');
        b.innerHTML = '<span>' + esc(it.label) + '</span>' + (it.shortcut ? '<span class="shortcut">' + esc(it.shortcut) + '</span>' : '');
        b.addEventListener('click', () => { closeMenus(); it.action(); });
        dd.appendChild(b);
      });
      wrap.appendChild(btn); wrap.appendChild(dd); bar.appendChild(wrap);
      btn.addEventListener('click', () => toggleMenu(wrap));
      btn.addEventListener('mouseenter', () => { if ($('.menu.open') && !wrap.classList.contains('open')) openMenu(wrap); });
      wrap.addEventListener('keydown', (e) => {
        const items = $$('.menu-item', dd);
        const i = items.indexOf(document.activeElement);
        if (e.key === 'ArrowDown') { e.preventDefault(); if (!wrap.classList.contains('open')) openMenu(wrap); (items[i + 1] || items[0]).focus(); }
        else if (e.key === 'ArrowUp') { e.preventDefault(); (items[i - 1] || items[items.length - 1]).focus(); }
        else if (e.key === 'ArrowRight' || e.key === 'ArrowLeft') {
          e.preventDefault(); const menus = $$('.menu', bar); const j = menus.indexOf(wrap);
          const next = menus[(j + (e.key === 'ArrowRight' ? 1 : -1) + menus.length) % menus.length];
          openMenu(next); const first = $('.menu-item', next); if (first) first.focus();
        }
        else if (e.key === 'Escape') { closeMenus(); btn.focus(); }
      });
    });
    document.addEventListener('mousedown', (e) => { if (!e.target.closest('.menu')) closeMenus(); });
  }
  function openMenu(wrap) { closeMenus(); wrap.classList.add('open'); $('button', wrap).setAttribute('aria-expanded', 'true'); }
  function toggleMenu(wrap) { if (wrap.classList.contains('open')) closeMenus(); else openMenu(wrap); }
  function closeMenus() { $$('.menu.open').forEach((m) => { m.classList.remove('open'); $('button', m).setAttribute('aria-expanded', 'false'); }); }

  function buildToolbar() {
    const tb = $('#toolbar'); if (!tb) return;
    tb.innerHTML = '';
    SCREENS.filter((s) => !s.planned).forEach((s, i) => {
      if (i === 2 || i === 5 || i === 7) { const sep = document.createElement('span'); sep.className = 'tsep'; tb.appendChild(sep); }
      const b = document.createElement('button'); b.type = 'button'; b.className = 'tbtn'; b.dataset.screen = s.id;
      b.title = s.label + ' (Alt+' + s.key + ')';
      b.innerHTML = icon(s.icon, 24) + '<span>' + esc(s.label) + '</span>';
      b.addEventListener('click', () => navigate(s.id));
      tb.appendChild(b);
    });
    const spacer = document.createElement('span'); spacer.className = 'spacer'; tb.appendChild(spacer);
    const addr = document.createElement('div'); addr.className = 'addr';
    addr.innerHTML = '<span>Address</span><input type="text" id="addr" value="tw://dashboard" aria-label="Address">';
    tb.appendChild(addr);
    $('#addr', addr).addEventListener('keydown', (e) => {
      if (e.key === 'Enter') { const v = e.target.value.replace(/^tw:\/\//, '').replace(/^#/, '').split('/')[0]; if (SCREENS.some((s) => s.id === v)) navigate(v); else toast('Unknown screen: ' + v, true); }
    });
  }

  function buildTree() {
    const tree = $('#tree'); if (!tree) return;
    tree.innerHTML =
      '<li role="treeitem" aria-expanded="true" id="tree-root">' +
        '<div class="tree-node" tabindex="0" data-root="1"><span class="expander" aria-hidden="true">▾</span>' + icon('folder', 16) + '<span class="label">TankerWatch</span></div>' +
        '<ul role="group">' + SCREENS.filter((s) => !s.planned).map(treeItem).join('') +
          '<li role="treeitem" aria-expanded="true" id="tree-modules"><div class="tree-node" tabindex="-1" data-group="1"><span class="expander" aria-hidden="true">▾</span>' + icon('folder', 16) + '<span class="label">Modules</span></div>' +
            '<ul role="group">' + SCREENS.filter((s) => s.planned).map(treeItem).join('') + '</ul></li>' +
        '</ul>' +
      '</li>';
    function treeItem(s) {
      return '<li role="none"><a class="tree-node" role="treeitem" tabindex="-1" href="#' + s.id + '" data-screen="' + s.id + '">' + icon(s.icon, 16) + '<span class="label">' + esc(s.label) + '</span><span class="badge" id="tree-badge-' + s.id + '"></span></a></li>';
    }
    const grp = $('#tree-modules'); const grpNode = $('[data-group]', grp);
    if (!SCREENS.some((x) => x.planned)) grp.style.display = 'none';
    const toggleGrp = () => { grp.classList.toggle('collapsed'); const open = !grp.classList.contains('collapsed'); grp.setAttribute('aria-expanded', open); $('.expander', grpNode).textContent = open ? '▾' : '▸'; };
    $('.expander', grpNode).addEventListener('click', toggleGrp);
    grpNode.addEventListener('dblclick', toggleGrp);
    grpNode.addEventListener('keydown', (e) => { if (e.key === 'Enter' || e.key === ' ' || e.key === 'ArrowRight' && grp.classList.contains('collapsed') || e.key === 'ArrowLeft' && !grp.classList.contains('collapsed')) { e.preventDefault(); e.stopPropagation(); toggleGrp(); } });
    const root = $('#tree-root'); const rootNode = $('[data-root]', root);
    const toggle = () => { root.classList.toggle('collapsed'); const open = !root.classList.contains('collapsed'); root.setAttribute('aria-expanded', open); $('.expander', rootNode).textContent = open ? '▾' : '▸'; };
    $('.expander', rootNode).addEventListener('click', toggle);
    rootNode.addEventListener('dblclick', toggle);
    tree.onkeydown = (e) => {  // one handler: the tree is rebuilt for each added screen, and a second one would move two rows per key
      const nodes = $$('.tree-node', tree).filter((n) => n.offsetParent !== null);
      const i = nodes.indexOf(document.activeElement);
      if (e.key === 'ArrowDown') { e.preventDefault(); (nodes[i + 1] || nodes[nodes.length - 1]).focus(); }
      else if (e.key === 'ArrowUp') { e.preventDefault(); (nodes[i - 1] || nodes[0]).focus(); }
      else if (e.key === 'Home') { e.preventDefault(); nodes[0].focus(); }
      else if (e.key === 'End') { e.preventDefault(); nodes[nodes.length - 1].focus(); }
      else if (e.key === 'ArrowRight') { e.preventDefault(); if (document.activeElement === rootNode) { if (root.classList.contains('collapsed')) toggle(); else nodes[1] && nodes[1].focus(); } }
      else if (e.key === 'ArrowLeft') { e.preventDefault(); if (document.activeElement === rootNode) { if (!root.classList.contains('collapsed')) toggle(); } else rootNode.focus(); }
      else if (e.key === 'Enter' || e.key === ' ') {
        const a = document.activeElement; if (a && a.dataset.screen) { e.preventDefault(); navigate(a.dataset.screen); } else if (a === rootNode) { e.preventDefault(); toggle(); }
      }
    };
  }

  function updateTreeSelection(id) {
    $$('.tree-node', $('#tree')).forEach((n) => {
      const sel = n.dataset.screen === id;
      n.classList.toggle('selected', sel);
      n.setAttribute('tabindex', sel ? '0' : (n.dataset.root ? '0' : '-1'));
      if (sel) n.setAttribute('aria-selected', 'true'); else n.removeAttribute('aria-selected');
    });
    $$('.tbtn', $('#toolbar')).forEach((b) => b.classList.toggle('active', b.dataset.screen === id));
  }

  function bindWindowButtons() {
    const pv = () => (window.pywebview && window.pywebview.api) || null;
    $('#win-min').addEventListener('click', () => { const a = pv(); if (a && a.minimize) a.minimize(); else toast('Minimize is available in the desktop window.'); });
    $('#win-max').addEventListener('click', () => { const a = pv(); if (a && a.toggle_maximize) a.toggle_maximize(); else if (document.fullscreenElement) document.exitFullscreen(); else document.documentElement.requestFullscreen && document.documentElement.requestFullscreen().catch(() => {}); });
    $('#win-close').addEventListener('click', closeWindow);
  }
  async function closeWindow() {
    const ok = await confirmBox('TankerWatch', 'Close TankerWatch? Connectors keep running until the server stops.', 'Close', 'question');
    if (!ok) return;
    const a = (window.pywebview && window.pywebview.api) || null;
    if (a && a.close) a.close(); else { window.close(); toast('Close the browser tab to exit.'); }
  }

  function bindGlobalKeys() {
    document.addEventListener('keydown', (e) => {
      if (e.altKey && !e.ctrlKey && !e.metaKey && e.key.length === 1) {
        const k = e.key.toUpperCase();
        const menu = MENUS.findIndex((m) => m.key === k);
        if (menu >= 0 && !e.shiftKey) {
          e.preventDefault(); const wrap = $$('.menu', $('#menubar'))[menu]; openMenu(wrap); const first = $('.menu-item', wrap); if (first) first.focus(); return;
        }
        const s = SCREENS.find((x) => x.key === k);
        if (s) { e.preventDefault(); navigate(s.id); }
      } else if (e.key === 'F5') { e.preventDefault(); refreshCurrent(); }
      else if (e.key === 'Escape') { closeMenus(); }
      else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 's' && current === 'settings') { e.preventDefault(); screens.settings.save(); }
    });
  }

  /** Addendum 2 "Large text" toggle: +15% on the root font size, remembered in localStorage. */
  function setLargeText(on) {
    document.documentElement.classList.toggle('large-text', !!on);
    const cb = $('#set-large'); if (cb) cb.checked = !!on;
    try { localStorage.setItem('tw.largeText', on ? '1' : '0'); } catch (e) { /* ignore */ }
    mapBridge.invalidate();
    if (window.TWCharts && TWCharts.rerenderAll) { try { TWCharts.rerenderAll(); } catch (e) { /* ignore */ } }
  }

  function setCrt(on, persist) {
    document.body.classList.toggle('crt', !!on);
    const cb = $('#set-crt'); if (cb) cb.checked = !!on;
    try { localStorage.setItem('tw.crt', on ? '1' : '0'); } catch (e) { /* ignore */ }
    if (persist) api.put('/api/config', { ui: { crt: !!on } }).catch(() => {});
  }

  /* ======================================================================
   * Router
   * ==================================================================== */
  let current = null;
  function screenFromHash() {
    const h = (location.hash || '#today').replace(/^#/, '').split(/[/?]/)[0];
    return SCREENS.some((s) => s.id === h) ? h : 'today';
  }
  function navigate(id) { if (location.hash !== '#' + id) location.hash = '#' + id; else route(); }
  function route() {
    const id = screenFromHash();
    if (current && current !== id && screens[current] && screens[current].leave) screens[current].leave();
    $$('.screen').forEach((s) => s.classList.toggle('active', s.dataset.screen === id));
    const prev = current; current = id;
    updateTreeSelection(id);
    const tp = $('#title-path'); if (tp) tp.textContent = '— TANKER.WATCH/' + id.toUpperCase();
    const addr = $('#addr'); if (addr) addr.value = 'tw://' + id;
    document.title = 'TankerWatch — ' + id[0].toUpperCase() + id.slice(1);
    const scr = screens[id];
    if (scr) { if (!scr._inited && scr.init) { scr.init(); scr._inited = true; } if (scr.enter) scr.enter(prev); }
    setStatusText('TANKER.WATCH/' + id.toUpperCase());
  }
  function refreshCurrent() { const s = screens[current]; if (s && s.refresh) { s.refresh(); toast('Refreshed ' + current); } }

  /* ======================================================================
   * Shared loaders
   * ==================================================================== */
  /** Show the 'simulated results prove nothing' line (docs/TRADING_RISK.md) while data_mode is simulation. */
  function simNote(id) {
    const el = document.getElementById(id); if (!el) return;
    el.hidden = store.dataMode !== 'simulation';
  }

  async function loadStatus() {
    const st = await tryGet('/api/status', null);
    if (!st) { if (store.apiOnline !== false) { store.apiOnline = false; log('api: unreachable — showing empty states', 'warn'); } return null; }
    if (store.apiOnline !== true) { store.apiOnline = true; log('api: online'); }
    const conns = asList(st, 'connectors', 'statuses');
    if (conns.length) store.connectors = conns;
    if (!Array.isArray(st)) {
      if (isNum(st.clock_offset_s)) clockOffsetMs = st.clock_offset_s * 1000;
      else if (st.ts) { const t = toMs(st.ts); if (t) clockOffsetMs = t - Date.now(); }
      store.dataMode = st.data_mode || st.mode || (st.config && st.config.data_mode) || store.dataMode;
      if (st.version) store.version = String(st.version);
      simNote('dash-sim-note'); simNote('trading-sim-note');   // status may land after the first PnL render
      if (st.counts) store.counts = st.counts;
      if (st.vessels !== undefined && typeof st.vessels === 'number') store.counts = Object.assign(store.counts || {}, { vessels: st.vessels });
    }
    renderLeds();
    return st;
  }

  async function loadConfig(announce) {
    const cfg = await tryGet('/api/config', null);
    if (cfg) {
      store.config = cfg;
      if (cfg.data_mode) store.dataMode = cfg.data_mode;
      simNote('dash-sim-note'); simNote('trading-sim-note');
      if (cfg.ui && typeof cfg.ui.crt === 'boolean') setCrt(cfg.ui.crt, false);
      renderLeds();
      if (announce) toast('Configuration reloaded');
      if (screens.settings._inited) screens.settings.fill();
    }
    return cfg;
  }

  async function loadVessels() {
    const list = asList(await tryGet('/api/vessels', []), 'vessels');
    for (const item of list) { const v = normVessel(item); if (v) mergeVessel(v); }
    if (list.length) { mapBridge.setVessels(); screens.fleet.scheduleRender(); screens.dashboard.updateMapMeta(); }
    return list.length;
  }
  /** Aircraft older than this (relative to the newest report) are dropped from the client store: without it a
   *  24 h session accumulated every icao24 ever seen, since the server only ever *adds* to the live set. */
  const AIRCRAFT_MAX_AGE_MS = 2 * 3600 * 1000;
  function evictStaleAircraft() {
    let newest = 0;
    for (const a of store.aircraft.values()) { const t = Date.parse(a.ts || a.last_seen || 0); if (t > newest) newest = t; }
    if (!newest) return;
    for (const [k, a] of store.aircraft) { const t = Date.parse(a.ts || a.last_seen || 0); if (!t || newest - t > AIRCRAFT_MAX_AGE_MS) store.aircraft.delete(k); }
  }
  async function loadAircraft() {
    const list = asList(await tryGet('/api/aircraft', []), 'aircraft');
    // The server list *is* the live set: rebuild rather than merge so vanished aircraft disappear here too.
    const fresh = new Map();
    for (const a of list) if (a && a.icao24) fresh.set(a.icao24, a);
    if (list.length || store.aircraft.size) { store.aircraft.clear(); for (const [k, v] of fresh) store.aircraft.set(k, v); }
    evictStaleAircraft();
    if (list.length) { mapBridge.setAircraft(); screens.dashboard.updateMapMeta(); }
  }
  async function loadPrices(symbol) {
    const list = asList(await tryGet('/api/prices?symbol=' + encodeURIComponent(symbol), []), 'prices', 'points');
    if (list.length) { store.prices[symbol] = []; for (const p of list) pushPrice(Object.assign({ symbol }, p)); }
    return store.prices[symbol] || [];
  }
  async function loadSignals() {
    const res = await tryGet('/api/signals', null);
    if (!res) return;
    let list = asList(res, 'signals', 'history');
    if (!list.length && res.latest) list = [res.latest];
    if (!list.length && res.name && res.direction) list = [res];
    if (list.length) {
      list.sort((a, b) => (toMs(a.ts) || 0) - (toMs(b.ts) || 0));
      store.signals = list.slice(-500); store.signal = (res.latest && res.latest.direction) ? res.latest : list[list.length - 1];
    }
  }
  async function loadPortfolio() {
    const pf = await tryGet('/api/trading/portfolio', null);
    if (pf) store.portfolio = pf;
    return pf;
  }

  const instrument = () => (store.config && store.config.trading && store.config.trading.instrument) || 'CL=F';
  const startingCash = () => num(store.config && store.config.trading && store.config.trading.starting_cash, 100000);

  /* ======================================================================
   * Screens
   * ==================================================================== */
  const screens = {};

  /* ---------------- Dashboard ---------------- */
  screens.dashboard = {
    timer: null,
    init() {
      $('#log-clear').addEventListener('click', () => { $('#terminal-lines').innerHTML = ''; $('#log-count').textContent = '0 lines'; });
      $('#terminal').addEventListener('click', () => { store.newMessages = 0; $('#msg-count').textContent = '0'; });
    },
    enter() {
      mapBridge.moveTo('dash-map-slot');
      this.refresh(false, 'enter');
      this.timer = setInterval(() => this.refresh(true), 30000);
    },
    leave() { clearInterval(this.timer); this.timer = null; },
    async refresh(light, reason) {
      const tasks = [this.loadSummary(), loadPrices(instrument()).then(() => this.renderWti()), loadSignals().then(() => this.renderSignal()), loadPortfolio().then(() => this.renderPnl())];
      if (!light) tasks.push(loadVessels(), loadAircraft());
      renderDashboardCards(reason || (light ? 'tick' : 'refresh'));   // cards render once per enter / F5 / 30 s tick
      await Promise.all(tasks);
      this.updateMapMeta();
      store.newMessages = 0; const mc = $('#msg-count'); if (mc) mc.textContent = '0';
    },
    async loadSummary() {
      const s = await tryGet('/api/cargo/summary', null);
      store.summary = s;
      const regions = asList(await tryGet('/api/fleet/regions', []), 'regions');
      if (regions.length) store.regions = regions;
      this.renderKpis();
    },
    kpi(id, value, sub1, sub2, cls) {
      const t = document.getElementById(id); if (!t) return;
      $('.tile-value', t).textContent = value;
      $('.s1', t).textContent = sub1 || '';
      const s2 = $('.s2', t); if (s2) s2.textContent = sub2 || '';
      t.classList.remove('long', 'short', 'pos', 'neg'); if (cls) t.classList.add(cls);
    },
    renderKpis() {
      const s = store.summary || {};
      const pick = (...keys) => { for (const k of keys) if (s[k] !== undefined && s[k] !== null) return num(s[k]); return null; };
      let laden = pick('laden_bbl', 'laden_bbl_at_sea', 'total_laden_bbl', 'bbl_at_sea');
      let ladenVessels = pick('laden_vessels', 'laden_count');
      let total = pick('vessels', 'vessel_count', 'total_vessels');
      if (laden === null && store.vessels.size) {
        laden = 0; ladenVessels = 0; total = store.vessels.size;
        for (const v of store.vessels.values()) { if (v.state === 'laden' || v.state === 'partial') { laden += num(v.cargo_bbl, 0); ladenVessels++; } }
      }
      const storage = pick('floating_storage_bbl', 'floating_storage');
      const loadings = pick('loadings_bbl_per_day', 'loadings');
      const discharges = pick('discharges_bbl_per_day', 'discharges');
      this.kpi('tile-laden', fmt.bbl(laden), ladenVessels !== null ? fmt.int(ladenVessels) + ' laden' : '—', total !== null ? fmt.int(total) + ' tracked' : '');
      this.kpi('tile-storage', fmt.bbl(storage), storage !== null ? 'SOG<1kn, >7d' : NO_DATA.split(' — ')[0], pick('floating_storage_vessels') !== null ? fmt.int(pick('floating_storage_vessels')) + ' ships' : '');
      this.kpi('tile-loadings', loadings !== null ? fmt.compact(loadings) + ' bbl' : '—', discharges !== null ? 'disch ' + fmt.compact(discharges) : '—', '');
      const meta = $('#dash-meta');
      if (meta) meta.textContent = (store.dataMode ? store.dataMode.toUpperCase() : 'NO LINK') + ' · ' + fmt.int(store.vessels.size) + ' vessels · ' + fmt.int(store.aircraft.size) + ' aircraft';
    },
    renderWti() {
      const sym = instrument(); const arr = store.prices[sym] || [];
      const t = $('#tile-wti'); if (!t) return;
      $('.tile-head', t).lastChild.textContent = sym === 'CL=F' ? 'WTI CL=F' : sym === 'BZ=F' ? 'Brent BZ=F' : sym;
      if (!arr.length) { this.kpi('tile-wti', '—', 'no prices yet', ''); return; }
      const last = arr[arr.length - 1]; const prev = arr.length > 1 ? arr[arr.length - 2] : null;
      const chg = prev ? last.close - prev.close : null;
      this.kpi('tile-wti', fmt.fixed(last.close, 2), chg !== null ? fmt.signed(chg, 2) + ' (' + fmt.signed(chg / prev.close * 100, 2) + '%)' : '', fmt.ago(last.ts), chg === null ? null : chg >= 0 ? 'pos' : 'neg');
      charts.spark($('#spark-wti'), arr.slice(-80).map((p) => p.close));
    },
    renderSignal() {
      const s = store.signal;
      const dir = (s && s.direction) || 'flat';
      const dirEl = $('#dash-signal-dir'); dirEl.textContent = dir.toUpperCase(); dirEl.className = 'signal-dir ' + dir;
      $('#dash-signal-z').textContent = 'z ' + (s && s.zscore != null ? fmt.signed(s.zscore, 2) : '—');
      $('#dash-signal-ts').textContent = s ? fmt.dateTime(s.ts) + ' UTC' : '—';
      renderProgress($('#dash-signal-strength'), s ? s.strength : 0, 20);
      $('#dash-signal-strength-txt').textContent = fmt.pct(s ? s.strength : 0);
      $('#dash-signal-explain').textContent = s && s.explanation ? s.explanation : 'No signal computed yet — waiting for fleet statistics.';
      const gv = s ? (dir === 'long' ? 1 : dir === 'short' ? -1 : 0) * clamp(num(s.strength, 0), 0, 1) : 0;
      charts.gauge($('#dash-gauge'), gv, s ? (s.name || 'signal') : 'no signal');
      this.kpi('tile-signal', dir.toUpperCase(), s ? 'strength ' + fmt.pct(s.strength) : NO_DATA.split(' — ')[0], s && s.zscore != null ? 'z ' + fmt.signed(s.zscore, 2) : '', dir === 'flat' ? null : dir);
    },
    renderPnl() {
      const pf = store.portfolio;
      if (!pf) { this.kpi('tile-pnl', '—', 'broker offline', ''); return; }
      const pnl = num(pf.equity, 0) - startingCash();
      this.kpi('tile-pnl', fmt.money(pnl, 0), 'equity ' + fmt.money(pf.equity, 0), (pf.bot_running ? 'BOT ON' : 'bot off') + (pf.halted ? ' HALTED' : ''), pnl >= 0 ? 'pos' : 'neg');
      simNote('dash-sim-note');
      const curve = asList(pf.equity_curve || store.equityCurve || [], 'equity_curve');
      if (curve.length) charts.spark($('#spark-pnl'), curve.slice(-80).map((p) => num(Array.isArray(p) ? p[1] : (p.equity !== undefined ? p.equity : p.value), 0)));
    },
    updateMapMeta() {
      const el = $('#dash-map-meta'); if (el) el.textContent = fmt.int(store.vessels.size) + ' vessels · ' + fmt.int(store.aircraft.size) + ' aircraft';
      const bf = $('#tree-badge-fleet'); if (bf) bf.textContent = store.vessels.size ? fmt.int(store.vessels.size) : '';
      const bm = $('#tree-badge-map'); if (bm) bm.textContent = store.aircraft.size ? fmt.int(store.aircraft.size) + '✈' : '';
      if (this._inited) this.renderKpis();
    }
  };

  /* ---------------- Map ---------------- */
  screens.map = {
    init() {
      $$('#map-controls input[data-layer]').forEach((cb) => {
        cb.addEventListener('change', () => { mapBridge.setLayer(cb.dataset.layer, cb.checked); try { localStorage.setItem('tw.layer.' + cb.dataset.layer, cb.checked ? '1' : '0'); } catch (e) { /* ignore */ } });
        try { const saved = localStorage.getItem('tw.layer.' + cb.dataset.layer); if (saved !== null) cb.checked = saved === '1'; } catch (e) { /* ignore */ }
      });
      const find = () => {
        const q = $('#map-find').value.trim().toLowerCase(); if (!q) return;
        const v = Array.from(store.vessels.values()).find((x) => String(x.mmsi) === q || (x.name && String(x.name).toLowerCase().includes(q)));
        if (v) { store.selectedMmsi = v.mmsi; mapBridge.focus(v.mmsi); toast('Focused ' + (v.name || v.mmsi)); } else toast('No vessel matches "' + q + '"', true);
      };
      $('#map-find-btn').addEventListener('click', find);
      $('#map-fit').addEventListener('click', () => { try { if (window.TWMap && TWMap.fitWorld) TWMap.fitWorld(); } catch (e) { /* ignore */ } });
      $('#map-find').addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); find(); } });
    },
    enter() {
      mapBridge.moveTo('full-map-slot');
      $$('#map-controls input[data-layer]').forEach((cb) => mapBridge.setLayer(cb.dataset.layer, cb.checked));
      this.refresh();
    },
    async refresh() {
      await Promise.all([loadVessels(), loadAircraft()]);
      this.updateCount();
    },
    updateCount() {
      const txt = fmt.int(store.vessels.size) + ' vessels · ' + fmt.int(store.aircraft.size) + ' aircraft';
      const m = $('#map-meta'); if (m) m.textContent = txt + ' · ' + (store.dataMode || '—').toUpperCase();
      const b = $('#map-count'); if (b) b.textContent = txt;
    }
  };

  /* ---------------- Fleet ---------------- */
  screens.fleet = {
    sortKey: 'cargo_bbl', sortDir: -1, renderTimer: null, filter: '', stateFilter: '', classFilter: '',
    COLS: [
      { key: 'mmsi', label: 'MMSI', num: true, fmt: (v) => v.mmsi },
      { key: 'name', label: 'Name', fmt: (v) => v.name || '(unnamed)' },
      { key: 'vessel_class', label: 'Class', fmt: (v) => v.vessel_class || 'UNKNOWN' },
      { key: 'state', label: 'State', fmt: (v) => '<span class="state-chip ' + esc(v.state || 'unknown') + '">' + esc(v.state || 'unknown') + '</span>', html: true },
      { key: 'draught_m', label: 'Draught m', num: true, fmt: (v) => fmt.fixed(v.draught_m, 1) },
      { key: 'sog_kn', label: 'SOG kn', num: true, fmt: (v) => fmt.fixed(v.sog_kn, 1) },
      { key: 'laden_fraction', label: 'Laden %', num: true, fmt: (v) => fmt.pct(v.laden_fraction) },
      { key: 'cargo_bbl', label: 'Cargo bbl', num: true, fmt: (v) => fmt.compact(v.cargo_bbl) },
      { key: 'confidence', label: 'Conf', num: true, fmt: (v) => fmt.pct(v.confidence) },
      { key: 'destination', label: 'Destination', fmt: (v) => v.destination || '' },
      { key: 'lat', label: 'Lat', num: true, fmt: (v) => fmt.fixed(v.lat, 2) },
      { key: 'lon', label: 'Lon', num: true, fmt: (v) => fmt.fixed(v.lon, 2) },
      { key: 'ts', label: 'Updated', fmt: (v) => fmt.ago(v.ts) }
    ],
    init() {
      const head = $('#fleet-head');
      head.innerHTML = this.COLS.map((c) => '<th class="sortable' + (c.num ? ' num' : '') + '" data-key="' + c.key + '" data-col="' + c.key + '" scope="col" aria-sort="none">' + esc(c.label) + '<span class="arrow"></span></th>').join('');
      head.addEventListener('click', (e) => {
        const th = e.target.closest('th'); if (!th) return;
        const key = th.dataset.key;
        if (this.sortKey === key) this.sortDir = -this.sortDir; else { this.sortKey = key; this.sortDir = (this.COLS.find((c) => c.key === key).num ? -1 : 1); }
        this.render();
      });
      $('#fleet-filter').addEventListener('input', (e) => { this.filter = e.target.value.trim().toLowerCase(); this.scheduleRender(60); });
      $('#fleet-state').addEventListener('change', (e) => { this.stateFilter = e.target.value; this.render(); });
      $('#fleet-class').addEventListener('change', (e) => { this.classFilter = e.target.value; this.render(); });
      $('#fleet-refresh').addEventListener('click', () => this.refresh());
      const body = $('#fleet-body');
      const select = (tr) => { if (!tr) return; store.selectedMmsi = Number(tr.dataset.mmsi); navigate('cargo'); };
      body.addEventListener('click', (e) => select(e.target.closest('tr')));
      body.addEventListener('keydown', (e) => {
        const tr = e.target.closest('tr'); if (!tr) return;
        if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); select(tr); }
        else if (e.key === 'ArrowDown' && tr.nextElementSibling) { e.preventDefault(); tr.nextElementSibling.focus(); }
        else if (e.key === 'ArrowUp' && tr.previousElementSibling) { e.preventDefault(); tr.previousElementSibling.focus(); }
      });
    },
    enter() { this.refresh(); },
    async refresh() { await loadVessels(); this.render(); },
    scheduleRender(ms) {
      if (current !== 'fleet' || this.renderTimer) return;
      this.renderTimer = setTimeout(() => { this.renderTimer = null; this.render(); }, ms || 2000);
    },
    rows() {
      let rows = Array.from(store.vessels.values());
      if (this.stateFilter) rows = rows.filter((v) => (v.state || 'unknown') === this.stateFilter);
      if (this.classFilter) rows = rows.filter((v) => (v.vessel_class || 'UNKNOWN') === this.classFilter);
      if (this.filter) {
        const q = this.filter;
        rows = rows.filter((v) => String(v.mmsi).includes(q) || (v.name && String(v.name).toLowerCase().includes(q)) || (v.vessel_class && String(v.vessel_class).toLowerCase().includes(q)) || (v.destination && String(v.destination).toLowerCase().includes(q)) || (v.state && v.state.includes(q)));
      }
      const k = this.sortKey; const d = this.sortDir;
      rows.sort((a, b) => {
        let x = a[k], y = b[k];
        if (k === 'ts') { x = toMs(x) || 0; y = toMs(y) || 0; }
        const nx = typeof x === 'number', ny = typeof y === 'number';
        if (x == null && y == null) return 0; if (x == null) return 1; if (y == null) return -1;
        if (nx && ny) return (x - y) * d;
        return String(x).localeCompare(String(y)) * d;
      });
      return rows;
    },
    render() {
      if (current !== 'fleet') return;
      const classes = new Set(); for (const v of store.vessels.values()) classes.add(v.vessel_class || 'UNKNOWN');
      const sel = $('#fleet-class');
      const want = ['<option value="">all</option>'].concat(Array.from(classes).sort().map((c) => '<option' + (c === this.classFilter ? ' selected' : '') + '>' + esc(c) + '</option>')).join('');
      if (sel.innerHTML !== want) sel.innerHTML = want;
      $$('th', $('#fleet-head')).forEach((th) => {
        const active = th.dataset.key === this.sortKey;
        $('.arrow', th).textContent = active ? (this.sortDir > 0 ? '▲' : '▼') : '';
        th.setAttribute('aria-sort', active ? (this.sortDir > 0 ? 'ascending' : 'descending') : 'none');
      });
      const rows = this.rows(); const LIMIT = 1500;
      const body = $('#fleet-body'); const frag = document.createDocumentFragment();
      rows.slice(0, LIMIT).forEach((v) => {
        const tr = document.createElement('tr'); tr.className = 'clickable'; tr.tabIndex = 0; tr.dataset.mmsi = v.mmsi;
        if (v.mmsi === store.selectedMmsi) tr.classList.add('selected');
        tr.innerHTML = this.COLS.map((c) => '<td data-col="' + c.key + '"' + (c.num ? ' class="num"' : '') + (c.html ? '' : ' title="' + esc(c.fmt(v)) + '"') + '>' + (c.html ? c.fmt(v) : esc(c.fmt(v))) + '</td>').join('');
        frag.appendChild(tr);
      });
      body.innerHTML = ''; body.appendChild(frag);
      $('#fleet-count').textContent = rows.length ? fmt.int(rows.length) + ' of ' + fmt.int(store.vessels.size) + (rows.length > LIMIT ? ' (showing first ' + LIMIT + ')' : '') : '';
      $('#fleet-meta').textContent = fmt.int(store.vessels.size) + ' vessels · sorted by ' + this.sortKey;
      const wrap = $('#fleet-table-wrap');
      if (!store.vessels.size) { wrap.classList.add('hidden'); emptyBox($('#fleet-empty'), NO_DATA, { icon: 'ship', title: 'Fleet', sub: 'GET /api/vessels returned nothing yet', button: 'Retry', onClick: () => this.refresh() }); }
      else if (!rows.length) { wrap.classList.add('hidden'); emptyBox($('#fleet-empty'), 'No vessels match the current filter.', { icon: 'info', title: 'Fleet' }); }
      else { wrap.classList.remove('hidden'); emptyBox($('#fleet-empty'), null); }
    },
    exportCsv() {
      const rows = this.rows();
      if (!rows.length) { toast('Nothing to export', true); return; }
      const cols = this.COLS.map((c) => c.key);
      const csv = [cols.join(',')].concat(rows.map((v) => cols.map((k) => { const x = v[k]; return x == null ? '' : /[",\n]/.test(String(x)) ? '"' + String(x).replace(/"/g, '""') + '"' : String(x); }).join(','))).join('\n');
      const a = document.createElement('a'); a.href = URL.createObjectURL(new Blob([csv], { type: 'text/csv' })); a.download = 'tankerwatch-fleet.csv'; a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 2000);
    }
  };

  /* ---------------- Cargo ---------------- */
  screens.cargo = {
    timer: null, track: [],
    init() {
      $('#cargo-open-map').addEventListener('click', () => { navigate('map'); setTimeout(() => mapBridge.focus(store.selectedMmsi), 200); });
    },
    enter() { this.refresh(); },
    leave() { clearTimeout(this.timer); this.timer = null; },
    scheduleRefresh() { if (this.timer) return; this.timer = setTimeout(() => { this.timer = null; this.refresh(); }, 3000); },
    async refresh() {
      const mmsi = store.selectedMmsi;
      const content = $('#cargo-content'); const empty = $('#cargo-empty');
      if (!mmsi) {
        content.classList.add('hidden');
        emptyBox(empty, 'No vessel selected. Pick one in the Fleet table or the map.', { icon: 'barrel', title: 'Cargo', button: 'Open Fleet', onClick: () => navigate('fleet') });
        $('#cargo-meta').textContent = 'no selection';
        return;
      }
      const [detail, trackRes] = await Promise.all([tryGet('/api/vessels/' + mmsi, null), tryGet('/api/vessels/' + mmsi + '/track', [])]);
      if (detail) {
        const v = normVessel(detail); if (v) mergeVessel(v);
        const hist = asList(detail.cargo_history || detail.history || [], 'cargo_history');
        if (hist.length) this.cargoHistory = hist;
      }
      const track = asList(trackRes, 'track', 'positions').map((p) => p && p.position ? Object.assign({}, p.position, { cargo: p.cargo }) : p).filter(Boolean);
      track.sort((a, b) => (toMs(a.ts) || 0) - (toMs(b.ts) || 0));
      this.track = track;
      const v = store.vessels.get(mmsi);
      if (!v) {
        content.classList.add('hidden');
        emptyBox(empty, 'Vessel ' + mmsi + ' is not in the current data set.', { icon: 'warning', title: 'Cargo', sub: 'GET /api/vessels/' + mmsi + ' returned nothing', button: 'Back to Fleet', onClick: () => navigate('fleet') });
        return;
      }
      emptyBox(empty, null); content.classList.remove('hidden');
      mapBridge.moveTo('cargo-map-slot');
      this.render(v, track);
    },
    render(v, track) {
      $('#cargo-meta').textContent = (v.name || '(unnamed)') + ' · MMSI ' + v.mmsi + (v.imo ? ' · IMO ' + v.imo : '');
      const kv = (pairs) => pairs.map(([k, val]) => '<dt>' + esc(k) + '</dt><dd>' + esc(val) + '</dd>').join('');
      $('#cargo-static').innerHTML = kv([
        ['Name', v.name || '(unnamed)'], ['MMSI', v.mmsi], ['IMO', v.imo || '—'], ['Class', v.vessel_class || 'UNKNOWN'],
        ['Length × beam', (v.length_m ? fmt.fixed(v.length_m, 0) : '—') + ' × ' + (v.beam_m ? fmt.fixed(v.beam_m, 0) : '—') + ' m'],
        ['Design draught', v.design_draught_m ? fmt.fixed(v.design_draught_m, 1) + ' m' : '—'],
        ['DWT', v.dwt_t ? fmt.int(v.dwt_t) + ' t' : '—'], ['Flag', v.flag || '—'], ['Destination', v.destination || '—'], ['ETA', v.eta || '—'],
        ['Position', fmt.fixed(v.lat, 3) + ', ' + fmt.fixed(v.lon, 3)], ['SOG / COG', fmt.fixed(v.sog_kn, 1) + ' kn / ' + fmt.fixed(v.cog_deg, 0) + '°'],
        ['Region', v.region || '—'], ['Last fix', fmt.dateTime(v.ts) + ' (' + fmt.ago(v.ts) + ')']
      ]);
      $('#cargo-estimate').innerHTML = kv([
        ['State', (v.state || 'unknown').toUpperCase()], ['Draught (AIS)', v.draught_m ? fmt.fixed(v.draught_m, 1) + ' m' : '—'],
        ['Cargo', fmt.int(v.cargo_tonnes) + ' t'], ['Barrels', fmt.compact(v.cargo_bbl) + ' bbl'],
        ['Method', v.method || '—'], ['Estimated', v.cargo_ts ? fmt.ago(v.cargo_ts) : (v.ts ? fmt.ago(v.ts) : '—')]
      ]);
      renderProgress($('#cargo-laden-bar'), v.laden_fraction, 20); $('#cargo-laden-txt').textContent = fmt.pct(v.laden_fraction);
      renderProgress($('#cargo-conf-bar'), v.confidence, 20); $('#cargo-conf-txt').textContent = fmt.pct(v.confidence);

      const draughtPts = track.filter((p) => num(p.draught_m) !== null && toMs(p.ts)).map((p) => [toMs(p.ts), num(p.draught_m)]);
      const series = [{ name: 'Draught (m)', color: COLORS.navy, points: draughtPts }];
      if (v.design_draught_m && draughtPts.length) {
        const t0 = draughtPts[0][0], t1 = draughtPts[draughtPts.length - 1][0];
        series.push({ name: 'Design', color: COLORS.red, points: [[t0, v.design_draught_m], [t1, v.design_draught_m]] });
        series.push({ name: 'Ballast', color: COLORS.teal, points: [[t0, 0.42 * v.design_draught_m], [t1, 0.42 * v.design_draught_m]] });
      }
      const dc = $('#cargo-draught-chart');
      if (draughtPts.length) charts.line(dc, series, { yLabel: 'm', legend: true });
      else dc.innerHTML = '<div class="map-placeholder" style="color:var(--muted)">NO DRAUGHT HISTORY YET</div>';
      const sog = track.map((p) => num(p.sog_kn, 0));
      const sc = $('#cargo-sog-spark');
      if (sog.length) { sc.innerHTML = ''; charts.spark(sc, sog); } else sc.innerHTML = '<div class="map-placeholder" style="color:var(--muted)">NO TRACK</div>';
      $('#cargo-sog-caption').textContent = sog.length ? sog.length + ' fixes · min ' + fmt.fixed(Math.min(...sog), 1) + ' · max ' + fmt.fixed(Math.max(...sog), 1) : '';
      $('#cargo-track-body').innerHTML = track.slice(-60).reverse().map((p) =>
        '<tr><td>' + esc(fmt.dateTime(p.ts)) + '</td><td class="num">' + esc(fmt.fixed(p.lat, 3)) + '</td><td class="num">' + esc(fmt.fixed(p.lon, 3)) + '</td><td class="num">' + esc(fmt.fixed(p.sog_kn, 1)) + '</td><td class="num">' + esc(fmt.fixed(p.draught_m, 1)) + '</td></tr>'
      ).join('') || '<tr><td colspan="5" class="muted">no positions in the last 14 days</td></tr>';
      mapBridge.focus(v.mmsi, track);
    }
  };

  /* ---------------- Signals ---------------- */
  screens.signals = {
    init() {
      $('#bt-run').addEventListener('click', () => this.runBacktest());
    },
    enter() { this.refresh(); },
    async refresh() {
      await loadSignals();
      this.renderSignal();
      if (store.backtest) this.renderBacktest(store.backtest); else this.runBacktest(true);
    },
    componentRows() {
      const s = store.signal; if (!s || !s.components) return [];
      const weights = (store.config && store.config.signals && store.config.signals.weights) || {};
      return Object.entries(s.components).map(([name, c]) => {
        if (c && typeof c === 'object') {
          const w = num(c.weight, num(weights[name]));
          const z = num(c.zscore, num(c.z));
          return { name, value: num(c.value, num(c.raw)), z, weight: w, contribution: num(c.contribution, (w !== null && z !== null) ? w * z : null) };
        }
        const z = num(c); const w = num(weights[name]);
        return { name, value: z, z, weight: w, contribution: (w !== null && z !== null) ? w * z : null };
      });
    },
    renderSignal() {
      const s = store.signal;
      const dir = (s && s.direction) || 'flat';
      const d = $('#sig-dir'); d.textContent = dir.toUpperCase(); d.className = 'signal-dir ' + dir;
      $('#sig-value').textContent = 'value ' + (s ? fmt.signed(s.value, 3) : '—');
      $('#sig-z').textContent = 'z ' + (s && s.zscore != null ? fmt.signed(s.zscore, 2) : '—');
      $('#sig-ts').textContent = s ? fmt.dateTime(s.ts) + ' UTC · ' + (s.name || '') : '—';
      renderProgress($('#sig-strength'), s ? s.strength : 0, 20); $('#sig-strength-txt').textContent = fmt.pct(s ? s.strength : 0);
      $('#sig-explain').textContent = s && s.explanation ? s.explanation : 'No signal yet. Signals are computed daily from region statistics, or on demand via Data → Recompute signal now.';
      $('#signals-meta').textContent = store.signals.length ? store.signals.length + ' signals stored' : 'no signals';
      const rows = this.componentRows();
      const tbl = $('#sig-components').parentElement;
      if (!rows.length) { tbl.classList.add('hidden'); emptyBox($('#sig-components-empty'), NO_DATA, { icon: 'signal', title: 'Signals', sub: 'GET /api/signals returned nothing yet' }); }
      else {
        tbl.classList.remove('hidden'); emptyBox($('#sig-components-empty'), null);
        $('#sig-components-body').innerHTML = rows.map((r) =>
          '<tr><td>' + esc(r.name) + '</td><td class="num">' + esc(fmt.fixed(r.value, 3)) + '</td><td class="num">' + esc(r.z === null ? '—' : fmt.signed(r.z, 2)) + '</td><td class="num">' + esc(r.weight === null ? '—' : fmt.signed(r.weight, 2)) + '</td><td class="num">' + esc(r.contribution === null ? '—' : fmt.signed(r.contribution, 3)) + '</td></tr>'
        ).join('');
      }
      const zb = $('#sig-zbars');
      if (rows.length) { zb.innerHTML = ''; charts.bars(zb, rows.map((r) => ({ label: r.name, value: num(r.z, num(r.value, 0)), color: (num(r.z, 0) >= 0 ? COLORS.green : COLORS.red) }))); }
      else zb.innerHTML = '<div class="map-placeholder" style="color:var(--muted)">NO COMPONENTS</div>';
      const hist = $('#sig-history');
      const pts = store.signals.filter((x) => toMs(x.ts)).map((x) => [toMs(x.ts), num(x.value, 0)]);
      if (pts.length > 1) { hist.innerHTML = ''; charts.line(hist, [{ name: 'signal', color: COLORS.navy, points: pts }], { zeroLine: true }); }
      else hist.innerHTML = '<div class="map-placeholder" style="color:var(--muted)">NEED ≥2 SIGNALS FOR HISTORY</div>';
    },
    async recompute() {
      try { const s = await api.post('/api/signals/compute'); if (s && s.direction) { store.signal = s; store.signals.push(s); } toast('Signal recomputed'); }
      catch (e) { toast('Recompute not available: ' + e.message, true); }
      this.renderSignal(); screens.dashboard.renderSignal();
    },
    async runBacktest(quiet) {
      const days = clamp(num($('#bt-days').value, 60), 10, 730);
      const st = $('#bt-status'); st.textContent = 'running…'; $('#bt-run').disabled = true;
      try {
        const bt = await api.get('/api/signals/backtest?days=' + days);
        store.backtest = bt; this.renderBacktest(bt); st.textContent = 'done ' + fmt.time(new Date()) + ' UTC';
        if (!quiet) toast('Backtest finished');
      } catch (e) {
        st.textContent = 'unavailable'; if (!quiet) toast('Backtest failed: ' + e.message, true);
        $('#bt-equity').innerHTML = ''; $('#bt-stats').innerHTML = '';
        emptyBox($('#bt-empty'), 'Backtest not available yet — needs stored history.', { icon: 'chart', title: 'Backtest', sub: 'GET /api/signals/backtest → ' + (e.status || e.message) });
      } finally { $('#bt-run').disabled = false; }
    },
    renderBacktest(bt) {
      emptyBox($('#bt-empty'), null);
      const curve = asList(bt.equity_curve || bt.equity || [], 'equity_curve').map((p, i) => Array.isArray(p) ? [toMs(p[0]) || i, num(p[1], 0)] : [toMs(p.ts || p.date || p.time) || i, num(p.equity !== undefined ? p.equity : p.value, 0)]);
      const eq = $('#bt-equity');
      if (curve.length > 1) { eq.innerHTML = ''; charts.line(eq, [{ name: 'equity', color: COLORS.navy, points: curve }], { yLabel: '$' }); }
      else eq.innerHTML = '<div class="map-placeholder" style="color:var(--muted)">NO EQUITY CURVE</div>';
      const trades = Array.isArray(bt.trades) ? bt.trades.length : num(bt.trades);
      const stats = [
        ['Sharpe', fmt.fixed(bt.sharpe, 2)], ['Max drawdown', bt.max_drawdown != null ? fmt.pct(Math.abs(num(bt.max_drawdown, 0)) > 1 ? num(bt.max_drawdown) / 100 : num(bt.max_drawdown), 1) : '—'],
        ['Hit rate', bt.hit_rate != null ? fmt.pct(bt.hit_rate, 0) : '—'], ['Trades', trades === null ? '—' : fmt.int(trades)],
        ['Final equity', curve.length ? fmt.money(curve[curve.length - 1][1], 0) : '—'], ['Return', curve.length > 1 && curve[0][1] ? fmt.signed((curve[curve.length - 1][1] / curve[0][1] - 1) * 100, 1) + '%' : '—']
      ];
      if (bt.params && typeof bt.params === 'object') for (const [k, v] of Object.entries(bt.params).slice(0, 4)) stats.push([k, typeof v === 'number' ? fmt.fixed(v, 2) : v && typeof v === 'object' ? Object.entries(v).map(([a, b]) => a + ' ' + (typeof b === 'number' ? fmt.fixed(b, 2) : String(b))).join(', ') : String(v)]);
      $('#bt-stats').innerHTML = stats.map(([k, v]) => '<div class="stat"><div class="k">' + esc(k) + '</div><div class="v">' + esc(v) + '</div></div>').join('');
    }
  };

  /* ---------------- Trading ---------------- */
  screens.trading = {
    timer: null, refreshTimer: null,
    init() {
      $('#bot-start').addEventListener('click', () => this.startBot());
      $('#bot-stop').addEventListener('click', () => this.stopBot());
      $('#bot-reset').addEventListener('click', () => this.resetBot());
      const unhalt = $('#bot-unhalt'); if (unhalt) unhalt.addEventListener('click', () => this.unhaltBot());
      const rz = $('#bot-reset-halt'); if (rz) rz.addEventListener('click', () => this.resetZeroHalt());
      $('#orders-body').addEventListener('click', (e) => {
        const ho = e.target.closest('button.tw-ho-open'); if (ho) { e.stopPropagation(); if (window.TW.handoff) TW.handoff.open({ order_id: ho.dataset.orderId }); return; }
        const tr = e.target.closest('tr[data-id]'); if (tr) this.showWhy(tr.dataset.id);
      });
      $('#live-toggle').addEventListener('click', () => this.toggleLive());
      $('#orders-refresh').addEventListener('click', () => this.refresh());
      $('#ord-type').addEventListener('change', (e) => { $('#ord-limit').disabled = e.target.value !== 'limit'; });
      $('#order-form').addEventListener('submit', (e) => { e.preventDefault(); this.submitOrder(); });
    },
    enter() { this.refresh(); this.timer = setInterval(() => this.refresh(), 15000); },
    leave() { clearInterval(this.timer); this.timer = null; },
    scheduleRefresh() { if (this.refreshTimer) return; this.refreshTimer = setTimeout(() => { this.refreshTimer = null; this.refresh(); }, 1500); },
    async refresh() {
      const [pf, orders] = await Promise.all([loadPortfolio(), tryGet('/api/trading/orders', [])]);
      store.orders = asList(orders, 'orders');
      this.render(pf);
    },
    tile(id, value, sub, cls) {
      const t = document.getElementById(id); if (!t) return;
      $('.tile-value', t).textContent = value; $('.s1', t).textContent = sub || '';
      t.classList.remove('pos', 'neg', 'long', 'short'); if (cls) t.classList.add(cls);
    },
    render(pf) {
      const cfg = (store.config && store.config.trading) || {};
      const live = !!cfg.live_enabled && cfg.live_ack === 'I UNDERSTAND';
      const notice = $('#live-notice');
      notice.className = 'notice ' + (live ? 'unlocked' : 'locked');
      $('#live-notice-text').textContent = live ? 'LIVE TRADING ENABLED — orders go to ' + (cfg.broker || 'paper') + '. Lock again when done.' : 'LIVE TRADING LOCKED — paper broker only. Unlock requires typing the acknowledgement phrase.';
      $('#live-toggle').textContent = live ? 'Lock' : 'Unlock…';
      if (!pf) {
        ['pf-equity', 'pf-cash', 'pf-daily', 'pf-dd', 'pf-broker', 'pf-bot'].forEach((id) => this.tile(id, '—', 'broker offline'));
        $('#trading-meta').textContent = 'no portfolio';
        $('#pos-table').parentElement.classList.add('hidden');
        emptyBox($('#pos-empty'), NO_DATA, { icon: 'dollar', title: 'Trading', sub: 'GET /api/trading/portfolio unavailable' });
      } else {
        const pnl = num(pf.equity, 0) - startingCash();
        this.tile('pf-equity', fmt.money(pf.equity, 0), 'PnL ' + fmt.money(pnl, 0), pnl >= 0 ? 'pos' : 'neg');
        simNote('trading-sim-note');
        this.tile('pf-cash', fmt.money(pf.cash, 0), 'start ' + fmt.money(startingCash(), 0));
        this.tile('pf-daily', fmt.money(pf.daily_pnl, 0), 'limit ' + fmt.pct(cfg.daily_loss_limit_pct, 1), num(pf.daily_pnl, 0) >= 0 ? 'pos' : 'neg');
        const dd = num(pf.max_drawdown, 0);
        this.tile('pf-dd', fmt.pct(Math.abs(dd) > 1 ? dd / 100 : dd, 1), 'kill at ' + fmt.pct(cfg.max_drawdown_pct, 0), Math.abs(dd) > 0.05 ? 'neg' : null);
        this.tile('pf-broker', String(pf.broker || cfg.broker || 'paper').toUpperCase(), live ? 'LIVE' : 'paper · ' + (cfg.instrument || 'USO'));
        this.tile('pf-bot', pf.halted ? 'HALTED' : pf.bot_running ? 'RUNNING' : 'STOPPED', pf.halted ? (pf.halt_reason || 'risk halt') : pf.bot_running ? 'signal-driven' : 'idle', pf.halted ? 'neg' : pf.bot_running ? 'pos' : null);
        $('#bot-start').disabled = !!pf.bot_running; $('#bot-stop').disabled = !pf.bot_running;
        const unhalt = $('#bot-unhalt'); if (unhalt) unhalt.disabled = !pf.halted;
        const rz = $('#bot-reset-halt'); if (rz) rz.disabled = !pf.zero_halted;
        $('#trading-meta').textContent = (pf.broker || 'paper') + ' · ' + fmt.dateTime(pf.ts) + ' UTC';
        const pos = asList(pf.positions, 'positions');
        if (pos.length) {
          $('#pos-table').parentElement.classList.remove('hidden'); emptyBox($('#pos-empty'), null);
          $('#pos-body').innerHTML = pos.map((p) => '<tr><td>' + esc(p.symbol) + '</td><td class="num">' + esc(fmt.fixed(p.qty, 2)) + '</td><td class="num">' + esc(fmt.fixed(p.avg_price, 2)) + '</td><td class="num">' + esc(fmt.fixed(p.market_price, 2)) + '</td><td class="num">' + esc(fmt.money(p.unrealized_pnl)) + '</td><td class="num">' + esc(fmt.money(p.realized_pnl)) + '</td></tr>').join('');
        } else { $('#pos-table').parentElement.classList.add('hidden'); emptyBox($('#pos-empty'), 'No open positions.', { icon: 'info', title: 'Positions' }); }
      }
      const orders = store.orders.slice().sort((a, b) => (toMs(b.ts) || 0) - (toMs(a.ts) || 0));
      if (orders.length) {
        $('#orders-table').parentElement.classList.remove('hidden'); emptyBox($('#orders-empty'), null);
        $('#orders-body').innerHTML = orders.slice(0, 300).map((o) => '<tr' + (o.has_briefing ? ' class="clickable" data-id="' + esc(o.id) + '" title="Click for the briefing behind this trade"' : '') + '><td>' + esc(fmt.dateTime(o.ts)) + '</td><td class="mono" title="' + esc(o.id || '') + '">' + esc(String(o.id || '').slice(-8)) + '</td><td>' + esc(o.symbol) + '</td><td>' + esc(o.side) + '</td><td class="num">' + esc(fmt.fixed(o.qty, 2)) + '</td><td>' + esc(o.type) + '</td><td class="num">' + esc(o.limit_price != null ? fmt.fixed(o.limit_price, 2) : '—') + '</td><td><span class="state-chip ' + esc(o.status === 'partial' ? 'partial-fill' : o.status) + '">' + esc(o.status) + '</span></td><td title="' + esc(o.note || '') + '">' + esc(plainOrderNote(o)) + (o.has_briefing ? ' <span class="muted">(details…)</span>' : '') + '</td><td>' + esc(o.broker) + '</td><td>' + (/^(USO|BNO)$/.test(String(o.symbol)) && /^(buy|sell)$/.test(String(o.side)) && o.id ? '<button type="button" class="tw-ho-small tw-ho-open" data-order-id="' + esc(o.id) + '" title="Opens your broker\'s page for this symbol in a new tab. You type the amount there.">Open in my broker</button>' : '') + '</td></tr>').join('');
      } else { $('#orders-table').parentElement.classList.add('hidden'); emptyBox($('#orders-empty'), 'No orders yet.', { icon: 'list', title: 'Orders' }); }
      const sym = $('#ord-symbol'); if (sym && !sym.dataset.set && cfg.instrument) { sym.value = cfg.instrument; sym.dataset.set = '1'; }
    },
    async startBot() {
      const ok = await confirmBox('Start trading bot', 'Start the strategy loop? It will size positions from the current signal using the configured risk limits (' + ((store.config && store.config.trading && store.config.trading.broker) || 'paper') + ' broker).', 'Start', 'play');
      if (!ok) return;
      try { await api.post('/api/trading/bot/start'); toast('Bot started'); log('bot: start requested'); } catch (e) { toast('Start failed: ' + e.message, true); }
      this.refresh();
    },
    async stopBot() {
      try { await api.post('/api/trading/bot/stop'); toast('Bot stopped'); log('bot: stop requested'); } catch (e) { toast('Stop failed: ' + e.message, true); }
      this.refresh();
    },
    async resetBot() {
      const ok = await confirmBox('Reset paper account', 'Reset the paper account to starting cash and clear positions, orders and the equity curve? This cannot be undone.', 'Reset', 'warning');
      if (!ok) return;
      try { await api.post('/api/trading/bot/reset'); toast('Paper account reset'); log('bot: paper account reset'); }
      catch (e) { toast('Reset not available: ' + e.message, true); }
      this.refresh();
    },
    /** Clear the drawdown kill switch (risk state only; positions, orders and equity history are kept). */
    async unhaltBot() {
      const ok = await confirmBox('Clear kill switch', 'Re-arm the risk manager? The drawdown peak and daily baseline restart from current equity; the account itself is untouched. Only do this after you understand why the bot halted.', 'Clear', 'warning');
      if (!ok) return;
      try { await api.post('/api/trading/bot/unhalt'); toast('Kill switch cleared'); log('bot: kill switch cleared (risk state reset)'); }
      catch (e) { toast('Unhalt failed: ' + e.message, true); }
      this.refresh();
    },
    /** R4: the zero-balance halt is cleared only by a founder, on purpose (POST /api/trading/reset_halt). */
    async resetZeroHalt() {
      const ok = await confirmBox('Reset zero halt', 'The paper account hit zero and the bot stopped (rule R4). Clear that halt and let the bot trade the paper account again? Reset the paper account first if you want fresh starting cash.', 'Reset halt', 'warning');
      if (!ok) return;
      try { await api.post('/api/trading/reset_halt'); toast('Zero halt cleared'); log('bot: zero halt cleared by founder'); }
      catch (e) { toast('Reset halt failed: ' + e.message, true); }
      this.refresh();
    },
    /** The "why" of a bot trade: its note and the stored pre-trade briefing (SPEC: shown in the UI as the why of each trade). */
    async showWhy(id) {
      const o = store.orders.find((x) => String(x.id) === String(id)); if (!o) return;
      let b = null; try { b = o.briefing_json ? JSON.parse(o.briefing_json) : null; } catch (e) { b = null; }
      const lines = [plainOrderNote(o) + '.', 'Order: ' + o.side + ' ' + fmt.fixed(o.qty, 2) + ' ' + o.symbol + ' (' + o.status + ', ' + fmt.dateTime(o.ts) + ' UTC).'];
      if (b) {
        lines.push('', 'Data check before the trade: ' + (b.ready ? 'ready' : 'NOT ready') + (b.simulated ? ' (simulated data)' : '') + '.');
        if (b.summary) lines.push(String(b.summary));
        const src = Array.isArray(b.sources) ? b.sources : [];
        if (src.length) { lines.push(''); src.forEach((x) => { if (x && x.summary) lines.push('• ' + (x.label || x.name) + ': ' + x.summary); }); }
      } else lines.push('', 'No briefing was stored with this order.');
      await alertBox('Why this trade — ' + String(o.id || '').slice(-8), lines.join('\n'), 'info');
    },
    async toggleLive() {
      const cfg = (store.config && store.config.trading) || {};
      const live = !!cfg.live_enabled && cfg.live_ack === 'I UNDERSTAND';
      if (live) {
        const ok = await confirmBox('Lock live trading', 'Disable live order routing and return to the paper broker?', 'Lock', 'key');
        if (!ok) return;
        try { await api.put('/api/config', { trading: { live_enabled: false, live_ack: '' } }); toast('Live trading locked'); } catch (e) { toast('Failed: ' + e.message, true); }
      } else {
        const r = await dialog({ title: 'Unlock live trading', icon: 'warning',
          message: 'Live trading sends REAL orders to your broker and can lose real money.\nType the phrase exactly to continue:\n\n    I UNDERSTAND',
          input: { placeholder: 'I UNDERSTAND' },
          buttons: [{ label: 'Unlock', value: true, default: true }, { label: 'Cancel', value: false, cancel: true }] });
        if (!r.value) return;
        if (r.input.trim() !== 'I UNDERSTAND') { await alertBox('Unlock live trading', 'Phrase did not match. Live trading stays locked.', 'warning'); return; }
        try { await api.put('/api/config', { trading: { live_enabled: true, live_ack: 'I UNDERSTAND' } }); toast('Live trading unlocked'); log('trading: LIVE TRADING UNLOCKED', 'warn'); } catch (e) { toast('Failed: ' + e.message, true); }
      }
      await loadConfig(false); this.refresh();
    },
    async submitOrder() {
      const order = { symbol: $('#ord-symbol').value, side: $('#ord-side').value, qty: num($('#ord-qty').value, 0), type: $('#ord-type').value };
      if (order.type === 'limit') order.limit_price = num($('#ord-limit').value);
      if (!(order.qty > 0)) { toast('Quantity must be positive', true); return; }
      if (order.type === 'limit' && order.limit_price === null) { toast('Limit price required', true); return; }
      const ok = await confirmBox('Submit order', order.side.toUpperCase() + ' ' + order.qty + ' ' + order.symbol + ' ' + order.type + (order.limit_price ? ' @ ' + order.limit_price : '') + '\nBroker: ' + ((store.config && store.config.trading && store.config.trading.broker) || 'paper'), 'Submit', 'dollar');
      if (!ok) return;
      try { const res = await api.post('/api/trading/order', order); toast('Order ' + ((res && res.status) || 'submitted')); log('order: ' + order.side + ' ' + order.qty + ' ' + order.symbol + ' → ' + ((res && res.status) || 'submitted')); }
      catch (e) { toast('Order rejected: ' + e.message, true); }
      this.refresh();
    }
  };

  /* ---------------- Connectors ---------------- */
  screens.connectors = {
    timer: null,
    /* Per connector: key fields, where to sign up, and what the key unlocks (Addendum 2: single place for every key). */
    KEYS: {
      aisstream: [['aisstream', 'AISStream API key']],
      aishub: [['aishub_username', 'AISHub username']],
      datalastic: [['datalastic', 'Datalastic API key']],
      flights: [['opensky_client_id', 'OpenSky client id'], ['opensky_client_secret', 'OpenSky client secret']],
      prices: [['eia', 'EIA API key'], ['alphavantage', 'Alpha Vantage key']],
      weather: [], simulator: [],
      ai_analyst: [['anthropic', 'Anthropic API key']],
      alpaca: [['alpaca_key', 'Alpaca key'], ['alpaca_secret', 'Alpaca secret']],
      paper: [], ibkr: []
    },
    INFO: {
      aisstream: { url: 'https://aisstream.io', unlocks: 'Live worldwide AIS positions + draught (free)' },
      aishub: { url: 'https://www.aishub.net', unlocks: 'Second AIS feed (free with data sharing)' },
      datalastic: { url: 'https://datalastic.com', unlocks: 'Vessel specs (DWT, dims) + history (paid, optional)' },
      flights: { url: 'https://opensky-network.org', unlocks: 'Higher ADS-B rate limits for the jet-fuel proxy (anonymous works)' },
      prices: { url: 'https://www.eia.gov/opendata/', unlocks: 'EIA spot prices + Alpha Vantage backup; Yahoo CL=F/BZ=F needs no key', url2: 'https://www.alphavantage.co' },
      weather: { url: 'https://open-meteo.com', unlocks: 'Marine wind/waves at vessel positions (no key)' },
      simulator: { url: '', unlocks: 'Offline synthetic fleet — always available' },
      ai_analyst: { url: 'https://console.anthropic.com', unlocks: 'AI analyst commentary on signals (optional)' },
      alpaca: { url: 'https://alpaca.markets', unlocks: 'Paper/live ETF trading (USO, BNO)' },
      ibkr: { url: 'https://www.interactivebrokers.com', unlocks: 'USO/BNO via TWS / Gateway (reference prices only for CL/BZ; the bot never trades futures)' },
      paper: { url: '', unlocks: 'Internal paper broker' }
    },
    init() {
      $('#conn-start-all').addEventListener('click', () => this.startAll());
      $('#conn-stop-all').addEventListener('click', () => this.stopAll());
      $('#conn-refresh').addEventListener('click', () => this.refresh());
      $('#conn-body').addEventListener('click', (e) => {
        const b = e.target.closest('button[data-act]'); if (!b) return;
        const name = b.dataset.name;
        if (b.dataset.act === 'test') this.test(name, b);
        else if (b.dataset.act === 'start' || b.dataset.act === 'stop') this.control(name, b.dataset.act);
        else if (b.dataset.act === 'savekey') this.saveKeys(name, b.closest('tr'));
      });
      $('#conn-body').addEventListener('keydown', (e) => { if (e.key === 'Enter' && e.target.matches('input[data-key]')) { e.preventDefault(); this.saveKeys(e.target.dataset.name, e.target.closest('tr')); } });
    },
    enter() { this.refresh(); this.timer = setInterval(() => loadStatus().then(() => this.render()), 10000); },
    leave() { clearInterval(this.timer); this.timer = null; },
    async refresh() { await Promise.all([loadStatus(), loadConfig(false)]); this.render(); },
    render() {
      const body = $('#conn-body'); const conns = store.connectors.slice().sort((a, b) => a.name.localeCompare(b.name));
      const keys = (store.config && store.config.keys) || {};
      const focused = document.activeElement && document.activeElement.matches && document.activeElement.matches('#conn-body input') ? document.activeElement.dataset.key : null;
      const draft = {}; $$('#conn-body input[data-key]').forEach((i) => { if (i.value) draft[i.dataset.key] = i.value; });
      if (!conns.length) {
        $('#conn-table').parentElement.classList.add('hidden');
        emptyBox($('#conn-empty'), NO_DATA, { icon: 'plug', title: 'Connectors', sub: 'GET /api/status unavailable', button: 'Retry', onClick: () => this.refresh() });
      } else {
        $('#conn-table').parentElement.classList.remove('hidden'); emptyBox($('#conn-empty'), null);
        body.innerHTML = conns.map((c) => {
          const running = c.state === 'live' || c.state === 'connecting' || c.state === 'degraded';
          const kdefs = this.KEYS[c.name] || [];
          const info = this.INFO[c.name] || { url: '', unlocks: '' };
          const infoHtml = '<div class="conn-detail">' + esc(info.unlocks) + (info.url ? ' · <a href="' + esc(info.url) + '" target="_blank" rel="noopener">get key</a>' : '') + (info.url2 ? ' · <a href="' + esc(info.url2) + '" target="_blank" rel="noopener">alt</a>' : '') + '</div>';
          const keyHtml = (kdefs.length ? '<div class="conn-keys">' + kdefs.map(([k, label]) =>
            '<div class="field-row"><input type="password" data-key="' + esc(k) + '" data-name="' + esc(c.name) + '" placeholder="' + esc(keys[k] ? 'saved ' + keys[k] : label) + '" aria-label="' + esc(label) + '" value="' + esc(draft[k] || '') + '" autocomplete="off"></div>'
          ).join('') + '<div class="field-row"><button class="btn sm" data-act="savekey" data-name="' + esc(c.name) + '">Save key</button>' + (c.requires_key ? (c.key_present ? '<span class="tag">key ok</span>' : '<span class="tag" style="color:#C00000">no key</span>') : (kdefs.some(([k]) => keys[k]) ? '<span class="tag">key ok</span>' : '<span class="tag muted">optional</span>')) + '</div></div>'
            : '<span class="muted">no key needed</span>') + infoHtml;
          return '<tr data-name="' + esc(c.name) + '">' +
            '<td><span class="led ' + esc(c.state) + '" title="' + esc(c.state) + '"></span></td>' +
            '<td><strong>' + esc(c.name) + '</strong></td><td>' + esc(c.kind) + '</td>' +
            '<td><span class="mono">' + esc(c.state) + '</span><div class="conn-detail">' + esc(c.detail || '') + '</div></td>' +
            '<td class="num">' + esc(fmt.int(c.messages)) + '</td><td>' + esc(c.last_message_at ? fmt.ago(c.last_message_at) : '—') + '</td>' +
            '<td class="num">' + esc(fmt.money(c.monthly_cost_usd, 0)) + '</td>' +
            '<td>' + keyHtml + '</td>' +
            '<td><div class="btn-row"><button class="btn sm" data-act="test" data-name="' + esc(c.name) + '">Test</button>' +
            (running ? '<button class="btn sm" data-act="stop" data-name="' + esc(c.name) + '">Stop</button>' : '<button class="btn sm" data-act="start" data-name="' + esc(c.name) + '">Start</button>') + '</div></td></tr>';
        }).join('');
        if (focused) { const el = $('#conn-body input[data-key="' + focused + '"]'); if (el) el.focus(); }
      }
      const cap = num(store.config && store.config.budget && store.config.budget.monthly_cap_usd, 150);
      const cost = conns.reduce((a, c) => a + ((c.state === 'live' || c.state === 'connecting' || c.state === 'degraded') ? num(c.monthly_cost_usd, 0) : 0), 0);
      const potential = conns.reduce((a, c) => a + num(c.monthly_cost_usd, 0), 0);
      const bar = $('#budget-bar'); renderProgress(bar, cap ? cost / cap : 0, 30);
      bar.className = 'progress' + (cap && cost > cap ? ' over' : cap && cost > cap * 0.8 ? ' warn' : '');
      $('#budget-txt').textContent = fmt.money(cost, 0) + ' / ' + fmt.money(cap, 0) + ' per month';
      $('#budget-hint').textContent = 'Running connectors cost ' + fmt.money(cost, 0) + '/mo; all configured connectors would cost ' + fmt.money(potential, 0) + '/mo. Cap: budget.monthly_cap_usd.';
      const live = conns.filter((c) => c.state === 'live').length;
      $('#connectors-meta').textContent = live + '/' + conns.length + ' live · ' + (store.dataMode || '—').toUpperCase();
    },
    async test(name, btn) {
      btn.disabled = true; btn.textContent = '…';
      try {
        const r = await api.post('/api/connectors/' + encodeURIComponent(name) + '/test');
        const ok = r && (r.ok === true || r[0] === true); const detail = (r && (r.detail || r[1])) || JSON.stringify(r);
        await alertBox('Test ' + name, (ok ? 'OK — ' : 'FAILED — ') + detail, ok ? 'info' : 'warning');
      } catch (e) { await alertBox('Test ' + name, 'Test failed: ' + e.message, 'warning'); }
      finally { btn.disabled = false; btn.textContent = 'Test'; }
    },
    async control(name, act) {
      try { await api.post('/api/connectors/' + encodeURIComponent(name) + '/' + act); toast(name + ' ' + act + ' requested'); log('connector ' + name + ': ' + act); }
      catch (e) { toast(name + ' ' + act + ' failed: ' + e.message, true); }
      setTimeout(() => this.refresh(), 600);
    },
    async saveKeys(name, tr) {
      const keys = {}; let n = 0;
      $$('input[data-key]', tr).forEach((i) => { if (i.value.trim()) { keys[i.dataset.key] = i.value.trim(); n++; } });
      if (!n) { toast('Enter a key first', true); return; }
      // Clear the fields before the (slow: scheduler restart) PUT, or the 10 s re-render keeps the typed key as a draft.
      $$('input[data-key]', tr).forEach((i) => { i.value = ''; });
      try {
        await api.put('/api/config', { keys });
        toast('Key saved for ' + name); log('config: key saved for ' + name);
        await this.refresh();
      } catch (e) { toast('Save failed: ' + e.message, true); }
    },
    async startAll() {
      for (const c of store.connectors) { if (c.state !== 'live') await api.post('/api/connectors/' + encodeURIComponent(c.name) + '/start').catch(() => {}); }
      toast('Start requested for all connectors'); setTimeout(() => this.refresh(), 800);
    },
    async stopAll() {
      const ok = await confirmBox('Stop all connectors', 'Stop every data connector? Live updates will pause until restarted.', 'Stop all', 'stop');
      if (!ok) return;
      for (const c of store.connectors) await api.post('/api/connectors/' + encodeURIComponent(c.name) + '/stop').catch(() => {});
      toast('Stop requested for all connectors'); setTimeout(() => this.refresh(), 800);
    }
  };

  /* ---------------- Settings ---------------- */
  screens.settings = {
    init() {
      $('#settings-form').addEventListener('submit', (e) => { e.preventDefault(); this.save(); });
      $('#settings-reload').addEventListener('click', () => loadConfig(true));
      $('#set-crt').addEventListener('change', (e) => setCrt(e.target.checked, false));
      $('#set-large').addEventListener('change', (e) => setLargeText(e.target.checked));
    },
    enter() { loadConfig(false).then(() => this.fill()); },
    fill() {
      // With the API offline the form still shows the documented defaults so the layout is usable.
      const c = store.config || {}; const t = c.trading || {}; const cg = c.cargo || {};
      $('#set-mode').value = c.data_mode || 'simulation';
      $('#set-budget').value = num(c.budget && c.budget.monthly_cap_usd, 150);
      $('#set-instrument').value = t.instrument || 'CL=F';
      $('#set-broker').value = t.broker || 'paper';
      $('#set-cash').value = num(t.starting_cash, 100000);
      $('#set-notional').value = +(num(t.max_notional_pct, 0.25) * 100).toFixed(2);
      $('#set-daily').value = +(num(t.daily_loss_limit_pct, 0.02) * 100).toFixed(2);
      $('#set-dd').value = +(num(t.max_drawdown_pct, 0.10) * 100).toFixed(2);
      $('#set-bbl').value = num(cg.bbl_per_tonne, 7.33);
      $('#set-stale').value = num(cg.stale_draught_hours, 72);
      $('#set-crt').checked = document.body.classList.contains('crt');
      $('#set-large').checked = document.documentElement.classList.contains('large-text');
      $('#settings-status').textContent = store.config ? 'loaded ' + fmt.time(new Date()) + ' UTC' : 'config unavailable (API offline) — showing defaults';
    },
    async save() {
      const update = {
        data_mode: $('#set-mode').value,
        budget: { monthly_cap_usd: num($('#set-budget').value, 150) },
        trading: {
          instrument: $('#set-instrument').value, broker: $('#set-broker').value, starting_cash: num($('#set-cash').value, 100000),
          max_notional_pct: num($('#set-notional').value, 25) / 100, daily_loss_limit_pct: num($('#set-daily').value, 2) / 100, max_drawdown_pct: num($('#set-dd').value, 10) / 100
        },
        cargo: { bbl_per_tonne: num($('#set-bbl').value, 7.33), stale_draught_hours: num($('#set-stale').value, 72) },
        ui: { crt: $('#set-crt').checked }
      };
      if (update.data_mode === 'live' && store.config && store.config.data_mode !== 'live') {
        const ok = await confirmBox('Switch to live data', 'Live mode uses real API connectors and may incur the costs shown on the Connectors screen. Continue?', 'Switch', 'warning');
        if (!ok) return;
      }
      try {
        const res = await api.put('/api/config', update);
        if (res && typeof res === 'object' && (res.data_mode || res.trading)) store.config = res; else await loadConfig(false);
        setCrt(update.ui.crt, false);
        $('#settings-status').textContent = 'saved ' + fmt.time(new Date()) + ' UTC'; toast('Settings saved'); log('config: settings saved');
        renderLeds();
      } catch (e) { $('#settings-status').textContent = 'save failed'; toast('Save failed: ' + e.message, true); }
    }
  };

  /* ---------------- Planned modules (Addendum 2) ---------------- */
  SCREENS.filter((s) => s.planned).forEach((s) => {
    screens[s.id] = {
      enter() {
        const el = $('#screen-' + s.id + ' .planned-body'); if (!el) return;
        emptyBox(el, 'The ' + s.label + ' module is not installed in this build yet.', {
          icon: s.icon, title: s.label, sub: s.planned, button: 'Back to Dashboard', onClick: () => navigate('dashboard') });
      }
    };
  });

  /**
   * Plug-in point for additional screens (Markets / Compare / Tracker are built by other sessions).
   * `def` = { init(), enter(prev), leave(), refresh(), onWs(topic, data) }. The <section id="screen-<id>"> must exist in index.html
   * (the planned sections already do); pass `label`/`icon` to add a brand-new id to the tree as well.
   */
  function registerScreen(id, def, meta) {
    if (!SCREENS.some((s) => s.id === id)) { SCREENS.push(Object.assign({ id, label: id, icon: 'folder', key: '' }, meta || {})); buildTree(); updateTreeSelection(current); }
    else { const s = SCREENS.find((x) => x.id === id); delete s.planned; if (meta) Object.assign(s, meta); }
    screens[id] = def; def._inited = false;
    if (current === id) route();
  }

  /**
   * Plug-in point for dashboard panels (e.g. Donald's Paper Desk). Renders a Win95 panel (bevel-out, title bar) into the
   * <div id="dashboard-cards"> slot under the KPI tiles.
   *   TW.registerDashboardCard(id, renderFn, meta)
   *     renderFn(el, api, ctx) — called on every dashboard enter and refresh (ctx = { reason: 'enter'|'refresh'|'tick'|'register',
   *                             store, fmt, log, toast }); `el` is the card body and is yours to fill. Keep state on `el` or closures.
   *     meta.title           — title-bar text (default: id upper-cased)
   *     meta.onWs(topic, data, el) — receives the /ws fan-out while the dashboard is the active screen (same rule as screens)
   *     meta.wide            — true: span the full width of the slot
   *     meta.order           — sort key (lower first; default 100)
   * Registering twice with the same id replaces the card. Returns the card body element (or null when the slot is missing).
   */
  const dashboardCards = {};
  function cardTitle(id, meta) { return (meta && meta.title) ? String(meta.title) : String(id).toUpperCase(); }
  function renderDashboardCard(card, reason) {
    try {
      const r = card.render(card.body, api, { reason, store, fmt, log, toast });
      if (r && typeof r.catch === 'function') r.catch((e) => { log('card ' + card.id + ': ' + e.message, 'warn'); });
    } catch (e) {
      log('card ' + card.id + ' failed: ' + e.message, 'error');
      if (!card.body.childNodes.length) card.body.innerHTML = '<div class="card-error mono">' + esc(card.id + ' failed: ' + e.message) + '</div>';
    }
  }
  function renderDashboardCards(reason) { Object.values(dashboardCards).forEach((c) => renderDashboardCard(c, reason)); }
  function fanOutToCards(topic, data) {
    for (const c of Object.values(dashboardCards)) {
      if (typeof c.onWs === 'function') { try { c.onWs(topic, data, c.body); } catch (e) { /* card bug must not kill the feed */ } }
    }
  }
  function registerDashboardCard(id, renderFn, meta) {
    const slot = $('#dashboard-cards'); if (!slot) return null;
    meta = meta || {};
    if (dashboardCards[id]) { dashboardCards[id].el.remove(); delete dashboardCards[id]; }
    const el = document.createElement('div');
    el.className = 'dash-card' + (meta.wide ? ' wide' : ''); el.id = 'card-' + id; el.dataset.card = id; el.style.order = String(num(meta.order, 100));
    el.innerHTML = '<div class="titlebar"><span class="title"></span></div><div class="card-body"></div>';
    $('.title', el).textContent = cardTitle(id, meta);
    const body = $('.card-body', el);
    slot.appendChild(el);
    const card = { id, el, body, render: typeof renderFn === 'function' ? renderFn : () => {}, onWs: meta.onWs, meta };
    dashboardCards[id] = card;
    if (current === 'dashboard') renderDashboardCard(card, 'register');
    return body;
  }
  function unregisterDashboardCard(id) { const c = dashboardCards[id]; if (!c) return false; c.el.remove(); delete dashboardCards[id]; return true; }

  /* ======================================================================
   * Boot
   * ==================================================================== */
  function renderStaticIcons() {
    $$('[data-icon]').forEach((el) => { if (!el.innerHTML.trim()) el.innerHTML = icon(el.dataset.icon, num(el.dataset.size, 16)); });
  }

  function boot() {
    renderStaticIcons();
    buildMenubar(); buildToolbar(); buildTree(); bindWindowButtons(); bindGlobalKeys(); startClock();
    try { if (localStorage.getItem('tw.crt') === '1') setCrt(true, false); } catch (e) { /* ignore */ }
    try { if (localStorage.getItem('tw.largeText') === '1') setLargeText(true); } catch (e) { /* ignore */ }
    log('TankerWatch UI ready — ' + navigator.userAgent.split(' ').slice(-1)[0]);
    if (!mapBridge.init()) { const ph = $('#map-placeholder'); if (ph) ph.textContent = 'MAP MODULE NOT LOADED'; }
    if (!charts.ok()) log('charts.js not loaded — charts disabled', 'warn');
    window.addEventListener('hashchange', route);
    route();
    loadStatus(); loadConfig(false);
    ws.connect();
    setInterval(() => loadStatus(), 20000);
    window.addEventListener('resize', () => mapBridge.invalidate());
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot); else boot();

  /* Public surface for debugging / other modules. */
  window.TW = {
    store, api, navigate, dialog, confirm: confirmBox, alert: alertBox, log, toast, fmt,
    get selectedMmsi() { return store.selectedMmsi; },
    set selectedMmsi(v) { store.selectedMmsi = v == null ? null : Number(v); },
    selectVessel(mmsi) { store.selectedMmsi = Number(mmsi); navigate('cargo'); },
    screens, mapBridge, registerScreen, registerDashboardCard, unregisterDashboardCard, dashboardCards,
    dispatchWs: onWsMessage, setLargeText, setCrt, emptyBox, renderProgress, plainOrderNote, nowMs
  };
})();
