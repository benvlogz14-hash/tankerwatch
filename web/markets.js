/* Markets screen. TWScreens.markets.mount(el) / .unmount() / .onMessage(topic, data) */
(function () {
  'use strict';
  const RANGES = {'1d': '1D', '1w': '1W', '1m': '1M', '3m': '3M', '1y': '1Y'};
  const SECONDS = {'5m': 300, '1d': 86400};
  const REFRESH_MS = 60000;
  let S = null, ask = {};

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
  async function api(url, body) {
    const r = await fetch(url, body && {method: 'PUT', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)});
    const data = await r.json().catch(() => null);
    if (!r.ok) throw new Error(data && typeof data.detail === 'string' ? data.detail : `Request failed (${r.status})`);
    return data;
  }
  const pct = v => v == null ? '–' : Math.abs(v) < 0.005 ? '0.00%' : `${v > 0 ? '+' : ''}${v.toFixed(2)}%`;
  const tone = v => v == null || Math.abs(v) < 0.005 ? '' : v > 0 ? 'up' : 'down';

  function spark(values, up) {
    const ns = 'http://www.w3.org/2000/svg', svg = document.createElementNS(ns, 'svg');
    svg.setAttribute('viewBox', '0 0 60 18'); svg.setAttribute('class', 'tw-mc-spark'); svg.setAttribute('aria-hidden', 'true');
    if (values.length > 1) {
      const lo = Math.min(...values), hi = Math.max(...values), line = document.createElementNS(ns, 'polyline');
      line.setAttribute('points', values.map((v, i) => `${(i / (values.length - 1) * 58 + 1).toFixed(1)},${(16 - (v - lo) / ((hi - lo) || 1) * 14).toFixed(1)}`).join(' '));
      line.setAttribute('class', up);
      svg.append(line);
    }
    return svg;
  }

  function mount(root) {
    unmount();
    const s = S = {root, quotes: [], symbol: ask.symbol || null, range: ask.range || '3m', style: 'candles', bands: true, volume: true, chart: null, data: null, req: 0};
    const toggle = (key, label, apply) => h('label', {class: 'tw-mc-check'},
      h('input', {type: 'checkbox', ...(s[key] === true || s[key] === 'candles' ? {checked: true} : {}), onchange: e => apply(e.target.checked)}), label);
    s.rangeBox = h('div', {class: 'tw-mc-group', role: 'group', 'aria-label': 'Range'}, Object.entries(RANGES).map(([k, t]) =>
      h('button', {type: 'button', class: 'tw-mc-btn', 'data-range': k, onclick: () => { s.range = k; load(); }}, t)));
    s.stamp = h('span', {class: 'tw-mc-stamp'});
    s.rows = h('tbody');
    s.input = h('input', {type: 'text', class: 'tw-mc-field', maxlength: 12, placeholder: 'Ticker', 'aria-label': 'Ticker to add', autocomplete: 'off'});
    s.error = h('div', {class: 'tw-mc-error', role: 'alert'});
    s.remove = h('button', {type: 'button', class: 'tw-mc-btn', onclick: () => edit(s.quotes.map(q => q.symbol).filter(x => x !== s.symbol))}, 'Remove selected');
    s.title = h('h2', {class: 'tw-mc-h'});
    s.plot = h('div', {class: 'tw-mc-plot'});
    s.legend = h('div', {class: 'tw-mc-legend'});
    root.replaceChildren(h('section', {class: 'tw-mc', 'aria-label': 'Markets'},
      h('div', {class: 'tw-mc-tools'}, s.rangeBox,
        toggle('style', 'Candles', on => { s.style = on ? 'candles' : 'line'; options(); }),
        toggle('bands', 'Signal bands', on => { s.bands = on; options(); }),
        toggle('volume', 'Volume', on => { s.volume = on; options(); }), s.stamp),
      h('div', {class: 'tw-mc-body markets'},
        h('div', {class: 'tw-mc-side'},
          h('div', {class: 'tw-mc-scroll'}, h('table', {class: 'tw-mc-table'},
            h('thead', {}, h('tr', {}, h('th', {}, 'Symbol'), h('th', {class: 'num'}, 'Last'), h('th', {class: 'num'}, 'Change'), h('th', {}, '30 days'))), s.rows)),
          h('form', {class: 'tw-mc-add', onsubmit: e => { e.preventDefault(); if (s.input.value.trim()) edit([...s.quotes.map(q => q.symbol), s.input.value]); }},
            s.input, h('button', {class: 'tw-mc-btn'}, 'Add ticker'), s.remove), s.error),
        h('div', {class: 'tw-mc-main'}, s.title, s.plot, s.legend))));
    s.timer = setInterval(refresh, REFRESH_MS);
    return refresh(true);
  }
  function unmount() {
    if (!S) return;
    clearInterval(S.timer);
    if (S.chart) S.chart.destroy();
    S.root.replaceChildren();
    S = null;
  }

  async function refresh(first) {
    const s = S;
    if (!s) return;
    try {
      const q = await api('/api/markets/watchlist');
      if (S !== s) return;
      s.error.textContent = '';
      take(q);
      if (first === true || !s.data || !s.data.bars.length) await load();
      if (S === s && !s.error.textContent && !s.quotes.some(x => x.last != null)) await explainNoPrices(s);
    } catch (e) { if (S === s) s.error.textContent = `Could not load the watchlist. ${e.message}`; }
  }
  /* No quote at all: say what the prices connector is doing instead of a silent row of dashes. */
  async function explainNoPrices(s) {
    try {
      const st = await api('/api/status'), c = (st.connectors || []).find(x => x.name === 'prices');
      if (S === s && c && !s.quotes.some(x => x.last != null)) s.error.textContent = `No prices have arrived yet. Prices connector: ${c.state}${c.detail ? ` — ${c.detail}` : ''}.`;
    } catch { /* the dashes already say enough */ }
  }
  async function edit(symbols) {
    const s = S;
    try {
      const q = await api('/api/markets/watchlist', {symbols});
      if (S !== s) return;
      s.error.textContent = ''; s.input.value = '';
      const before = s.symbol;
      take(q);
      if (s.symbol !== before) await load();
    } catch (e) { if (S === s) s.error.textContent = e.message; }
  }
  function take(quotes) {
    S.quotes = quotes;
    if (!quotes.some(q => q.symbol === S.symbol)) S.symbol = quotes.length ? quotes[0].symbol : null;
    S.remove.disabled = quotes.length < 2;
    table();
  }
  function table() {
    const s = S, focused = document.activeElement && document.activeElement.closest('[data-symbol]');
    s.rows.replaceChildren(...s.quotes.map(q => h('tr', {'data-symbol': q.symbol, class: q.symbol === s.symbol ? 'sel' : null, onclick: () => select(q.symbol)},
      h('td', {}, h('button', {type: 'button', class: 'tw-mc-link', title: q.name, 'aria-pressed': String(q.symbol === s.symbol),
        onkeydown: e => {
          const d = {ArrowDown: 1, ArrowUp: -1}[e.key];
          if (!d) return;
          e.preventDefault();
          const next = s.quotes[s.quotes.findIndex(x => x.symbol === q.symbol) + d];
          if (next) { select(next.symbol); focusRow(next.symbol); }
        }}, q.symbol)),
      h('td', {class: 'num'}, q.last == null ? '–' : q.last.toFixed(2)),
      h('td', {class: `num ${tone(q.change_pct)}`}, pct(q.change_pct)),
      h('td', {}, spark(q.spark, tone(q.spark.length > 1 ? q.spark[q.spark.length - 1] - q.spark[0] : 0))))));
    if (focused) focusRow(focused.dataset.symbol);
  }
  const focusRow = sym => { const b = [...S.rows.children].find(r => r.dataset.symbol === sym); if (b) b.querySelector('button').focus(); };
  function select(symbol) { if (S.symbol !== symbol) { S.symbol = symbol; table(); load(); } }

  /** Used by the Terminal: show({symbol, range}), before or after the screen is opened. */
  function show(opts) {
    ask = opts;
    if (!S) return;
    if (opts.range) S.range = opts.range;
    if (opts.symbol && S.quotes.some(q => q.symbol === opts.symbol)) S.symbol = opts.symbol;
    table();
    return load();
  }
  async function load() {
    const s = S, id = ++s.req;
    for (const b of s.rangeBox.children) { b.classList.toggle('on', b.dataset.range === s.range); b.setAttribute('aria-pressed', String(b.dataset.range === s.range)); }
    if (!s.symbol) return;
    let data;
    try { data = await api(`/api/markets/prices?symbol=${encodeURIComponent(s.symbol)}&range=${s.range}`); }
    catch (e) { if (S === s && id === s.req) s.error.textContent = `Could not load ${s.symbol}. ${e.message}`; return; }
    if (S !== s || id !== s.req) return;  // a newer click won
    s.data = data;
    if (s.chart) s.chart.destroy();
    s.chart = TWMarketsChart.candles(s.plot, data.bars, {volume: s.volume, style: s.style, bands: s.bands ? data.signal_bands : [],
      emptyText: `NO PRICES STORED FOR ${data.symbol} YET`});
    head();
    const key = (cls, text) => h('span', {class: 'tw-mc-key'}, h('i', {class: cls}), text);
    s.legend.replaceChildren(...(data.signal_bands.length
      ? [key('short', 'Signal was SHORT (bar along the top)'), key('long', 'Signal was LONG (bar along the bottom)')]
      : [h('span', {}, 'No long or short signal in this range.')]),
      h('span', {class: 'hint'}, 'Wheel = zoom · drag = pan · double-click = reset · times in UTC'));
  }
  function options() {
    if (S.chart) S.chart.setOptions({volume: S.volume, style: S.style, bands: S.bands ? S.data.signal_bands : []});
  }
  function head() {
    const s = S, d = s.data, b = d.bars[d.bars.length - 1], f = v => v.toFixed(2);
    s.title.replaceChildren(`${d.symbol} – ${d.name}`, h('span', {class: 'ohlc'}, b
      ? `${f(b.c)}  O ${f(b.o)}  H ${f(b.h)}  L ${f(b.l)}${b.v != null ? `  Vol ${TWMarketsChart.compact(b.v)}` : ''}` : ''));
    const sim = (d.source || '').startsWith('sim');
    s.stamp.textContent = !b ? '' : sim ? 'SIMULATED PRICES' : `Source: ${d.source.split(':')[0]}`;
    s.stamp.classList.toggle('sim', !!b && sim);
  }

  // Same rule as markets.py: tagged :1d, or untagged, stamped exactly midnight UTC and carrying open/high/low.
  const isDaily = p => /:1d$/.test(p.source || '') || (!/:(\d+[mhd]|tick)$/.test(p.source || '') && Date.parse(p.ts) % 86400000 === 0
    && [p.open, p.high, p.low].every(v => v != null));

  function onMessage(topic, p) {
    if (!S || topic !== 'price' || !p) return;
    const q = S.quotes.find(x => x.symbol === p.symbol), t = Date.parse(p.ts);
    if (!q || (q.ts && t < Date.parse(q.ts))) return;  // backfilled history is not a live tick
    if (q.ts && p.ts.slice(0, 10) > q.ts.slice(0, 10) && q.last != null) { q.prev_close = q.last; q.spark = [...q.spark.slice(-29), p.close]; }
    q.last = p.close; q.ts = p.ts;
    if (q.spark.length) q.spark[q.spark.length - 1] = p.close;
    q.change_pct = q.prev_close ? (p.close / q.prev_close - 1) * 100 : null;
    if (!S.paint) { const s = S; s.paint = setTimeout(() => { s.paint = 0; if (S === s) table(); }, 250); }
    if (S.chart && S.data && S.data.symbol === p.symbol) {
      const secs = SECONDS[S.data.interval], daily = isDaily(p);
      if (secs < 86400 && daily) return;
      const tick = {t, c: p.close, o: p.open, h: p.high, l: p.low, v: p.volume};
      if (secs === 86400 && !daily) { tick.o = null; tick.v = null; }  // a 5-minute bar only moves the day's close, high and low
      S.chart.append(tick, secs);
      head();
    }
  }

  (window.TWScreens = window.TWScreens || {}).markets = {title: 'TANKER.WATCH / MARKETS', mount, unmount, onMessage, show};
  if (window.TW && window.TW.registerScreen) {
    window.TW.registerScreen('markets', {init() {}, enter() { return mount(document.querySelector('#screen-markets .planned-body')); },
      leave: unmount, refresh: () => refresh(true), onWs: onMessage});
  }
})();
