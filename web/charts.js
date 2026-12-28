/* TankerWatch — retro canvas charts (no external libs).
 *
 * Global: TWCharts
 *   line(el, series, opts)    series: [{name,color,points:[[ts,v],...]}]
 *                             opts: {yLabel, xTime:true, yMin, yMax, step:false, interactive:false, signal:[{ts,direction}]}
 *   candles(el, bars, opts)   bars: [{ts,open,high,low,close,volume}]  opts: {interactive:true, volume:true, signal, yLabel}
 *   gauge(el, value, label)   value in −1..1 → horizontal segmented meter (red left / green right) with a needle
 *   bars(el, items, opts)     items: [{label,value,color}] → horizontal bars, zero axis, value labels
 *   spark(el, values, opts)   values: [v,...] or [[ts,v],...] → tiny line, last-point marker
 *   setRange(el, xMin, xMax) / resetRange(el)   programmatic zoom for interactive charts
 *   destroy(el)
 *
 * Style: white sunken well, black 1px axes, dotted grey grid, 1px pixel-stepped (Bresenham) series lines with
 * no anti-alias blur, Courier New labels at the page's root font size (13.5px+), legend top-right. devicePixelRatio aware. Every chart owns one
 * <canvas> inside `el`, re-renders on container resize (ResizeObserver) and draws 'NO DATA' when empty.
 * Interactive mode (line/candles): crosshair + readout box, mouse-wheel zoom around the cursor, drag to pan,
 * double-click to reset.
 */
