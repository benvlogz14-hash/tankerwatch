/* Research findings: what the local simulations found. Shown as the Findings tab of the Simulation screen (simulation.js).
   Reads /api/research/summary and /api/research/runs. The engine's file shapes are not fixed, so every field is optional and
   may have any type; all file text goes in as text nodes. Returns and drawdowns are fractions (0.12 = 12%), as in the backtest. */
(function () {
  'use strict';
  const COMMAND = 'python -m tankerwatch.research sweep --grid default --runs 2000';
  const KINDS = {
    real: {name: 'Real past prices', note: 'Tested on prices that really happened.', color: '#000080', shape: 'square'},
    shuffled: {name: 'Reshuffled real prices', note: 'Pieces of real price history put in a new order. This exact path never happened.', color: '#006060', shape: 'diamond'},
    made: {name: 'Made-up prices', note: 'Prices invented by the simulator. Good for finding faults, not evidence about the oil market.', color: '#800080', shape: 'cross'},
    unknown: {name: 'Price source not stated', note: 'These runs do not say whether the prices were real. Treat them as made up.', color: '#4A4A4A', shape: 'ring'}
  };
  /* Known parts of knowledge.json: the first name present wins. Everything else is listed under "Other notes". */
  const SECTIONS = [
    {title: 'Settings that held up', keys: ['robust_regions', 'robust_parameter_regions', 'robust_params', 'robust_parameters', 'robust'], none: 'No settings have held up across runs yet.'},
    {title: 'How much each setting matters', keys: ['sensitivity', 'sensitivity_tables', 'sensitivities'], none: null},
    {title: 'What failed', keys: ['what_failed', 'failed', 'failures'], none: 'Nothing recorded as failed yet.'},
    {title: 'Open questions', keys: ['open_questions', 'questions'], none: 'No open questions recorded.'}
  ];
  const DATE_KEYS = ['date', 'dated', 'generated_at', 'updated_at', 'created_at', 'as_of', 'ts'];
  const COUNT_KEYS = ['run_count', 'runs', 'n_runs', 'total_runs', 'runs_total'];
  const CSS = `.tw-rs{color:#000;font:1rem/1.45 Tahoma,Verdana,"MS Sans Serif","Segoe UI",sans-serif;background:#F0F0F0;padding:10px;display:flex;flex-direction:column;gap:12px}
.tw-rs *{box-sizing:border-box;border-radius:0}.tw-rs [hidden]{display:none!important}
.tw-rs h3{font-size:1.07rem;margin:0 0 6px}.tw-rs h4{font-size:1rem;margin:8px 0 4px}.tw-rs p{margin:0 0 6px;max-width:75em}
.tw-rs .muted{color:#4A4A4A}.tw-rs .warn{background:#FFB000;border:1px solid #000;padding:8px 10px}.tw-rs .warn p:last-child{margin:0}
.tw-rs .err{background:#fff;border:2px solid #C00000;padding:8px 10px}
.tw-rs .facts{display:grid;grid-template-columns:repeat(auto-fit,minmax(14rem,1fr));gap:8px}
.tw-rs .fact{background:#C0C0C0;border:2px solid;border-color:#fff #808080 #808080 #fff;padding:8px 10px}.tw-rs .fact b{display:block;font:bold 1.45rem/1.3 "Courier New","Lucida Console",monospace;overflow-wrap:anywhere}
.tw-rs .box{background:#fff;border:2px solid;border-color:#808080 #fff #fff #808080;padding:10px;min-width:0;overflow-wrap:anywhere}
.tw-rs .learn{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,28rem),1fr));gap:10px}
.tw-rs ul{margin:0;padding-left:1.4em}.tw-rs li{margin:0 0 4px}
.tw-rs pre{margin:8px 0 0;white-space:pre-wrap;overflow-wrap:anywhere;font:1rem/1.45 "Courier New","Lucida Console",monospace;max-height:26rem;overflow:auto}
.tw-rs summary{cursor:pointer;font-weight:bold}.tw-rs summary:focus-visible,.tw-rs button:focus-visible,.tw-rs .scroll:focus-visible{outline:1px dotted #000;outline-offset:-3px}
.tw-rs code{font:bold 1rem/1.45 "Courier New","Lucida Console",monospace;user-select:all}
.tw-rs .cmd{display:block;background:#000;color:#33FF33;padding:8px 10px;margin:8px 0;overflow-wrap:anywhere}
.tw-rs .bar{display:flex;flex-wrap:wrap;gap:8px 12px;align-items:center}
.tw-rs select{font:inherit;color:#000;background:#fff;border:2px solid;border-color:#808080 #fff #fff #808080;padding:3px 5px;height:auto}
.tw-rs .scroll{overflow:auto;max-height:26rem;background:#fff;border:2px solid;border-color:#808080 #fff #fff #808080}
.tw-rs table{border-collapse:separate;border-spacing:0;width:100%;font-size:1rem}
.tw-rs th{position:sticky;top:0;z-index:1;background:#C0C0C0;border:1px solid;border-color:#fff #808080 #808080 #fff;padding:6px 8px;text-align:left;font-weight:bold;vertical-align:bottom}
.tw-rs th button{all:unset;cursor:pointer;font-weight:bold;box-sizing:border-box}
.tw-rs td{padding:8px;border-right:1px solid #C0C0C0;border-bottom:1px solid #C0C0C0;vertical-align:top}.tw-rs .kind td:first-child{min-width:11rem}
.tw-rs .n{text-align:right;white-space:nowrap;font-family:"Courier New","Lucida Console",monospace}
.tw-rs th.n{white-space:normal;font-family:inherit}
.tw-rs tbody tr:nth-child(even) td{background:#F7F7F7}
.tw-rs .kind{border:2px solid;padding:0;background:#F0F0F0}.tw-rs .kind>h3{color:#fff;margin:0;padding:5px 10px}
.tw-rs .kind>div{padding:10px}.tw-rs .split{display:grid;grid-template-columns:minmax(17rem,2fr) minmax(0,3fr);gap:10px;align-items:start}
.tw-rs .plot{height:22rem;background:#fff;border:2px solid;border-color:#808080 #fff #fff #808080}.tw-rs canvas{display:block}
@media(max-width:1100px){.tw-rs .split{grid-template-columns:minmax(0,1fr)}}`;

  let S = null;
  let limit = '200';
  const sorts = {};     // kind -> {key, dir}; kept while the app is open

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
  const isObj = v => v !== null && typeof v === 'object' && !Array.isArray(v);
  const obj = v => isObj(v) ? v : {};
  const num = v => typeof v === 'number' && Number.isFinite(v) ? v : typeof v === 'string' && v.trim() && Number.isFinite(+v) ? +v : null;
  const isEmpty = v => v == null || v === '' || (typeof v === 'object' && !Object.keys(v).length);
  const pick = (o, keys) => keys.find(k => !isEmpty(o[k]));
  const label = k => { const t = String(k).replace(/[_\s]+/g, ' ').trim(); return t.charAt(0).toUpperCase() + t.slice(1); };
  const pct = (v, sign) => v == null ? 'n/a' : `${sign && v > 0 ? '+' : ''}${(v * 100).toFixed(1)}%`;
  const plain = v => Number.isInteger(v) ? v.toLocaleString('en-US') : String(+v.toPrecision(4));
  function when(ts) {
    if (isEmpty(ts) || typeof ts === 'object') return null;
    const d = new Date(typeof ts === 'number' && ts < 1e12 ? ts * 1000 : ts);
    if (isNaN(d)) return String(ts);
    const iso = d.toISOString();
    return /^\d{4}-\d\d-\d\d$/.test(ts) ? ts : `${iso.slice(0, 10)} ${iso.slice(11, 16)} UTC`;
  }

  /* ---------- knowledge.json, whatever shape it has ---------- */
  const PCT_KEY = /(return|drawdown|excess|vs_uso|vs_benchmark|hit_rate|win_rate)(_|$)/i;
  function scalar(v, key) {
    if (v == null || v === '') return 'n/a';
    if (typeof v === 'boolean') return v ? 'yes' : 'no';
    if (typeof v !== 'number') return String(v);
    return PCT_KEY.test(key || '') && !Number.isInteger(v) && Math.abs(v) < 10 ? pct(v) : plain(v);
  }
  /** One-line text for a value inside a table cell or a params list. */
  function inline(v, key, depth) {
    if (typeof v !== 'object' || v === null) return scalar(v, key);
    if ((depth || 0) > 3) return '...';
    if (Array.isArray(v)) {
      if (v.length === 2 && v.every(x => typeof x === 'number')) return `${scalar(v[0], key)} to ${scalar(v[1], key)}`;
      return v.slice(0, 20).map(x => inline(x, key, (depth || 0) + 1)).join(', ') + (v.length > 20 ? `, and ${v.length - 20} more` : '');
    }
    return Object.entries(v).slice(0, 20).map(([k, x]) => `${label(k)}: ${inline(x, k, (depth || 0) + 1)}`).join('; ');
  }
  const MAX_ITEMS = 100;
  const more = n => n > MAX_ITEMS ? h('p', {class: 'muted'}, `${n - MAX_ITEMS} more not shown.`) : null;
  function table(rows, first) {
    const cols = [...new Set(rows.slice(0, MAX_ITEMS).flatMap(r => Object.keys(r.data)))].slice(0, 12);
    const numeric = c => rows.every(r => r.data[c] == null || typeof r.data[c] === 'number');
    return h('div', {}, h('div', {class: 'scroll', tabindex: 0}, h('table', {},
      h('thead', {}, h('tr', {}, first ? h('th', {}, 'Name') : null, cols.map(c => h('th', {class: numeric(c) ? 'n' : null}, label(c))))),
      h('tbody', {}, rows.slice(0, MAX_ITEMS).map(r => h('tr', {}, first ? h('td', {}, label(r.name)) : null,
        cols.map(c => h('td', {class: numeric(c) ? 'n' : null}, c in r.data ? inline(r.data[c], c) : ''))))))), more(rows.length));
  }
  function view(v, key, depth = 0) {
    if (isEmpty(v)) return h('p', {class: 'muted'}, 'Nothing recorded.');
    if (typeof v !== 'object') return h('p', {}, scalar(v, key));
    if (depth > 3) return h('p', {}, inline(v, key, 1));
    if (Array.isArray(v)) {
      if (v.every(isObj)) return table(v.map(data => ({data})));
      return h('div', {}, h('ul', {}, v.slice(0, MAX_ITEMS).map(x => h('li', {}, inline(x, key)))), more(v.length));
    }
    const all = Object.entries(v);
    if (all.length > 1 && all.every(([, x]) => isObj(x) && Object.values(x).every(y => typeof y !== 'object' || y === null))) return table(all.map(([name, data]) => ({name, data})), true);
    const small = all.filter(([, x]) => typeof x !== 'object' || x === null);
    const big = all.filter(([, x]) => typeof x === 'object' && x !== null);
    return h('div', {},
      small.length ? h('ul', {}, small.slice(0, MAX_ITEMS).map(([k, x]) => h('li', {}, h('b', {}, `${label(k)}: `), scalar(x, k)))) : null, more(small.length),
      big.slice(0, MAX_ITEMS).map(([k, x]) => [h('h4', {}, label(k)), view(x, k, depth + 1)]).flat());
  }

  /* The shape tankerwatch.research writes (version 1), in plain words. */
  const SET = {weights_profile: 'Signal mix', lookback_days: 'Days looked back', entry_threshold: 'Buy above score', exit_threshold: 'Sell below score', hold_min_days: 'Shortest hold (days)', max_gross_pct: 'Most of account used', sizing: 'Trade size'};
  const setName = k => SET[k] || label(k);
  const setVal = (k, v) => k === 'max_gross_pct' && num(v) != null ? `${Math.round(num(v) * 100)}%` : String(v).replace(/_/g, ' ');
  const settings = p => Object.entries(obj(p)).filter(([k, v]) => typeof v !== 'object').map(([k, v]) => `${setName(k)}: ${setVal(k, v)}`).join(', ');
  const KIND = {sim: 'Made-up prices', stress: 'Made-up prices with a shock', bootstrap: 'Reshuffled real prices'};
  const box = (title, ...kids) => h('div', {class: 'box'}, h('h3', {}, title), kids.flat(3));
  const grid = (heads, rows) => h('div', {style: 'overflow-x:auto'}, h('table', {}, h('thead', {}, h('tr', {}, heads.map((t, i) => h('th', {class: i && t !== 'Values tried' ? 'n' : null, scope: 'col'}, t)))),
    h('tbody', {}, rows.map(r => h('tr', {}, r.map((t, i) => h('td', {class: i && typeof t === 'string' ? 'n' : null}, t)))))));
  function engineView(k) {
    const o = obj(k.overall), c = obj(k.counts), f = obj(k.failures), seeds = num(c.sim_seeds), kinds = Object.entries(obj(obj(k.scenarios).by_kind));
    const pts = Array.isArray(obj(k.robust_regions).points) ? k.robust_regions.points : [], sens = Object.entries(obj(obj(k.sensitivity).by_param));
    const list = a => (Array.isArray(a) ? a : []).filter(x => typeof x === 'string');
    const early = (seeds != null && seeds < 3) || !c.by_kind || !c.by_kind.bootstrap;
    return [
      box('In short', h('p', {}, `The typical run ended ${pct(num(o.median_vs_benchmark), true)} against just holding USO, and ${pct(num(o.share_beating_benchmark))} of ${plain(num(o.n) || 0)} runs beat holding. The typical worst drop was ${pct(num(o.median_max_drawdown))}.`),
        early ? h('p', {}, h('b', {}, 'Too early to trust. '), [seeds != null && seeds < 3 ? `Only ${seeds} different made-up fleet${seeds === 1 ? '' : 's'} tried so far.` : '', !obj(c.by_kind).bootstrap ? 'Nothing has been tested on real prices yet.' : ''].filter(Boolean).join(' ')) : null,
        kinds.length ? grid(['Prices', 'Runs', 'Against holding USO', 'Runs that beat it', 'Worst drop'], kinds.map(([n, v]) => [KIND[n] || label(n), plain(num(v.n) || 0), pct(num(v.median_vs_benchmark), true), pct(num(v.share_beating_benchmark)), pct(num(v.median_max_drawdown))])) : null),
      h('div', {class: 'learn'},
        box('Settings that held up', pts.length ? pts.slice(0, 5).map(p => h('div', {style: 'margin-bottom:10px'}, h('p', {}, settings(p.params)),
          h('p', {class: 'muted'}, `Against holding USO: typical ${pct(num(p.median_vs_benchmark), true)}, worst ${pct(num(p.min_vs_benchmark), true)}, over ${plain(num(p.n_scenarios) || 0)} scenarios.`))) : h('p', {class: 'muted'}, 'No settings have held up across runs yet.'),
          pts.length ? h('p', {}, 'These were chosen from the same runs that score them, so the numbers are flattering.') : null),
        box('What failed', h('ul', {}, h('li', {}, num(f.rule_violation_runs) ? `${plain(f.rule_violation_runs)} runs broke a trading rule.` : 'No run broke a trading rule.'),
          list(f.losing_kinds).map(n => h('li', {}, `${KIND[n] || label(n)}: the typical run lost to just holding USO.`)),
          (Array.isArray(f.worst_runs) ? f.worst_runs : []).slice(0, 3).map(r => h('li', {}, `${pct(num(obj(r).vs_benchmark), true)} against holding USO with ${settings(obj(r).params)}.`)),
          list(obj(k.last_sweep).notes).map(t => h('li', {}, `Last sweep: ${t}`))))),
      sens.length ? box('How much each setting matters', h('p', {class: 'muted'}, 'Typical result against holding USO for each value tried. A big gap means the choice matters, or that luck does.'),
        grid(['Setting', 'Gap', 'Values tried'], sens.sort((a, b) => (num(b[1].spread) || 0) - (num(a[1].spread) || 0)).map(([n, v]) => [setName(n), pct(num(v.spread)),
          h('span', {}, (Array.isArray(v.rows) ? v.rows : []).map(r => `${setVal(n, r.value)}: ${pct(num(r.median_vs_benchmark), true)}`).join(',  '))]))) : null,
      list(k.open_questions).length ? box('Open questions', h('ul', {}, list(k.open_questions).map(t => h('li', {}, t)))) : null
    ];
  }

  function renderKnowledge(s, d) {
    const k = isObj(d.knowledge) ? d.knowledge : isEmpty(d.knowledge) ? {} : {notes: d.knowledge};
    const used = new Set();
    const date = DATE_KEYS.find(x => !isEmpty(k[x]) && typeof k[x] !== 'object'); if (date) used.add(date);
    const count = COUNT_KEYS.find(x => typeof k[x] === 'number'); if (count) used.add(count);
    const has = !isEmpty(d.knowledge);
    s.written.textContent = (has && (when(k[date]) || when(d.knowledge_updated))) || 'Not yet';
    s.writtenNote.textContent = count ? `Findings written, from ${plain(k[count])} runs` : 'Findings written';
    const out = [];
    if (d.knowledge_error) out.push(h('div', {class: 'err'}, d.knowledge_error));
    if (has && k.version === 1 && isObj(k.overall)) {
      s.writtenNote.textContent = `Findings written, from ${plain(num(obj(k.counts).runs) || 0)} runs`;
      out.push(...engineView(k).filter(Boolean));
    } else if (has) {
      const boxes = SECTIONS.map(sec => {
        const key = pick(k, sec.keys) || sec.keys.find(x => x in k);
        if (key) used.add(key);
        if (isEmpty(k[key]) && !sec.none) return null;
        return h('div', {class: 'box'}, h('h3', {}, sec.title), isEmpty(k[key]) ? h('p', {class: 'muted'}, sec.none) : view(k[key], key));
      });
      out.push(h('div', {class: 'learn'}, boxes.filter(Boolean)));
      const rest = Object.fromEntries(Object.entries(k).filter(([x, v]) => !used.has(x) && !isEmpty(v)));
      if (Object.keys(rest).length) out.push(h('div', {class: 'box'}, h('h3', {}, 'Other notes'), view(rest)));
    } else if (!d.knowledge_error) {
      out.push(h('div', {class: 'box'}, h('p', {}, 'No findings have been written yet. This command turns the runs into findings:'), h('code', {class: 'cmd'}, 'python -m tankerwatch.research report')));
    }
    if ((d.brief || '').trim()) out.push(h('details', {class: 'box', open: !has}, h('summary', {}, 'Short brief (BRIEF.md)'), h('pre', {tabindex: 0}, d.brief)));
    s.know.replaceChildren(...out);
  }

  /* ---------- runs ---------- */
  const firstNum = (o, keys) => { for (const k of keys) { const v = num(o[k]); if (v != null) return v; } return null; };
  function kindOf(r) {
    const w = obj(r.data_window), sc = obj(r.scenario);
    for (const o of [r, w, sc]) {
      for (const k of ['simulated', 'is_simulated', 'synthetic', 'simulated_prices']) if (typeof o[k] === 'boolean') return o[k] ? 'made' : 'real';
      for (const k of ['real', 'is_real', 'real_prices']) if (typeof o[k] === 'boolean') return o[k] ? 'real' : 'made';
      for (const k of ['price_kind', 'price_source', 'price_data', 'prices', 'data_kind', 'data_source', 'source', 'kind', 'scenario_set', 'scenario_kind', 'scenario', 'data_window', 'name']) {
        if (typeof o[k] !== 'string') continue;
        if (/bootstrap|resampl|shuffl/i.test(o[k])) return 'shuffled';
        if (/^stress|simul|synth|made|fake|invent|seeded|(^|[^a-z])sim([^a-z]|$)/i.test(o[k])) return 'made';
        if (/(^|[^a-z])(real|actual)([^a-z]|$)|histor|yahoo/i.test(o[k])) return 'real';
      }
    }
    return 'unknown';
  }
  function flat(o, prefix, out, depth) {
    for (const [k, v] of Object.entries(o)) {
      if (isObj(v) && depth < 3) flat(v, `${prefix}${k}.`, out, depth + 1);
      else out.set(prefix + k, inline(v, k));
    }
    return out;
  }
  function normal(r) {
    const m = {...r, ...obj(r.metrics)};
    const ret = firstNum(m, ['total_return', 'return', 'ret', 'total_return_pct', 'return_pct']);
    let dd = firstNum(m, ['max_drawdown', 'max_dd', 'mdd', 'drawdown', 'max_drawdown_pct']);
    if (dd != null) dd = Math.abs(dd);
    let vs = firstNum(m, ['vs_uso', 'excess_return', 'vs_benchmark', 'excess', 'alpha']);
    const nested = m.benchmark ?? m.uso ?? m.buy_and_hold;
    const hold = firstNum(m, ['benchmark_return', 'uso_return', 'buy_hold_return', 'buy_and_hold_return', 'hold_return']) ?? (isObj(nested) ? firstNum(nested, ['total_return', 'return']) : num(nested));
    if (vs == null && ret != null && hold != null) vs = ret - hold;
    const ts = ['ts', 'finished_at', 'run_at', 'created_at', 'time', 'timestamp'].map(k => r[k]).find(v => !isEmpty(v));
    const p = isObj(r.params) ? r.params : isObj(r.parameters) ? r.parameters : null;
    const shown = p && 'weights_profile' in p ? {...p, weights: null} : p;      // the profile's name stands for its weights
    if (shown !== p) delete shown.weights;
    const params = p ? flat(shown, '', new Map(), 0) : new Map(isEmpty(r.params) ? [] : [['params', inline(r.params)]]);
    const seed = r.seed ?? (p ? p.seed : null);
    return {kind: kindOf(r), ret, dd, vs, sharpe: firstNum(m, ['sharpe', 'sharpe_ratio']), seed: isEmpty(seed) ? null : typeof seed === 'object' ? inline(seed) : String(seed), params, stated: !!p, when: when(ts)};
  }
  const COLS = [
    {key: 'params', name: 'Settings', text: r => r.text},
    {key: 'seed', name: 'Seed', n: 1, text: r => r.seed ?? 'n/a'},
    {key: 'ret', name: 'Return', n: 1, text: r => pct(r.ret, true)},
    {key: 'dd', name: 'Max drawdown', n: 1, text: r => pct(r.dd)},
    {key: 'sharpe', name: 'Sharpe', n: 1, text: r => r.sharpe == null ? 'n/a' : r.sharpe.toFixed(2)},
    {key: 'vs', name: 'Versus holding USO', n: 1, text: r => pct(r.vs, true)}
  ];
  const sortVal = (r, key) => key === 'params' ? r.text : key === 'seed' ? num(r.seed) ?? r.seed : r[key];
  function sorted(rows, {key, dir}) {
    if (!key) return rows;     // newest first, as delivered
    return [...rows].sort((a, b) => {
      const x = sortVal(a, key), y = sortVal(b, key);
      if (x == null || y == null) return (x == null) - (y == null);   // missing values last either way
      return dir * (typeof x === 'number' && typeof y === 'number' ? x - y : String(x).localeCompare(String(y), 'en', {numeric: true}));
    });
  }
  const middle = a => { if (!a.length) return null; const b = [...a].sort((x, y) => x - y), i = b.length >> 1; return b.length % 2 ? b[i] : (b[i - 1] + b[i]) / 2; };

  function runTable(kind, rows) {
    const sort = sorts[kind] || (sorts[kind] = {key: null, dir: -1});
    const body = h('tbody');
    const heads = COLS.map(c => {
      const arrow = h('span', {'aria-hidden': 'true'});
      const th = h('th', {class: c.n ? 'n' : null, scope: 'col'}, h('button', {type: 'button', onclick: () => {
        if (sort.key === c.key) sort.dir = -sort.dir; else { sort.key = c.key; sort.dir = c.key === 'params' ? 1 : -1; }
        fill();
      }}, c.name, arrow));
      return {c, th, arrow};
    });
    function fill() {
      for (const {c, th, arrow} of heads) {
        const on = sort.key === c.key;
        arrow.textContent = on ? (sort.dir > 0 ? ' ▲' : ' ▼') : '';
        if (on) th.setAttribute('aria-sort', sort.dir > 0 ? 'ascending' : 'descending'); else th.removeAttribute('aria-sort');
      }
      body.replaceChildren(...sorted(rows, sort).map(r => h('tr', {title: r.when ? `Run ${r.when}` : null}, COLS.map(c => h('td', {class: c.n ? 'n' : null}, c.text(r))))));
    }
    fill();
    return h('div', {class: 'scroll', tabindex: 0, 'data-kind': kind, 'aria-label': `Runs on ${KINDS[kind].name.toLowerCase()}`}, h('table', {}, h('thead', {}, h('tr', {}, heads.map(x => x.th))), body));
  }

  /* ---------- scatter ---------- */
  function ticks(lo, hi, n) {
    const raw = (hi - lo) / n, p = 10 ** Math.floor(Math.log10(raw)), step = [1, 2, 5, 10].find(m => m * p >= raw * 0.999) * p;
    const out = [];
    for (let i = Math.ceil(lo / step - 1e-9); i * step <= hi + step * 1e-9; i++) out.push(i * step);
    return {out, digits: Math.max(0, -Math.floor(Math.log10(step * 100) + 1e-9))};
  }
  function mark(g, shape, x, y, r) {
    if (shape === 'square') g.fillRect(x - r, y - r, 2 * r, 2 * r);
    else {
      g.beginPath();
      if (shape === 'diamond') { g.moveTo(x, y - r - 1); g.lineTo(x + r + 1, y); g.lineTo(x, y + r + 1); g.lineTo(x - r - 1, y); g.closePath(); g.fill(); }
      else if (shape === 'cross') { g.moveTo(x - r, y - r); g.lineTo(x + r, y + r); g.moveTo(x + r, y - r); g.lineTo(x - r, y + r); g.stroke(); }
      else { g.strokeRect(x - r, y - r, 2 * r, 2 * r); }
    }
  }
  /** One axis range for every panel, so the panels can be compared by eye. */
  function scatter(kind, rows, range) {
    const pts = rows.filter(r => r.ret != null && r.dd != null);
    const canvas = h('canvas', {role: 'img', 'aria-label': `Return against max drawdown, ${pts.length} runs on ${KINDS[kind].name.toLowerCase()}. The table lists the same runs.`});
    const host = h('div', {class: 'plot'}, canvas);
    const idle = pts.length ? 'Each mark is one run. Point at one to read it.' : 'No run here has both a return and a drawdown.';
    const read = h('div', {class: 'muted'}, idle);
    let placed = [];
    function draw() {
      const w = host.clientWidth, ht = host.clientHeight;
      if (!w || !ht) return;
      const dpr = window.devicePixelRatio || 1, rem = parseFloat(getComputedStyle(document.documentElement).fontSize) || 13.5;
      canvas.width = Math.round(w * dpr); canvas.height = Math.round(ht * dpr);
      canvas.style.width = `${w}px`; canvas.style.height = `${ht}px`;
      const g = canvas.getContext('2d');
      g.setTransform(dpr, 0, 0, dpr, 0, 0);
      g.fillStyle = '#fff'; g.fillRect(0, 0, w, ht);
      g.font = `${rem}px "Courier New","Lucida Console",monospace`;
      const ty = ticks(range.y0, range.y1, 6), tx = ticks(0, range.x1, 4);
      const fmt = (v, t) => `${(v * 100).toFixed(t.digits)}%`.replace(/^-(0(\.0+)?%)$/, '$1');
      const L = Math.ceil(Math.max(...ty.out.map(v => g.measureText(fmt(v, ty)).width))) + 12, B = ht - rem * 3.2, T = rem * 1.9, R = w - rem * 1.6;
      const X = v => L + v / range.x1 * (R - L), Y = v => B - (v - range.y0) / (range.y1 - range.y0) * (B - T);
      g.lineWidth = 1; g.textBaseline = 'middle';
      for (const v of ty.out) {
        const y = Math.round(Y(v)) + 0.5, zero = Math.abs(v) < 1e-12;
        g.strokeStyle = zero ? '#000' : '#C0C0C0'; g.setLineDash(zero ? [] : [1, 3]);
        g.beginPath(); g.moveTo(L, y); g.lineTo(R, y); g.stroke();
        g.fillStyle = '#000'; g.textAlign = 'right'; g.fillText(fmt(v, ty), L - 6, y);
      }
      for (const v of tx.out) {
        const x = Math.round(X(v)) + 0.5;
        g.strokeStyle = '#C0C0C0'; g.setLineDash([1, 3]); g.beginPath(); g.moveTo(x, T); g.lineTo(x, B); g.stroke();
        g.fillStyle = '#000'; g.textAlign = 'center'; g.fillText(fmt(v, tx), x, B + rem * 0.8);
      }
      g.setLineDash([]); g.strokeStyle = '#000';
      g.beginPath(); g.moveTo(L + 0.5, T); g.lineTo(L + 0.5, B + 0.5); g.lineTo(R, B + 0.5); g.stroke();
      g.textAlign = 'left'; g.fillText('Return', 8, rem * 0.9);
      g.textAlign = 'right'; g.fillText('Max drawdown (worst fall)', R, B + rem * 2.2);
      g.fillStyle = g.strokeStyle = KINDS[kind].color; g.lineWidth = 1.5;
      placed = pts.map(r => ({r, x: X(r.dd), y: Y(r.ret)}));
      for (const p of placed) mark(g, KINDS[kind].shape, p.x, p.y, 2.5);
      if (!pts.length) { g.fillStyle = '#4A4A4A'; g.textAlign = 'center'; g.fillText('NO DATA', (L + R) / 2, (T + B) / 2); }
    }
    canvas.addEventListener('mousemove', e => {
      const b = canvas.getBoundingClientRect(), x = e.clientX - b.left, y = e.clientY - b.top;
      let best = null, d = 200;
      for (const p of placed) { const q = (p.x - x) ** 2 + (p.y - y) ** 2; if (q < d) { d = q; best = p.r; } }
      read.textContent = best ? `Seed ${best.seed ?? 'n/a'}: return ${pct(best.ret, true)}, max drawdown ${pct(best.dd)}, versus USO ${pct(best.vs, true)}` : idle;
    });
    canvas.addEventListener('mouseleave', () => { read.textContent = idle; });
    const ro = new ResizeObserver(draw); ro.observe(host);
    return {el: h('div', {}, host, read), stop: () => ro.disconnect()};
  }

  function renderRuns(s, raw, total) {
    const top = {}; s.runs.querySelectorAll('.scroll[data-kind]').forEach(e => { top[e.dataset.kind] = e.scrollTop; });
    s.stops.forEach(f => f()); s.stops = [];
    const rows = raw.filter(isObj).map(normal);
    s.shown.textContent = rows.length < total ? `Latest ${plain(rows.length)} of ${plain(total)} runs. Sorting covers only the runs loaded here.` : `All ${plain(rows.length)} runs.`;
    const both = rows.filter(r => r.ret != null && r.dd != null);
    let y0 = Math.min(0, ...both.map(r => r.ret)), y1 = Math.max(0, ...both.map(r => r.ret));
    if (y1 - y0 < 0.001) { y0 -= 0.01; y1 += 0.01; }
    const pad = (y1 - y0) * 0.05, range = {y0: y0 - pad, y1: y1 + pad, x1: Math.max(0.001, ...both.map(r => r.dd)) * 1.05};
    s.runs.replaceChildren(...Object.keys(KINDS).map(kind => {
      const mine = rows.filter(r => r.kind === kind);
      if (!mine.length) return null;
      const K = KINDS[kind];
      // Settings that never change in these runs are said once, so the table shows only what differs.
      const told = mine.filter(r => r.stated);
      const same = told.length > 1 ? [...told[0].params].filter(([k, v]) => told.every(r => r.params.get(k) === v)) : [];
      const skip = new Set(same.map(([k]) => k));
      for (const r of mine) r.text = [...r.params].filter(([k]) => !skip.has(k)).map(([k, v]) => `${k.replace(/[_.]/g, ' ')} ${v}`).join(', ') || (r.stated && skip.size ? 'same as above' : 'n/a');
      const rets = mine.map(r => r.ret).filter(v => v != null), vs = mine.map(r => r.vs).filter(v => v != null);
      const facts = [`${plain(mine.length)} ${mine.length === 1 ? 'run' : 'runs'} loaded.`];
      if (rets.length) facts.push(`Typical (middle) return ${pct(middle(rets), true)}, best ${pct(Math.max(...rets), true)}, worst ${pct(Math.min(...rets), true)}.`);
      if (vs.length) facts.push(`${plain(vs.filter(v => v > 0).length)} of ${plain(vs.length)} did better than simply holding USO.`);
      const sc = scatter(kind, mine, range); s.stops.push(sc.stop);
      return h('section', {class: 'kind', style: `border-color:${K.color}`}, h('h3', {style: `background:${K.color}`}, K.name), h('div', {},
        h('p', {class: 'muted'}, K.note), h('p', {}, facts.join(' ')),
        same.length ? h('p', {class: 'muted'}, `The same in all of these runs: ${same.map(([k, v]) => `${k.replace(/[_.]/g, ' ')} ${v}`).join(', ')}.`) : null,
        h('div', {class: 'split'}, sc.el, runTable(kind, mine))));
    }).filter(Boolean));
    s.runs.querySelectorAll('.scroll[data-kind]').forEach(e => { e.scrollTop = top[e.dataset.kind] || 0; });
  }

  /* ---------- page ---------- */
  function mount(root) {
    unmount();
    if (!document.getElementById('tw-research-css')) document.head.append(h('style', {id: 'tw-research-css'}, CSS));
    const s = S = {root, req: 0, stops: []};
    s.err = h('div', {class: 'err', role: 'status', hidden: true});
    s.empty = h('div', {class: 'box', hidden: true}, h('h3', {}, 'No simulations have been run yet'),
      h('p', {}, 'Click Start under Research sweeps on the Live runs tab to test combinations of settings on this computer.'),
      h('p', {class: 'muted'}, 'From a terminal in the TankerWatch folder the same sweep is: ', h('code', {class: 'cmd'}, COMMAND)),
      h('p', {class: 'muted'}, 'It places no trades. This page fills in by itself as results arrive.'));
    s.count = h('b'); s.last = h('b'); s.written = h('b'); s.writtenNote = h('span');
    s.know = h('div', {style: 'display:flex;flex-direction:column;gap:10px'});
    s.limit = h('select', {onchange: () => { limit = s.limit.value; load(); }}, ['200', '500', '1000'].map(v => h('option', {value: v}, `latest ${plain(+v)}`)));
    s.limit.value = limit;
    s.shown = h('span', {class: 'muted'});
    s.runs = h('div', {style: 'display:flex;flex-direction:column;gap:12px'});
    s.full = h('div', {hidden: true, style: 'display:flex;flex-direction:column;gap:12px'},
      h('div', {class: 'facts'}, h('div', {class: 'fact'}, s.count, 'Simulations run'), h('div', {class: 'fact'}, s.last, 'Last run'), h('div', {class: 'fact'}, s.written, s.writtenNote)),
      h('h3', {style: 'margin:0'}, 'What was learned'), s.know,
      h('h3', {style: 'margin:0'}, 'The runs'), h('div', {class: 'bar'}, h('label', {}, 'Show ', s.limit), s.shown), s.runs);
    root.replaceChildren(h('div', {class: 'tw-rs'},
      h('div', {class: 'warn', role: 'note'}, h('p', {}, h('b', {}, 'These are simulations on past or made-up prices. They do not predict profit.')),
        h('p', {}, 'When thousands of runs are tried, the best one is partly luck. Trust settings that do well across many runs, not the single top result.'),
        h('p', {}, h('b', {}, 'USO here is not the real fund\'s price. '), 'It is worked out from the oil price, less 8.8% a year for the cost of swapping oil contracts every month. That is an average from 2006 to 2024: some years cost far more, and some paid the fund instead. Sitting in cash avoids that cost, so part of any lead over holding USO is built in. Older runs saved before this was added leave the cost out.')),
      s.err, s.empty, s.full));
    s.timer = setInterval(load, 30000);
    return load();
  }
  function unmount() { if (S) { clearInterval(S.timer); S.stops.forEach(f => f()); S.root.replaceChildren(); S = null; } }

  async function get(path) {
    const r = await fetch(path);
    if (!r.ok) throw new Error(`Request failed (${r.status})`);
    return r.json();
  }
  async function load() {
    const s = S;
    if (!s) return;
    const id = ++s.req;
    let d, runs;
    try { [d, {runs}] = await Promise.all([get('/api/research/summary'), get(`/api/research/runs?limit=${limit}`)]); }
    catch (e) { if (S === s && id === s.req) { s.err.hidden = false; s.err.textContent = `Could not load the research results. ${e.message}`; } return; }
    if (S !== s || id !== s.req) return;
    s.err.hidden = true; s.empty.hidden = !d.empty; s.full.hidden = d.empty;
    if (d.empty) { s.sigK = s.sigR = null; return; }
    s.count.textContent = plain(d.run_count); s.last.textContent = when(d.last_run) || 'Unknown';
    // Redraw only what changed, so a sweep in progress does not disturb what is being read.
    const sigK = JSON.stringify([d.knowledge, d.knowledge_error, d.knowledge_updated, d.brief]), sigR = JSON.stringify([runs, d.run_count]);
    if (sigK !== s.sigK) { s.sigK = sigK; renderKnowledge(s, d); }
    if (sigR !== s.sigR) { s.sigR = sigR; renderRuns(s, runs, d.run_count); }
  }

  (window.TWScreens = window.TWScreens || {}).research = {title: 'TANKER.WATCH / RESEARCH', mount, unmount, refresh: load};
})();
