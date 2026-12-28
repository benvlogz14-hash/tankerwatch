/* Interactive canvas charts for the Markets, Compare and Tracker screens. Separate from charts.js (TWCharts):
 *   TWMarketsChart.candles(el, bars, opts)   bars: [{t,o,h,l,c,v}], t in epoch ms
 *   TWMarketsChart.line(el, series, opts)    series: [{name,color,points:[[x,y]],band:[[x,lo,hi]]}]
 * Both return a handle: {setData, append, resetView, destroy, el}. Wheel or +/- zooms, drag or arrows pan,
 * double-click or 0 resets, hover shows a crosshair and readout. No external libraries.
 */
(function () {
  'use strict';
  const C = {navy: '#000080', teal: '#008080', red: '#C00000', green: '#008000', amber: '#FFB000', magenta: '#800080',
             ink: '#000000', muted: '#4A4A4A', grid: '#C0C0C0', white: '#FFFFFF'};
  const PAD = {l: 8, r: 74, t: 10, b: 24};  // at a 12px font; Chart.scale() grows r and b with the page's text size
  const hatchCache = {};
  function hatch(g, color) {  // 1px diagonal hatch in the series colour: a band you can see without a pastel tint
    if (hatchCache[color]) return hatchCache[color];
    const c = document.createElement('canvas'); c.width = c.height = 4;
    const p = c.getContext('2d'); p.fillStyle = color;
    p.fillRect(0, 3, 1, 1); p.fillRect(1, 2, 1, 1); p.fillRect(2, 1, 1, 1); p.fillRect(3, 0, 1, 1);
    return (hatchCache[color] = g.createPattern(c, 'repeat'));
  }
  const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
  const snap = v => Math.round(v) + 0.5;  // 1px lines land on whole pixels
  const two = n => String(n).padStart(2, '0');

  function compact(v) {
    if (v == null || !isFinite(v)) return '–';
    const a = Math.abs(v);
    for (const [n, s] of [[1e9, 'B'], [1e6, 'M'], [1e3, 'k']]) if (a >= n) return (v / n).toFixed(a >= n * 100 ? 0 : a >= n * 10 ? 1 : 2) + s;
    return v.toFixed(a >= 100 ? 0 : a >= 10 ? 1 : 2);
  }
  function stamp(t, intraday) {
    const d = new Date(t);
    const day = `${d.getUTCFullYear()}-${two(d.getUTCMonth() + 1)}-${two(d.getUTCDate())}`;
    return intraday ? `${day} ${two(d.getUTCHours())}:${two(d.getUTCMinutes())} UTC` : day;
  }
  function niceTicks(lo, hi, n) {
    const raw = (hi - lo) / Math.max(1, n), mag = Math.pow(10, Math.floor(Math.log10(raw)));
    const step = [1, 2, 2.5, 5, 10].map(m => m * mag).find(s => s >= raw) || raw;
    const out = [];
    for (let v = Math.ceil(lo / step) * step; v <= hi + step * 1e-9; v += step) out.push(v);
    return out;
  }

  class Chart {
    constructor(el, model, opts) {
      this.el = el; this.model = model; this.opts = opts || {};
      el.textContent = '';
      this.canvas = document.createElement('canvas');
      this.canvas.tabIndex = 0;
      this.canvas.setAttribute('role', 'img');
      this.canvas.style.cssText = 'display:block;width:100%;height:100%;touch-action:none;cursor:crosshair';
      el.appendChild(this.canvas);
      this.ctx = this.canvas.getContext('2d');
      this.mouse = null; this.drag = null; this.frame = 0;
      this.scale();
      this.resetView();
      const on = (t, f, o) => this.canvas.addEventListener(t, f, o);
      on('wheel', e => { e.preventDefault(); this.zoom(Math.exp(clamp(e.deltaY, -200, 200) * 0.002), this.xAt(e.offsetX)); }, {passive: false});
      on('pointerdown', e => { this.canvas.setPointerCapture(e.pointerId); this.drag = {x: e.offsetX, view: this.view.slice()}; });
      on('pointermove', e => {
        this.mouse = {x: e.offsetX, y: e.offsetY};
        if (this.drag) {
          const [a, b] = this.drag.view, dx = (this.drag.x - e.offsetX) / this.plotW() * (b - a);
          this.setView(a + dx, b + dx);
        }
        this.redraw();
      });
      const up = () => { this.drag = null; };
      on('pointerup', up); on('pointercancel', up);
      on('pointerleave', () => { this.mouse = null; this.redraw(); });
      on('dblclick', () => this.resetView());
      on('blur', () => { this.mouse = null; this.redraw(); });
      on('keydown', e => {
        const [a, b] = this.view, step = (b - a) * 0.1;
        if (e.key === 'ArrowLeft') this.setView(a - step, b - step);
        else if (e.key === 'ArrowRight') this.setView(a + step, b + step);
        else if (e.key === '+' || e.key === '=') this.zoom(0.8, (a + b) / 2);
        else if (e.key === '-') this.zoom(1.25, (a + b) / 2);
        else if (e.key === '0') this.resetView();
        else return;
        e.preventDefault();
      });
      this.ro = new ResizeObserver(() => this.redraw());
      this.ro.observe(el);
    }
    /** Follow the page's root font size, so the Large text setting reaches the canvas too. */
    scale() {
      this.fontPx = Math.max(13.5, parseFloat(getComputedStyle(document.documentElement).fontSize) || 13.5);
      const k = this.fontPx / 12;
      this.pad = {l: PAD.l, t: PAD.t, r: Math.round(PAD.r * k), b: Math.round(PAD.b * k)};
    }
    extent() { return this.model.extent(); }
    plotW() { return Math.max(1, this.canvas.clientWidth - this.pad.l - this.pad.r); }
    xAt(px) { const [a, b] = this.view; return a + (px - this.pad.l) / this.plotW() * (b - a); }
    px(x) { const [a, b] = this.view; return this.pad.l + (x - a) / (b - a) * this.plotW(); }
    resetView() { this.view = this.extent().slice(); this.redraw(); }
    setView(a, b) {
      const [lo, hi] = this.extent(), span = clamp(b - a, Math.min(this.model.minSpan, hi - lo), hi - lo);
      a = clamp(a, lo, hi - span);
      this.view = [a, a + span];
      this.redraw();
    }
    zoom(f, at) { const [a, b] = this.view; this.setView(at - (at - a) * f, at + (b - at) * f); }
    setModel(model) {
      const old = this.extent(), full = this.view[0] <= old[0] && this.view[1] >= old[1], atEnd = this.view[1] >= old[1] - 1e-9;
      this.model = model;
      const now = this.extent();
      if (full) this.view = now.slice();
      else if (atEnd) { const s = this.view[1] - this.view[0]; this.setView(now[1] - s, now[1]); }  // follow live data
      else this.setView(this.view[0], this.view[1]);
      this.redraw();
    }
    redraw() { if (!this.frame) this.frame = requestAnimationFrame(() => { this.frame = 0; this.draw(); }); }
    destroy() { this.ro.disconnect(); cancelAnimationFrame(this.frame); this.frame = -1; this.el.textContent = ''; }

    draw() {
      const w = this.canvas.clientWidth, h = this.canvas.clientHeight, dpr = window.devicePixelRatio || 1, g = this.ctx;
      if (!w || !h) return;
      if (this.canvas.width !== Math.round(w * dpr) || this.canvas.height !== Math.round(h * dpr)) {
        this.canvas.width = Math.round(w * dpr); this.canvas.height = Math.round(h * dpr);
      }
      this.scale();
      const pad = this.pad, fpx = this.fontPx;
      g.setTransform(dpr, 0, 0, dpr, 0, 0);
      g.fillStyle = C.white; g.fillRect(0, 0, w, h);
      g.font = `${fpx}px "Courier New", "Lucida Console", monospace`; g.textBaseline = 'middle';
      const m = this.model;
      if (m.empty()) {
        g.fillStyle = C.muted; g.textAlign = 'center';
        g.fillText(this.opts.emptyText || 'NO DATA YET', w / 2, h / 2);
        return;
      }
      const x0 = pad.l, x1 = w - pad.r, y1 = h - pad.b, volH = m.hasVolume && this.opts.volume ? Math.round((y1 - pad.t) * 0.18) : 0;
      const y0 = pad.t, yb = y1 - (volH ? volH + 6 : 0);
      let [lo, hi] = m.yRange(this.view);
      if (lo === hi) { const d = Math.abs(lo) * 0.01 || 1; lo -= d; hi += d; }
      const padY = (hi - lo) * 0.06; lo -= padY; hi += padY;
      const Y = v => yb - (v - lo) / (hi - lo) * (yb - y0), X = v => this.px(v);
      const fmt = this.opts.format || compact;

      g.save(); g.beginPath(); g.rect(x0, y0, x1 - x0, y1 - y0); g.clip();
      for (const b of (this.opts.bands || [])) {  // long/short stretches behind the price
        const a = m.bandX(b.start), z = m.bandX(b.end, true);
        if (z <= a) continue;
        const px = X(a), pw = X(z) - px, col = b.direction === 'long' ? C.green : C.red;
        g.fillStyle = hatch(g, col); g.fillRect(px, y0, pw, yb - y0);
        g.fillStyle = col; g.fillRect(px, b.direction === 'long' ? yb - 4 : y0, pw, 4);  // position as well as color
      }
      g.restore();

      g.strokeStyle = C.grid; g.lineWidth = 1; g.setLineDash([1, 3]); g.fillStyle = C.ink; g.textAlign = 'left';
      for (const v of niceTicks(lo, hi, clamp((yb - y0) / 44, 2, 8))) {
        const y = Math.round(Y(v)) + 0.5;
        g.beginPath(); g.moveTo(x0, y); g.lineTo(x1, y); g.stroke(); g.fillText(fmt(v), x1 + 6, y);
      }
      g.textAlign = 'center';
      let lastRight = -1e9;
      for (const [v, label] of m.xTicks(this.view, clamp((x1 - x0) / 110, 2, 10))) {
        const x = Math.round(X(v)) + 0.5, half = g.measureText(label).width / 2;
        if (x < x0 || x > x1) continue;
        g.beginPath(); g.moveTo(x, y0); g.lineTo(x, y1); g.stroke();
        const cx = clamp(x, x0 + half, x1 - half);
        if (cx - half > lastRight + 10) { g.fillText(label, cx, y1 + pad.b / 2 + 1); lastRight = cx + half; }
      }
      g.setLineDash([]); g.strokeStyle = C.ink;
      g.beginPath(); g.moveTo(x0, y1 + 0.5); g.lineTo(x1 + 0.5, y1 + 0.5); g.lineTo(x1 + 0.5, y0); g.stroke();

      g.save(); g.beginPath(); g.rect(x0, y0, x1 - x0, y1 - y0 + 1); g.clip();
      m.paint(g, {X, Y, view: this.view, plotW: x1 - x0, volTop: y1 - volH, volBottom: y1, showVolume: !!volH});
      g.restore();

      if (this.mouse && !this.drag && this.mouse.x >= x0 && this.mouse.x <= x1) {
        const hit = m.pick(this.xAt(this.mouse.x));
        if (hit) this.crosshair(g, hit, X(hit.x), {x0, x1, y0, y1, yb, lo, hi, fmt});
      }
    }
    crosshair(g, hit, cx, b) {
      const x = Math.round(cx) + 0.5, y = Math.round(this.mouse.y) + 0.5;
      const line = this.fontPx + 4;
      g.strokeStyle = C.ink; g.setLineDash([2, 2]);
      g.beginPath(); g.moveTo(x, b.y0); g.lineTo(x, b.y1);
      const inPlot = y >= b.y0 && y <= b.yb;
      if (inPlot) { g.moveTo(b.x0, y); g.lineTo(b.x1, y); }
      g.stroke(); g.setLineDash([]);
      if (inPlot) {
        g.fillStyle = C.navy; g.fillRect(b.x1 + 1, y - line / 2 - 1, this.pad.r - 1, line + 2);
        g.fillStyle = C.white; g.textAlign = 'left';
        g.fillText(b.fmt(b.lo + (b.yb - y) / (b.yb - b.y0) * (b.hi - b.lo)), b.x1 + 6, y);
      }
      const lines = hit.lines(b.fmt), w = Math.max(...lines.map(l => g.measureText(l.text).width)) + (lines.some(l => l.color) ? 28 : 14);
      const h = lines.length * line + 8, tx = x + 12 + w > b.x1 ? x - 12 - w : x + 12, ty = clamp(this.mouse.y - h - 8, b.y0, b.y1 - h);
      g.fillStyle = C.white; g.fillRect(tx, ty, w, h);
      g.strokeStyle = C.ink; g.strokeRect(Math.round(tx) + 0.5, Math.round(ty) + 0.5, Math.round(w), h);
      g.textAlign = 'left';
      lines.forEach((l, i) => {
        const ly = ty + 4 + line / 2 + i * line;
        if (l.color) { g.fillStyle = l.color; g.fillRect(tx + 7, ly - 4, 8, 8); }
        g.fillStyle = C.ink; g.fillText(l.text, tx + (l.color ? 21 : 7), ly);
      });
    }
  }

  // Bars sit at 0,1,2,... rather than at their clock time, so nights and weekends leave no gaps.
  class BarModel {
    constructor(bars, style) {
      this.bars = bars || []; this.style = style; this.minSpan = 8;
      this.hasVolume = this.bars.some(b => b.v != null);
      let gap = Infinity;
      for (let i = 1; i < this.bars.length; i++) gap = Math.min(gap, this.bars[i].t - this.bars[i - 1].t);
      this.intraday = gap < 72000000;
    }
    empty() { return !this.bars.length; }
    extent() { return [-0.5, Math.max(1, this.bars.length) - 0.5]; }
    slice(view) { return [clamp(Math.floor(view[0]), 0, this.bars.length - 1), clamp(Math.ceil(view[1]), 0, this.bars.length - 1)]; }
    yRange(view) {
      const [a, b] = this.slice(view); let lo = Infinity, hi = -Infinity;
      for (let i = a; i <= b; i++) { lo = Math.min(lo, this.bars[i].l); hi = Math.max(hi, this.bars[i].h); }
      return [lo, hi];
    }
    bandX(t, end) {  // first bar at or after t; a band's end runs to the edge of its last bar
      let a = 0, b = this.bars.length;
      while (a < b) { const m = (a + b) >> 1; if (this.bars[m].t < t) a = m + 1; else b = m; }
      return end && a === this.bars.length - 1 ? a + 0.5 : a - 0.5;
    }
    xTicks(view, n) {
      const [a, b] = this.slice(view), step = Math.max(1, Math.round((b - a) / n)), out = [];
      const months = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
      const sameDay = this.bars[b].t - this.bars[a].t < 1.2 * 86400000;
      for (let i = Math.ceil(a / step) * step; i <= b; i += step) {
        const d = new Date(this.bars[i].t);
        out.push([i, this.intraday && sameDay ? `${two(d.getUTCHours())}:${two(d.getUTCMinutes())}` : `${d.getUTCDate()} ${months[d.getUTCMonth()]}`]);
      }
      return out;
    }
    paint(g, p) {
      const [a, b] = this.slice(p.view), step = p.plotW / (p.view[1] - p.view[0]), bw = Math.max(1, Math.floor(step * 0.7));
      if (p.showVolume) {
        let top = 0;
        for (let i = a; i <= b; i++) top = Math.max(top, this.bars[i].v || 0);
        g.fillStyle = '#808080';
        for (let i = a; top && i <= b; i++) {
          const vh = Math.round((this.bars[i].v || 0) / top * (p.volBottom - p.volTop));
          g.fillRect(Math.round(p.X(i) - bw / 2), p.volBottom - vh, bw, vh);
        }
      }
      if (this.style === 'line') {
        g.strokeStyle = C.navy; g.lineWidth = 1; g.beginPath();
        for (let i = a; i <= b; i++) g[i === a ? 'moveTo' : 'lineTo'](snap(p.X(i)), snap(p.Y(this.bars[i].c)));
        g.stroke();
        return;
      }
      for (let i = a; i <= b; i++) {
        const k = this.bars[i], up = k.c >= k.o, x = Math.round(p.X(i)), top = Math.round(p.Y(Math.max(k.o, k.c)));
        const bh = Math.max(1, Math.round(p.Y(Math.min(k.o, k.c))) - top);
        g.fillStyle = up ? C.green : C.red;
        g.fillRect(x, Math.round(p.Y(k.h)), 1, Math.max(1, Math.round(p.Y(k.l) - p.Y(k.h))));
        g.fillRect(x - (bw >> 1), top, bw, bh);
        if (up && bw >= 5 && bh > 2) { g.fillStyle = C.white; g.fillRect(x - (bw >> 1) + 1, top + 1, bw - 2, bh - 2); }  // rising bars are hollow
      }
    }
    pick(x) {
      const i = clamp(Math.round(x), 0, this.bars.length - 1), b = this.bars[i], prev = this.bars[i - 1];
      return {x: i, lines: () => {
        const f = v => v.toFixed(2), out = [{text: stamp(b.t, this.intraday)}, {text: `O ${f(b.o)}  H ${f(b.h)}`}, {text: `L ${f(b.l)}  C ${f(b.c)}`}];
        if (prev) { const c = (b.c / prev.c - 1) * 100; out.push({text: `${c >= 0 ? '▲ +' : '▼ '}${c.toFixed(2)}%`}); }
        if (b.v != null) out.push({text: `Vol ${compact(b.v)}`});
        return out;
      }};
    }
  }

  class LineModel {
    constructor(series, opts) {
      this.series = (series || []).filter(s => s.points && s.points.length); this.opts = opts;
      this.xs = [...new Set(this.series.flatMap(s => s.points.map(p => p[0])))].sort((a, b) => a - b);
      this.minSpan = this.xs.length > 1 ? (this.xs[this.xs.length - 1] - this.xs[0]) / 50 : 1;
    }
    empty() { return !this.series.length; }
    extent() {
      if (this.opts.xDomain) return this.opts.xDomain;
      if (!this.xs.length) return [0, 1];
      const a = this.xs[0], b = this.xs[this.xs.length - 1];
      return a === b ? [a - 1, b + 1] : [a, b];
    }
    yRange(view) {
      let lo = Infinity, hi = -Infinity;
      const see = (x, a, b) => { if (x >= view[0] && x <= view[1]) { lo = Math.min(lo, a); hi = Math.max(hi, b); } };
      for (const s of this.series) { s.points.forEach(p => see(p[0], p[1], p[1])); (s.band || []).forEach(p => see(p[0], p[1], p[2])); }
      return lo > hi ? [0, 1] : [lo, hi];
    }
    fmtX(x, long) { return this.opts.xFormat ? this.opts.xFormat(x) : stamp(x, true).slice(long ? 0 : 5, long ? 20 : 16); }
    xTicks(view, n) {
      const step = this.opts.xStep;
      if (!step) return niceTicks(view[0], view[1], n).map(v => [v, this.fmtX(v)]);
      const k = Math.max(1, Math.ceil((view[1] - view[0]) / step / n)) * step, out = [];
      for (let v = Math.ceil(view[0] / k) * k; v <= view[1]; v += k) out.push([v, this.fmtX(v)]);
      return out;
    }
    paint(g, p) {
      for (const s of this.series) {
        if (!s.band || s.band.length < 2) continue;
        g.fillStyle = hatch(g, s.color); g.beginPath();
        s.band.forEach((b, i) => g[i ? 'lineTo' : 'moveTo'](p.X(b[0]), p.Y(b[2])));
        [...s.band].reverse().forEach(b => g.lineTo(p.X(b[0]), p.Y(b[1])));
        g.fill();
      }
      for (const s of this.series) {
        g.strokeStyle = g.fillStyle = s.color; g.lineWidth = 1; g.beginPath();
        s.points.forEach((q, i) => g[i ? 'lineTo' : 'moveTo'](snap(p.X(q[0])), snap(p.Y(q[1]))));
        g.stroke();
        if (s.points.length <= 30) s.points.forEach(q => g.fillRect(Math.round(p.X(q[0])) - 2, Math.round(p.Y(q[1])) - 2, 5, 5));
      }
    }
    pick(x) {
      if (!this.xs.length) return null;
      const near = this.xs.reduce((a, b) => Math.abs(b - x) < Math.abs(a - x) ? b : a);
      return {x: near, lines: fmt => [{text: this.fmtX(near, true)}, ...this.series.flatMap(s => {
        const q = s.points.find(k => k[0] === near), b = (s.band || []).find(k => k[0] === near);
        return q ? [{color: s.color, text: `${s.name}: ${fmt(q[1])}${b ? ` (${fmt(b[1])}–${fmt(b[2])})` : ''}`}] : [];
      })]};
    }
  }

  const TW = window.TWMarketsChart = {compact};

  TW.candles = function (el, bars, opts) {
    opts = Object.assign({volume: false, style: 'candles', format: v => v.toFixed(2)}, opts);
    const chart = new Chart(el, new BarModel(bars, opts.style), opts);
    const h = {
      el, chart,
      setData(next, more) { bars = next; Object.assign(opts, more); chart.setModel(new BarModel(bars, opts.style)); },
      setOptions(more) { h.setData(bars, more); },
      /** Merge a live tick {t,c,(o,h,l,v)} into the last bar, or start a new one. `seconds` = bar size. */
      append(tick, seconds) {
        const t = Math.floor(tick.t / 1000 / seconds) * seconds * 1000, last = bars[bars.length - 1];
        if (last && t < last.t) return;
        if (last && t === last.t) {
          last.c = tick.c; last.h = Math.max(last.h, tick.h ?? tick.c, tick.c); last.l = Math.min(last.l, tick.l ?? tick.c, tick.c);
          if (tick.v != null && seconds < 86400) last.v = tick.v;
        } else {
          const o = tick.o ?? (last ? last.c : tick.c);
          bars.push({t, o, h: Math.max(o, tick.h ?? tick.c, tick.c), l: Math.min(o, tick.l ?? tick.c, tick.c), c: tick.c, v: tick.v ?? null});
        }
        h.setData(bars);
      },
      resetView: () => chart.resetView(), destroy: () => chart.destroy(),
    };
    return h;
  };

  TW.line = function (el, series, opts) {
    opts = opts || {};
    const chart = new Chart(el, new LineModel(series, opts), opts);
    return {el, chart, setData(next) { chart.setModel(new LineModel(next, opts)); },
            resetView: () => chart.resetView(), destroy: () => chart.destroy()};
  };
})();