(function (global) {
  'use strict';

  var MONO = '"Courier New", "Lucida Console", monospace';
  var FONT, FONT_B, FONT_L, fontPx = 13.5, LH = 18;
  var registry = [];                      // every live chart state, for rerenderAll()
  /** Follow the page's root font size (13.5px, 15.5px with "Large text"): canvas labels are never smaller than UI text. */
  function syncFonts() {
    var px = 13.5;
    try { px = parseFloat(global.getComputedStyle(document.documentElement).fontSize) || 13.5; } catch (e) { /* no DOM */ }
    fontPx = Math.max(13.5, px);
    LH = Math.round(fontPx * 1.3);
    FONT = fontPx + 'px ' + MONO;
    FONT_B = 'bold ' + fontPx + 'px ' + MONO;
    FONT_L = 'bold ' + Math.round(fontPx * 1.15) + 'px ' + MONO;
  }
  syncFonts();
  var C = {
    white: '#FFFFFF', black: '#000000', grey: '#C0C0C0', greyDark: '#808080', greyLight: '#DFDFDF', paper: '#F0F0F0',
    navy: '#000080', navy2: '#1084D0', teal: '#008080', amber: '#FFB000', red: '#C00000', green: '#008000',
    magenta: '#800080', muted: '#4A4A4A'
  };
  var SERIES_COLORS = [C.navy, C.red, C.green, C.amber, C.teal, C.magenta, C.black];
  var charts = (typeof WeakMap !== 'undefined') ? new WeakMap() : null;
  var MIN_POINTS_VISIBLE = 5;

  // ------------------------------------------------------------------ utils
  function resolve(el) { return typeof el === 'string' ? document.getElementById(el) : el; }
  function clamp(v, a, b) { return v < a ? a : v > b ? b : v; }
  function toX(t) {
    if (t == null) return NaN;
    if (typeof t === 'number') return t;
    if (t instanceof Date) return t.getTime();
    var n = Date.parse(t);
    if (isNaN(n)) n = +t;
    return n;
  }
  function pt(p) { // normalise a point to [x, y]
    if (Array.isArray(p)) return [toX(p[0]), +p[1]];
    if (p && typeof p === 'object') {
      var x = p.ts != null ? p.ts : p.t != null ? p.t : p.x;
      var y = p.v != null ? p.v : p.value != null ? p.value : p.y;
      return [toX(x), +y];
    }
    return [NaN, NaN];
  }
  function pad2(n) { return (n < 10 ? '0' : '') + n; }
  function fmtTime(ms, span) {
    var d = new Date(ms);
    if (isNaN(d.getTime())) return '';
    if (span <= 36e5 * 48) return pad2(d.getHours()) + ':' + pad2(d.getMinutes());
    if (span <= 864e5 * 400) return pad2(d.getMonth() + 1) + '-' + pad2(d.getDate());
    return d.getFullYear() + '-' + pad2(d.getMonth() + 1);
  }
  function fmtTimeFull(ms) {
    var d = new Date(ms);
    if (isNaN(d.getTime())) return '';
    return d.getFullYear() + '-' + pad2(d.getMonth() + 1) + '-' + pad2(d.getDate()) + ' ' + pad2(d.getHours()) + ':' + pad2(d.getMinutes());
  }
  function fmtNum(v, step) {
    if (v == null || !isFinite(v)) return '—';
    var a = Math.abs(v);
    if (a >= 1e9) return (v / 1e9).toFixed(2) + 'G';
    if (a >= 1e6) return (v / 1e6).toFixed(2) + 'M';
    if (a >= 1e4) return (v / 1e3).toFixed(1) + 'k';
    var dec = step != null && step > 0 ? Math.max(0, Math.min(4, Math.ceil(-Math.log10(step)))) : (a >= 100 ? 0 : a >= 10 ? 1 : 2);
    return v.toFixed(dec);
  }
  function niceStep(range, count) {
    if (!(range > 0)) return 1;
    var raw = range / Math.max(1, count);
    var mag = Math.pow(10, Math.floor(Math.log10(raw)));
    var r = raw / mag;
    var s = r >= 5 ? 10 : r >= 2 ? 5 : r >= 1 ? 2 : 1;
    return s * mag;
  }
  function niceTicks(min, max, count) {
    if (!isFinite(min) || !isFinite(max)) { min = 0; max = 1; }
    if (min === max) { min -= 1; max += 1; }
    var step = niceStep(max - min, count);
    var lo = Math.floor(min / step) * step, hi = Math.ceil(max / step) * step;
    var ticks = [];
    for (var v = lo; v <= hi + step * 1e-6 && ticks.length < 50; v += step) ticks.push(+v.toFixed(10));
    return { min: lo, max: hi, step: step, ticks: ticks };
  }
  var TIME_STEPS = [6e4, 3e5, 9e5, 18e5, 36e5, 72e5, 1.44e7, 2.16e7, 4.32e7, 864e5, 1.728e8, 6.048e8, 1.2096e9, 2.592e9, 7.776e9, 1.5552e10, 3.1536e10];
  function timeTicks(min, max, count) {
    var span = max - min;
    if (!(span > 0)) return [min];
    var step = TIME_STEPS[TIME_STEPS.length - 1];
    for (var i = 0; i < TIME_STEPS.length; i++) if (span / TIME_STEPS[i] <= count) { step = TIME_STEPS[i]; break; }
    var ticks = [], t = Math.ceil(min / step) * step;
    for (; t <= max && ticks.length < 100; t += step) ticks.push(t);
    return ticks;
  }

  // ------------------------------------------------------------------ pixel primitives
  function px(v) { return Math.round(v) + 0.5; }
  function hline(ctx, x0, x1, y, color) { ctx.fillStyle = color; ctx.fillRect(Math.round(Math.min(x0, x1)), Math.round(y), Math.round(Math.abs(x1 - x0)) + 1, 1); }
  function vline(ctx, x, y0, y1, color) { ctx.fillStyle = color; ctx.fillRect(Math.round(x), Math.round(Math.min(y0, y1)), 1, Math.round(Math.abs(y1 - y0)) + 1); }
  function dotH(ctx, x0, x1, y, color) { ctx.fillStyle = color; y = Math.round(y); for (var x = Math.round(x0); x <= x1; x += 2) ctx.fillRect(x, y, 1, 1); }
  function dotV(ctx, x, y0, y1, color) { ctx.fillStyle = color; x = Math.round(x); for (var y = Math.round(y0); y <= y1; y += 2) ctx.fillRect(x, y, 1, 1); }
  /** Bresenham 1px line: crisp, no anti-alias blur. Clipped to [cx0,cy0,cx1,cy1] via the ctx clip set by caller. */
  function bline(ctx, x0, y0, x1, y1, color) {
    x0 = Math.round(x0); y0 = Math.round(y0); x1 = Math.round(x1); y1 = Math.round(y1);
    if (!isFinite(x0) || !isFinite(y0) || !isFinite(x1) || !isFinite(y1)) return;
    ctx.fillStyle = color;
    var dx = Math.abs(x1 - x0), sx = x0 < x1 ? 1 : -1, dy = -Math.abs(y1 - y0), sy = y0 < y1 ? 1 : -1, err = dx + dy, e2;
    var guard = dx - dy + 2;
    while (guard-- > 0) {
      ctx.fillRect(x0, y0, 1, 1);
      if (x0 === x1 && y0 === y1) break;
      e2 = 2 * err;
      if (e2 >= dy) { err += dy; x0 += sx; }
      if (e2 <= dx) { err += dx; y0 += sy; }
    }
  }
  function text(ctx, s, x, y, opts) {
    opts = opts || {};
    ctx.font = opts.font || FONT;
    ctx.fillStyle = opts.color || C.black;
    ctx.textAlign = opts.align || 'left';
    ctx.textBaseline = opts.baseline || 'alphabetic';
    ctx.fillText(s, Math.round(x), Math.round(y));
  }
  function measure(ctx, s, font) { ctx.font = font || FONT; return ctx.measureText(s).width; }
  /** Win95 sunken well: outer grey-dark/white, inner black/grey-light, white interior. */
  function well(ctx, w, h) {
    ctx.fillStyle = C.white; ctx.fillRect(0, 0, w, h);
    hline(ctx, 0, w - 1, 0, C.greyDark); vline(ctx, 0, 0, h - 1, C.greyDark);
    hline(ctx, 0, w - 1, h - 1, C.white); vline(ctx, w - 1, 0, h - 1, C.white);
    hline(ctx, 1, w - 2, 1, C.black); vline(ctx, 1, 1, h - 2, C.black);
    hline(ctx, 1, w - 2, h - 2, C.greyLight); vline(ctx, w - 2, 1, h - 2, C.greyLight);
  }
  function noData(ctx, w, h, label) {
    text(ctx, label || 'NO DATA', w / 2, h / 2, { font: FONT_L, color: C.muted, align: 'center', baseline: 'middle' });
  }
  var hatchCache = {};
  function hatch(ctx, color) {
    if (hatchCache[color]) return hatchCache[color];
    var c = document.createElement('canvas'); c.width = c.height = 4;
    var g = c.getContext('2d'); g.fillStyle = color;
    g.fillRect(0, 3, 1, 1); g.fillRect(1, 2, 1, 1); g.fillRect(2, 1, 1, 1); g.fillRect(3, 0, 1, 1);
    hatchCache[color] = ctx.createPattern(c, 'repeat');
    return hatchCache[color];
  }

  // ------------------------------------------------------------------ chart state
  function ensure(el, type) {
    el = resolve(el);
    if (!el) return null;
    var st = charts ? charts.get(el) : el.__twChart;
    if (!st) {
      var canvas = document.createElement('canvas');
      canvas.className = 'tw-chart-canvas';
      canvas.style.display = 'block';
      canvas.style.width = '100%';
      canvas.style.height = '100%';
      if (!el.style.position && getComputedStyle(el).position === 'static') el.style.position = 'relative';
      el.appendChild(canvas);
      st = { el: el, canvas: canvas, ctx: canvas.getContext('2d'), type: null, data: null, opts: {}, view: null, hover: null, raf: 0, handlers: null, ro: null };
      if (charts) charts.set(el, st); else el.__twChart = st;
      registry.push(st);
      if (global.ResizeObserver) {
        st.ro = new ResizeObserver(function () { schedule(st); });
        st.ro.observe(el);
      }
    }
    // Callers may wipe the host (el.innerHTML = '') between renders; the cached canvas then hangs detached and
    // every later draw would land on nothing. Put it back so charts.js stays the owner of the canvas.
    if (st.canvas.parentNode !== el) el.appendChild(st.canvas);
    if (st.type !== type) { detachInteraction(st); st.type = type; st.view = null; st.hover = null; }
    return st;
  }
  function schedule(st) {
    if (st.raf) return;
    st.raf = global.requestAnimationFrame(function () { st.raf = 0; render(st); });
  }
  function prep(st) {
    var el = st.el, canvas = st.canvas, dpr = Math.min(global.devicePixelRatio || 1, 3);
    var w = Math.max(0, Math.floor(el.clientWidth)), h = Math.max(0, Math.floor(el.clientHeight));
    if (w === 0 || h === 0) {
      // element is hidden or has no explicit size; fall back to a sane default so something renders.
      if (el.clientWidth === 0 && el.clientHeight === 0 && !el.offsetParent) return null;
      w = w || 300; h = h || 120;
    }
    if (canvas.width !== w * dpr || canvas.height !== h * dpr) { canvas.width = w * dpr; canvas.height = h * dpr; }
    canvas.style.width = w + 'px'; canvas.style.height = h + 'px';
    var ctx = st.ctx;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.imageSmoothingEnabled = false;
    ctx.clearRect(0, 0, w, h);
    well(ctx, w, h);
    return { ctx: ctx, w: w, h: h };
  }
  function render(st) {
    syncFonts();
    var g = prep(st);
    if (!g) return;
    st.geom = null;
    switch (st.type) {
      case 'line': renderLine(st, g); break;
      case 'candles': renderCandles(st, g); break;
      case 'gauge': renderGauge(st, g); break;
      case 'bars': renderBars(st, g); break;
      case 'spark': renderSpark(st, g); break;
    }
  }

  // ------------------------------------------------------------------ axes helpers
  /** Compute the plot rectangle + y scale given a y domain and the x label height. */
  function frame(g, yMin, yMax, opts, ctx) {
    var yt = niceTicks(yMin, yMax, Math.max(2, Math.floor(g.h / 36)));
    if (opts.yMin != null) yt.min = Math.min(opts.yMin, yt.min);
    if (opts.yMax != null) yt.max = Math.max(opts.yMax, yt.max);
    if (opts.yMin != null && opts.yMax != null) { yt.min = opts.yMin; yt.max = opts.yMax; yt = extendTicks(yt); }
    var labelW = 0;
    yt.ticks.forEach(function (t) { labelW = Math.max(labelW, measure(ctx, fmtNum(t, yt.step))); });
    var left = Math.round(labelW) + 10, right = 8, top = 10, bottom = opts.noX ? 6 : LH + 4;
    if (opts.yLabel) top += LH - 2;
    var f = { x0: left, y0: top, x1: g.w - right, y1: g.h - bottom, yt: yt };
    f.pw = f.x1 - f.x0; f.ph = f.y1 - f.y0;
    f.yToPx = function (v) { return f.y1 - (v - yt.min) / (yt.max - yt.min) * f.ph; };
    return f;
  }
  function extendTicks(yt) {
    var step = niceStep(yt.max - yt.min, 5), ticks = [];
    for (var v = Math.ceil(yt.min / step) * step; v <= yt.max + step * 1e-6; v += step) ticks.push(+v.toFixed(10));
    yt.ticks = ticks; yt.step = step; return yt;
  }
  function drawYAxis(ctx, f) {
    vline(ctx, f.x0, f.y0, f.y1, C.black);
    hline(ctx, f.x0, f.x1, f.y1, C.black);
    f.yt.ticks.forEach(function (t) {
      if (t < f.yt.min - 1e-9 || t > f.yt.max + 1e-9) return;
      var y = Math.round(f.yToPx(t));
      if (y > f.y1 - 1 || y < f.y0) { if (y !== f.y1 && y !== f.y0) return; }
      if (y < f.y1) dotH(ctx, f.x0 + 2, f.x1, y, C.greyDark);
      hline(ctx, f.x0 - 3, f.x0, y, C.black);
      text(ctx, fmtNum(t, f.yt.step), f.x0 - 5, y, { align: 'right', baseline: 'middle' });
    });
  }
  function drawXTimeAxis(ctx, f, xMin, xMax) {
    var ticks = timeTicks(xMin, xMax, Math.max(2, Math.floor(f.pw / 70)));
    var span = xMax - xMin;
    ticks.forEach(function (t) {
      var x = Math.round(f.x0 + (t - xMin) / span * f.pw);
      if (x <= f.x0 || x > f.x1) return;
      dotV(ctx, x, f.y0, f.y1 - 2, C.greyDark);
      vline(ctx, x, f.y1, f.y1 + 3, C.black);
      text(ctx, fmtTime(t, span), x, f.y1 + fontPx + 1, { align: 'center' });
    });
  }
  function drawLegend(ctx, f, items) {
    if (!items.length) return;
    var x = f.x1 - 4, y = f.y0 + 4;
    var rowH = LH, w = 0;
    items.forEach(function (it) { w = Math.max(w, measure(ctx, it.name) + 18); });
    var bx = x - w - 4, by = y - 2, bh = rowH * items.length + 4;
    ctx.fillStyle = C.white; ctx.fillRect(bx, by, w + 8, bh);
    ctx.strokeStyle = C.black; ctx.lineWidth = 1; ctx.strokeRect(px(bx), px(by), w + 8, bh);
    items.forEach(function (it, i) {
      var yy = y + i * rowH + 1;
      ctx.fillStyle = it.color; ctx.fillRect(bx + 4, yy + 2, 8, 8);
      ctx.strokeStyle = C.black; ctx.strokeRect(px(bx + 4), px(yy + 2), 8, 8);
      text(ctx, it.name, bx + 18, yy + fontPx - 2);
    });
  }
  function drawSignalBands(ctx, f, signal, xToPx, xMin, xMax) {
    if (!signal || !signal.length) return;
    var pts = signal.map(function (s) { return { x: toX(s.ts), d: s.direction }; }).filter(function (s) { return isFinite(s.x); })
      .sort(function (a, b) { return a.x - b.x; });
    ctx.save(); ctx.beginPath(); ctx.rect(f.x0 + 1, f.y0, f.pw - 1, f.ph); ctx.clip();
    for (var i = 0; i < pts.length; i++) {
      var a = pts[i].x, b = i + 1 < pts.length ? pts[i + 1].x : xMax;
      if (b < xMin || a > xMax) continue;
      var d = pts[i].d;
      if (d !== 'long' && d !== 'short') continue;
      var xa = Math.round(xToPx(Math.max(a, xMin))), xb = Math.round(xToPx(Math.min(b, xMax)));
      if (xb <= xa) continue;
      ctx.fillStyle = hatch(ctx, d === 'long' ? C.green : C.red);
      ctx.fillRect(xa, f.y0, xb - xa, f.ph);
    }
    ctx.restore();
  }
  function drawReadout(ctx, f, lines, atX) {
    if (!lines.length) return;
    var w = 0; lines.forEach(function (l) { w = Math.max(w, measure(ctx, l)); });
    w += 10;
    var h = lines.length * LH + 6;
    var x = atX != null && atX > f.x0 + f.pw / 2 ? f.x0 + 6 : f.x1 - w - 6;
    var y = f.y0 + 4;
    ctx.fillStyle = C.white; ctx.fillRect(x, y, w, h);
    ctx.strokeStyle = C.black; ctx.lineWidth = 1; ctx.strokeRect(px(x), px(y), w, h);
    lines.forEach(function (l, i) { text(ctx, l, x + 5, y + fontPx + 2 + i * LH); });
  }

  // ------------------------------------------------------------------ interaction (line/candles)
  function attachInteraction(st) {
    if (st.handlers) return;
    var canvas = st.canvas, drag = null;
    var h = {
      move: function (e) {
        var r = canvas.getBoundingClientRect(), x = e.clientX - r.left, y = e.clientY - r.top;
        if (drag && st.geom) {
          var dx = x - drag.x;
          var span = drag.max - drag.min, perPx = span / st.geom.pw;
          var nmin = drag.min - dx * perPx, nmax = drag.max - dx * perPx;
          var ext = st.extent;
          if (nmin < ext.min) { nmax += ext.min - nmin; nmin = ext.min; }
          if (nmax > ext.max) { nmin -= nmax - ext.max; nmax = ext.max; }
          st.view = { min: nmin, max: nmax };
        }
        st.hover = { x: x, y: y };
        schedule(st);
      },
      leave: function () { st.hover = null; drag = null; schedule(st); },
      down: function (e) {
        if (!st.geom || !st.extent) return;
        var r = canvas.getBoundingClientRect(), v = st.view || st.extent;
        drag = { x: e.clientX - r.left, min: v.min, max: v.max };
        canvas.style.cursor = 'grabbing'; e.preventDefault();
      },
      up: function () { drag = null; canvas.style.cursor = 'crosshair'; },
      wheel: function (e) {
        if (!st.geom || !st.extent) return;
        e.preventDefault();
        var r = canvas.getBoundingClientRect(), x = e.clientX - r.left;
        var f = st.geom, ext = st.extent, v = st.view || ext;
        var frac = clamp((x - f.x0) / f.pw, 0, 1);
        var factor = Math.exp(clamp(e.deltaY, -100, 100) * 0.0025);
        var span = (v.max - v.min) * factor;
        var minSpan = st.minSpan || (ext.max - ext.min) / 1000;
        span = clamp(span, minSpan, ext.max - ext.min);
        var center = v.min + (v.max - v.min) * frac;
        var nmin = center - span * frac, nmax = center + span * (1 - frac);
        if (nmin < ext.min) { nmax += ext.min - nmin; nmin = ext.min; }
        if (nmax > ext.max) { nmin -= nmax - ext.max; nmax = ext.max; }
        st.view = { min: nmin, max: nmax };
        st.hover = { x: x, y: e.clientY - r.top };
        schedule(st);
      },
      dbl: function () { st.view = null; schedule(st); }
    };
    canvas.addEventListener('mousemove', h.move);
    canvas.addEventListener('mouseleave', h.leave);
    canvas.addEventListener('mousedown', h.down);
    global.addEventListener('mouseup', h.up);
    canvas.addEventListener('wheel', h.wheel, { passive: false });
    canvas.addEventListener('dblclick', h.dbl);
    canvas.style.cursor = 'crosshair';
    st.handlers = h;
  }
  function detachInteraction(st) {
    var h = st.handlers; if (!h) return;
    var canvas = st.canvas;
    canvas.removeEventListener('mousemove', h.move);
    canvas.removeEventListener('mouseleave', h.leave);
    canvas.removeEventListener('mousedown', h.down);
    global.removeEventListener('mouseup', h.up);
    canvas.removeEventListener('wheel', h.wheel);
    canvas.removeEventListener('dblclick', h.dbl);
    canvas.style.cursor = '';
    st.handlers = null;
  }

  // ------------------------------------------------------------------ line
  function renderLine(st, g) {
    var ctx = g.ctx, opts = st.opts || {}, series = st.data || [];
    var norm = [];
    series.forEach(function (s, i) {
      var pts = (s.points || []).map(pt).filter(function (p) { return isFinite(p[0]) && isFinite(p[1]); }).sort(function (a, b) { return a[0] - b[0]; });
      if (pts.length) norm.push({ name: s.name || ('series ' + (i + 1)), color: s.color || SERIES_COLORS[i % SERIES_COLORS.length], pts: pts, step: s.step != null ? s.step : opts.step });
    });
    if (!norm.length) { noData(ctx, g.w, g.h, opts.emptyLabel); return; }
    var xMinAll = Infinity, xMaxAll = -Infinity;
    norm.forEach(function (s) { xMinAll = Math.min(xMinAll, s.pts[0][0]); xMaxAll = Math.max(xMaxAll, s.pts[s.pts.length - 1][0]); });
    if (xMinAll === xMaxAll) { xMinAll -= 1; xMaxAll += 1; }
    st.extent = { min: xMinAll, max: xMaxAll };
    var totalPts = 0; norm.forEach(function (s) { totalPts += s.pts.length; });
    st.minSpan = (xMaxAll - xMinAll) / Math.max(1, totalPts / norm.length) * MIN_POINTS_VISIBLE;
    var view = st.view && opts.interactive ? st.view : st.extent;
    var xMin = view.min, xMax = view.max;

    // y domain over the visible window
    var yMin = Infinity, yMax = -Infinity;
    norm.forEach(function (s) {
      for (var i = 0; i < s.pts.length; i++) {
        var p = s.pts[i];
        if (p[0] < xMin || p[0] > xMax) continue;
        if (p[1] < yMin) yMin = p[1]; if (p[1] > yMax) yMax = p[1];
      }
    });
    if (!isFinite(yMin)) { yMin = 0; yMax = 1; }
    if (yMin === yMax) { yMin -= Math.abs(yMin) * 0.05 || 1; yMax += Math.abs(yMax) * 0.05 || 1; }
    var f = frame(g, yMin, yMax, opts, ctx);
    f.xToPx = function (x) { return f.x0 + (x - xMin) / (xMax - xMin) * f.pw; };
    st.geom = f;

    if (opts.yLabel) text(ctx, String(opts.yLabel).toUpperCase(), f.x0, f.y0 - 5, { font: FONT_B, color: C.muted });
    drawSignalBands(ctx, f, opts.signal, f.xToPx, xMin, xMax);
    drawYAxis(ctx, f);
    if (opts.xTime !== false) drawXTimeAxis(ctx, f, xMin, xMax);
    else drawXNumAxis(ctx, f, xMin, xMax);

    ctx.save(); ctx.beginPath(); ctx.rect(f.x0 + 1, f.y0, f.pw, f.ph); ctx.clip();
    norm.forEach(function (s) { drawSeries(ctx, f, s, xMin, xMax); });
    ctx.restore();
    if (norm.length > 1 || opts.legend) drawLegend(ctx, f, norm);

    if (opts.interactive) {
      attachInteraction(st);
      if (st.hover && st.hover.x >= f.x0 && st.hover.x <= f.x1 && st.hover.y >= f.y0 && st.hover.y <= f.y1) {
        var hx = xMin + (st.hover.x - f.x0) / f.pw * (xMax - xMin);
        var lines = [], snapX = null;
        norm.forEach(function (s) {
          var i = nearestIdx(s.pts, hx);
          if (i < 0) return;
          if (snapX == null) snapX = s.pts[i][0];
          lines.push(s.name + ': ' + fmtNum(s.pts[i][1], f.yt.step / 10));
        });
        if (snapX != null) {
          var cx = Math.round(f.xToPx(snapX));
          dotV(ctx, cx, f.y0, f.y1, C.black);
          dotH(ctx, f.x0, f.x1, st.hover.y, C.black);
          lines.unshift(opts.xTime !== false ? fmtTimeFull(snapX) : 'x=' + fmtNum(snapX));
          drawReadout(ctx, f, lines, st.hover.x);
        }
      }
    }
  }
  function drawXNumAxis(ctx, f, xMin, xMax) {
    var t = niceTicks(xMin, xMax, Math.max(2, Math.floor(f.pw / 60)));
    t.ticks.forEach(function (v) {
      if (v < xMin || v > xMax) return;
      var x = Math.round(f.x0 + (v - xMin) / (xMax - xMin) * f.pw);
      if (x <= f.x0 || x > f.x1) return;
      dotV(ctx, x, f.y0, f.y1 - 2, C.greyDark);
      vline(ctx, x, f.y1, f.y1 + 3, C.black);
      text(ctx, fmtNum(v, t.step), x, f.y1 + fontPx + 1, { align: 'center' });
    });
  }
  function drawSeries(ctx, f, s, xMin, xMax) {
    var pts = s.pts, n = pts.length;
    if (n === 1) { var x = f.xToPx(pts[0][0]), y = f.yToPx(pts[0][1]); ctx.fillStyle = s.color; ctx.fillRect(Math.round(x) - 1, Math.round(y) - 1, 3, 3); return; }
    var start = Math.max(0, nearestIdx(pts, xMin) - 1), end = Math.min(n - 1, nearestIdx(pts, xMax) + 1);
    var lx = null, ly = null;
    for (var i = start; i <= end; i++) {
      var X = f.xToPx(pts[i][0]), Y = f.yToPx(pts[i][1]);
      if (lx != null) {
        if (s.step) { bline(ctx, lx, ly, X, ly, s.color); bline(ctx, X, ly, X, Y, s.color); }
        else bline(ctx, lx, ly, X, Y, s.color);
      }
      lx = X; ly = Y;
    }
  }
  function nearestIdx(pts, x) { // binary search on sorted [x,y] points
    var lo = 0, hi = pts.length - 1;
    if (hi < 0) return -1;
    while (lo < hi) { var mid = (lo + hi) >> 1; if (pts[mid][0] < x) lo = mid + 1; else hi = mid; }
    if (lo > 0 && Math.abs(pts[lo - 1][0] - x) < Math.abs(pts[lo][0] - x)) lo--;
    return lo;
  }

  // ------------------------------------------------------------------ candles
  function renderCandles(st, g) {
    var ctx = g.ctx, opts = st.opts || {};
    var bars = (st.data || []).map(function (b) {
      return { x: toX(b.ts != null ? b.ts : b.t), o: +b.open, h: +b.high, l: +b.low, c: +b.close, v: b.volume == null ? null : +b.volume };
    }).filter(function (b) { return isFinite(b.x) && isFinite(b.o) && isFinite(b.h) && isFinite(b.l) && isFinite(b.c); })
      .sort(function (a, b) { return a.x - b.x; });
    var n = bars.length;
    if (!n) { noData(ctx, g.w, g.h, opts.emptyLabel); return; }
    // candles use index space for x so gaps (weekends) do not leave holes
    st.extent = { min: -0.5, max: n - 0.5 };
    st.minSpan = MIN_POINTS_VISIBLE;
    var view = st.view && opts.interactive !== false ? st.view : st.extent;
    var i0 = Math.max(0, Math.floor(view.min)), i1 = Math.min(n - 1, Math.ceil(view.max));
    var yMin = Infinity, yMax = -Infinity, vMax = 0, hasVol = false;
    for (var i = i0; i <= i1; i++) { var b = bars[i]; if (b.l < yMin) yMin = b.l; if (b.h > yMax) yMax = b.h; if (b.v != null) { hasVol = true; if (b.v > vMax) vMax = b.v; } }
    if (yMin === yMax) { yMin -= 1; yMax += 1; }
    var showVol = hasVol && opts.volume !== false && g.h > 120;
    var f = frame(g, yMin, yMax, opts, ctx);
    var volH = showVol ? Math.round(f.ph * 0.2) : 0;
    if (showVol) { f.y1 -= volH + 4; f.ph = f.y1 - f.y0; f.yToPx = function (v) { return f.y1 - (v - f.yt.min) / (f.yt.max - f.yt.min) * f.ph; }; }
    var span = view.max - view.min;
    f.xToPx = function (idx) { return f.x0 + (idx - view.min) / span * f.pw; };
    st.geom = f;
    var slot = f.pw / span;
    var bodyW = Math.max(1, Math.floor(slot * 0.7)); if (bodyW % 2 === 0 && bodyW > 1) bodyW--;

    if (opts.yLabel) text(ctx, String(opts.yLabel).toUpperCase(), f.x0, f.y0 - 5, { font: FONT_B, color: C.muted });
    // signal bands: map ts → index position
    if (opts.signal && opts.signal.length) {
      var xs = bars.map(function (b) { return b.x; });
      drawSignalBands(ctx, f, opts.signal.map(function (s) { return { ts: idxOf(xs, toX(s.ts)), direction: s.direction }; }), f.xToPx, view.min, view.max);
    }
    drawYAxis(ctx, f);
    // x axis: pick ~pw/70 labelled bars
    var every = Math.max(1, Math.ceil(span / Math.max(2, Math.floor(f.pw / 70))));
    var tspan = bars[n - 1].x - bars[0].x;
    var baseY = showVol ? f.y1 + volH + 4 : f.y1;
    hline(ctx, f.x0, f.x1, baseY, C.black);
    for (i = i0; i <= i1; i++) {
      if (i % every) continue;
      var x = Math.round(f.xToPx(i));
      if (x <= f.x0 || x > f.x1) continue;
      dotV(ctx, x, f.y0, baseY - 2, C.greyDark);
      vline(ctx, x, baseY, baseY + 3, C.black);
      text(ctx, fmtTime(bars[i].x, tspan), x, baseY + 13, { align: 'center' });
    }
    ctx.save(); ctx.beginPath(); ctx.rect(f.x0 + 1, f.y0, f.pw, baseY - f.y0); ctx.clip();
    for (i = i0; i <= i1; i++) {
      b = bars[i];
      var cx = Math.round(f.xToPx(i));
      var up = b.c >= b.o, color = up ? C.green : C.red;
      vline(ctx, cx, f.yToPx(b.h), f.yToPx(b.l), C.black);
      var yo = Math.round(f.yToPx(b.o)), yc = Math.round(f.yToPx(b.c));
      var top = Math.min(yo, yc), hgt = Math.max(1, Math.abs(yc - yo));
      ctx.fillStyle = color; ctx.fillRect(cx - (bodyW >> 1), top, bodyW, hgt);
      if (bodyW >= 3) { ctx.strokeStyle = C.black; ctx.lineWidth = 1; ctx.strokeRect(cx - (bodyW >> 1) + 0.5, top + 0.5, bodyW - 1, Math.max(1, hgt - 1)); }
      if (showVol && b.v != null && vMax > 0) {
        var vh = Math.round(b.v / vMax * volH);
        ctx.fillStyle = up ? C.teal : C.greyDark;
        ctx.fillRect(cx - (bodyW >> 1), baseY - vh, bodyW, vh);
      }
    }
    ctx.restore();
    if (showVol) { hline(ctx, f.x0, f.x1, f.y1 + 2, C.greyDark); text(ctx, 'VOL', f.x0 + 4, f.y1 + 12, { color: C.muted }); }

    if (opts.interactive !== false) {
      attachInteraction(st);
      if (st.hover && st.hover.x >= f.x0 && st.hover.x <= f.x1 && st.hover.y >= f.y0 && st.hover.y <= baseY) {
        var hi = clamp(Math.round(view.min + (st.hover.x - f.x0) / f.pw * span), 0, n - 1);
        var hb = bars[hi], hx = Math.round(f.xToPx(hi));
        dotV(ctx, hx, f.y0, baseY, C.black);
        dotH(ctx, f.x0, f.x1, st.hover.y, C.black);
        var st10 = f.yt.step / 10;
        var lines = [fmtTimeFull(hb.x),
          'O ' + fmtNum(hb.o, st10) + '  H ' + fmtNum(hb.h, st10),
          'L ' + fmtNum(hb.l, st10) + '  C ' + fmtNum(hb.c, st10),
          'CHG ' + ((hb.c - hb.o) >= 0 ? '+' : '') + ((hb.c - hb.o) / (hb.o || 1) * 100).toFixed(2) + '%'];
        if (hb.v != null) lines.push('VOL ' + fmtNum(hb.v));
        drawReadout(ctx, f, lines, st.hover.x);
      }
    }
  }
  function idxOf(xs, x) { // fractional index of time x within sorted xs
    var lo = 0, hi = xs.length - 1;
    if (hi < 0 || !isFinite(x)) return -1;
    if (x <= xs[0]) return 0; if (x >= xs[hi]) return hi;
    while (lo < hi - 1) { var mid = (lo + hi) >> 1; if (xs[mid] <= x) lo = mid; else hi = mid; }
    return lo + (x - xs[lo]) / ((xs[hi] - xs[lo]) || 1);
  }

  // ------------------------------------------------------------------ gauge
  function renderGauge(st, g) {
    var ctx = g.ctx, v = st.data, label = st.opts.label;
    var w = g.w, h = g.h;
    if (v == null || !isFinite(v)) { noData(ctx, w, h, st.opts.emptyLabel); return; }
    v = clamp(+v, -1, 1);
    var N = 20, margin = 10;
    var lh = Math.round(fontPx * 1.25);
    var labelH = label ? lh : 0;
    var meterH = Math.max(10, Math.min(18, Math.round(h * 0.2)));
    var need = labelH + 10 + meterH + lh * 2;
    var rowTop = Math.max(4, Math.round((h - need) / 2));
    var meterTop = rowTop + labelH + 10;
    var endLabelW = Math.round(measure(ctx, 'SHORT', FONT_B)) + 10;
    var mx0 = margin + endLabelW, mx1 = w - margin - endLabelW;
    var segW = Math.floor((mx1 - mx0) / N), gap = 1;
    var usedW = segW * N; mx1 = mx0 + usedW;
    var cx = mx0 + usedW / 2;
    if (label) text(ctx, String(label).toUpperCase(), w / 2, rowTop + labelH - 3, { font: FONT_B, color: C.muted, align: 'center' });
    // well behind segments
    ctx.fillStyle = C.paper; ctx.fillRect(mx0 - 2, meterTop - 2, usedW + 4, meterH + 4);
    hline(ctx, mx0 - 2, mx1 + 1, meterTop - 2, C.greyDark); vline(ctx, mx0 - 2, meterTop - 2, meterTop + meterH + 1, C.greyDark);
    hline(ctx, mx0 - 2, mx1 + 1, meterTop + meterH + 1, C.white); vline(ctx, mx1 + 1, meterTop - 2, meterTop + meterH + 1, C.white);
    var litFrom = v < 0 ? N / 2 + Math.round(v * N / 2) : N / 2, litTo = v < 0 ? N / 2 : N / 2 + Math.round(v * N / 2);
    for (var i = 0; i < N; i++) {
      var sx = mx0 + i * segW;
      var neg = i < N / 2;
      var lit = i >= litFrom && i < litTo;
      ctx.fillStyle = lit ? (neg ? C.red : C.green) : C.greyLight;
      ctx.fillRect(sx, meterTop, segW - gap, meterH);
      if (!lit) { ctx.strokeStyle = C.greyDark; ctx.lineWidth = 1; ctx.strokeRect(sx + 0.5, meterTop + 0.5, segW - gap - 1, meterH - 1); }
    }
    vline(ctx, cx, meterTop - 4, meterTop + meterH + 3, C.black); // centre mark
    // needle
    var nx = Math.round(mx0 + (v + 1) / 2 * usedW);
    ctx.fillStyle = C.black; ctx.fillRect(nx - 1, meterTop - 5, 3, meterH + 10);
    ctx.beginPath(); ctx.moveTo(nx - 5, meterTop - 9); ctx.lineTo(nx + 6, meterTop - 9); ctx.lineTo(nx + 0.5, meterTop - 3); ctx.closePath(); ctx.fill();
    // scale labels
    text(ctx, 'SHORT', mx0 - 6, meterTop + meterH / 2, { font: FONT_B, color: C.red, align: 'right', baseline: 'middle' });
    text(ctx, 'LONG', mx1 + 6, meterTop + meterH / 2, { font: FONT_B, color: C.green, align: 'left', baseline: 'middle' });
    text(ctx, '-1', mx0, meterTop + meterH + lh - 4, { align: 'left' });
    text(ctx, '0', cx, meterTop + meterH + lh - 4, { align: 'center' });
    text(ctx, '+1', mx1, meterTop + meterH + lh - 4, { align: 'right' });
    text(ctx, (v >= 0 ? '+' : '') + v.toFixed(2), w / 2, meterTop + meterH + lh * 2 - 4, { font: FONT_L, align: 'center' });
  }

  // ------------------------------------------------------------------ bars
  function renderBars(st, g) {
    var ctx = g.ctx, items = (st.data || []).filter(function (it) { return it && isFinite(+it.value); }), opts = st.opts || {};
    var w = g.w, h = g.h;
    if (!items.length) { noData(ctx, w, h, opts.emptyLabel); return; }
    var labelW = 0;
    items.forEach(function (it) { labelW = Math.max(labelW, measure(ctx, String(it.label == null ? '' : it.label))); });
    labelW = Math.min(Math.round(labelW) + 8, Math.floor(w * 0.4));
    var vMin = 0, vMax = 0;
    items.forEach(function (it) { vMin = Math.min(vMin, +it.value); vMax = Math.max(vMax, +it.value); });
    if (vMin < 0 && vMax > 0) { var m = Math.max(-vMin, vMax); vMin = -m; vMax = m; }
    if (vMin === vMax) vMax = vMin + 1;
    var t = niceTicks(vMin, vMax, Math.max(2, Math.floor((w - labelW) / 60)));
    var x0 = labelW + 6, x1 = w - 10 - Math.round(measure(ctx, '+0.00', FONT_B)), top = 8, bottom = fontPx + 6;
    var n = items.length, rowH = Math.max(Math.round(fontPx) + 2, Math.min(24, Math.floor((h - top - bottom) / n)));
    var barH = Math.max(4, rowH - 4);
    function xOf(v) { return x0 + (v - t.min) / (t.max - t.min) * (x1 - x0); }
    var zx = Math.round(xOf(0));
    var yEnd = top + rowH * n;
    t.ticks.forEach(function (tv) {
      var x = Math.round(xOf(tv));
      if (x < x0 || x > x1) return;
      dotV(ctx, x, top, yEnd, C.greyDark);
      text(ctx, fmtNum(tv, t.step), x, yEnd + fontPx, { align: 'center', color: C.muted });
    });
    items.forEach(function (it, i) {
      var y = top + i * rowH + Math.floor((rowH - barH) / 2);
      var v = +it.value, xv = Math.round(xOf(v));
      var bx = Math.min(zx, xv), bw = Math.max(1, Math.abs(xv - zx));
      ctx.fillStyle = it.color || (v < 0 ? C.red : C.navy);
      ctx.fillRect(bx, y, bw, barH);
      ctx.strokeStyle = C.black; ctx.lineWidth = 1; ctx.strokeRect(bx + 0.5, y + 0.5, bw - 1 || 1, barH - 1);
      text(ctx, String(it.label == null ? '' : it.label), labelW, y + barH / 2, { align: 'right', baseline: 'middle' });
      var vt = (v > 0 && vMin < 0 ? '+' : '') + fmtNum(v, t.step / 10);
      var tw = measure(ctx, vt, FONT_B);
      if (v >= 0) text(ctx, vt, xv + 4, y + barH / 2, { align: 'left', baseline: 'middle', font: FONT_B });
      else if (xv - 4 - tw > labelW + 6) text(ctx, vt, xv - 4, y + barH / 2, { align: 'right', baseline: 'middle', font: FONT_B });
      else text(ctx, vt, zx + 4, y + barH / 2, { align: 'left', baseline: 'middle', font: FONT_B });
    });
    vline(ctx, zx, top - 2, yEnd, C.black);
  }

  // ------------------------------------------------------------------ spark
  function renderSpark(st, g) {
    var ctx = g.ctx, opts = st.opts || {}, raw = st.data || [];
    var vals = raw.map(function (p) { return typeof p === 'number' ? p : pt(p)[1]; }).filter(function (v) { return isFinite(v); });
    var w = g.w, h = g.h;
    if (!vals.length) { noData(ctx, w, h, opts.emptyLabel); return; }
    var mn = Math.min.apply(null, vals), mx = Math.max.apply(null, vals);
    if (mn === mx) { mn -= 1; mx += 1; }
    var pad = 3, x0 = pad, x1 = w - pad - 1, y0 = pad, y1 = h - pad - 1;
    var n = vals.length;
    function X(i) { return n === 1 ? (x0 + x1) / 2 : x0 + i / (n - 1) * (x1 - x0); }
    function Y(v) { return y1 - (v - mn) / (mx - mn) * (y1 - y0); }
    var color = opts.color || (vals[n - 1] >= vals[0] ? C.green : C.red);
    if (opts.baseline !== false) dotH(ctx, x0, x1, Y(vals[0]), C.greyDark);
    ctx.save(); ctx.beginPath(); ctx.rect(2, 2, w - 4, h - 4); ctx.clip();
    for (var i = 1; i < n; i++) bline(ctx, X(i - 1), Y(vals[i - 1]), X(i), Y(vals[i]), color);
    ctx.restore();
    var lx = Math.round(X(n - 1)), ly = Math.round(Y(vals[n - 1]));
    ctx.fillStyle = color; ctx.fillRect(lx - 1, ly - 1, 3, 3);
  }

  // ------------------------------------------------------------------ public API
  var TWCharts = {
    colors: C,
    line: function (el, series, opts) { var st = ensure(el, 'line'); if (!st) return; st.data = series || []; st.opts = opts || {}; render(st); },
    candles: function (el, bars, opts) { var st = ensure(el, 'candles'); if (!st) return; st.data = bars || []; st.opts = opts || {}; render(st); },
    gauge: function (el, value, label) { var st = ensure(el, 'gauge'); if (!st) return; st.data = value; st.opts = typeof label === 'object' && label ? label : { label: label }; render(st); },
    bars: function (el, items, opts) { var st = ensure(el, 'bars'); if (!st) return; st.data = items || []; st.opts = opts || {}; render(st); },
    spark: function (el, values, opts) { var st = ensure(el, 'spark'); if (!st) return; st.data = values || []; st.opts = opts || {}; render(st); },
    /** Zoom an interactive line/candles chart to [xMin,xMax] (time ms for line, bar indices for candles). */
    setRange: function (el, xMin, xMax) {
      el = resolve(el); var st = el && (charts ? charts.get(el) : el.__twChart); if (!st || !st.extent) return;
      st.view = { min: Math.max(st.extent.min, Math.min(xMin, xMax)), max: Math.min(st.extent.max, Math.max(xMin, xMax)) };
      schedule(st);
    },
    resetRange: function (el) { el = resolve(el); var st = el && (charts ? charts.get(el) : el.__twChart); if (!st) return; st.view = null; schedule(st); },
    /** Re-render (e.g. after a theme change). */
    refresh: function (el) { el = resolve(el); var st = el && (charts ? charts.get(el) : el.__twChart); if (st) schedule(st); },
    /** Re-render every live chart (after the root font size changed: "Large text" toggle). */
    rerenderAll: function () {
      syncFonts();
      registry = registry.filter(function (st) { return st.canvas && st.canvas.isConnected !== false && (charts ? charts.get(st.el) === st : st.el.__twChart === st); });
      registry.forEach(schedule);
    },
    /** Current chart font size in CSS px (>= 13.5). */
    fontSize: function () { syncFonts(); return fontPx; },
    destroy: function (el) {
      el = resolve(el); if (!el) return;
      var st = charts ? charts.get(el) : el.__twChart;
      if (!st) return;
      detachInteraction(st);
      if (st.ro) st.ro.disconnect();
      if (st.raf) global.cancelAnimationFrame(st.raf);
      if (st.canvas.parentNode) st.canvas.parentNode.removeChild(st.canvas);
      if (charts) charts.delete(el); else delete el.__twChart;
      registry = registry.filter(function (x) { return x !== st; });
    }
  };
  global.TWCharts = TWCharts;
})(typeof window !== 'undefined' ? window : this);
