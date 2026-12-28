/* Compare screen. TWScreens.compare.mount(el) / .unmount() */
(function () {
  'use strict';
  const COLORS = ['#008080', '#C00000', '#000080', '#800080', '#B07800', '#808080'];
  const METRICS = {laden_bbl: 'Laden bbl at sea', floating_storage: 'Floating storage', loadings: 'Loadings per day',
                   laden_speed: 'Average laden speed', aircraft: 'Aircraft count', signal: 'Signal value'};
  const MODES = {move: 'Oil move', tags: 'My tags', days: 'Day vs day'};
  let ask = 'laden_bbl', S = null;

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
  const pct = (v, d = 1) => v == null ? '–' : `${v > 0 ? '+' : ''}${v.toFixed(d)}%`;
  const num = v => v == null ? '–' : TWMarketsChart.compact(v);
  const clock = m => `${String(Math.floor(m / 60)).padStart(2, '0')}:${String(m % 60).padStart(2, '0')}`;
  const tone = v => v == null || Math.abs(v) < 0.005 ? '' : v > 0 ? 'up' : 'down';
  const button = (text, on, click) => h('button', {type: 'button', class: `tw-mc-btn${on ? ' on' : ''}`, 'aria-pressed': String(!!on), onclick: click}, text);

  function mount(root) {
    unmount();
    const s = S = {root, mode: 'move', metric: ask, days: 60, rule: 'quantile', x: 2, list: [], picked: {move: null, tags: null}, dates: [], req: 0, charts: []};
    s.modes = h('div', {class: 'tw-mc-group', role: 'group', 'aria-label': 'Group days by'});
    s.metricBox = h('select', {class: 'tw-mc-field', onchange: e => { s.metric = e.target.value; load(); }},
      Object.entries(METRICS).map(([k, t]) => h('option', {value: k}, t)));
    s.daysBox = h('select', {class: 'tw-mc-field', onchange: e => { s.days = +e.target.value; reload(); }},
      [30, 60, 90, 180, 365].map(n => h('option', {value: n, selected: n === s.days}, `${n} days`)));
    s.xBox = h('input', {class: 'tw-mc-field narrow', type: 'number', min: 0.5, max: 20, step: 0.5, value: 2, 'aria-label': 'Big move threshold in percent',
      onchange: e => { if (e.target.value > 0) { s.x = +e.target.value; reload(); } }});
    s.ruleBox = h('label', {}, 'Rule ', h('select', {class: 'tw-mc-field', onchange: e => { s.rule = e.target.value; s.picked.move = null; reload(); }},
      h('option', {value: 'quantile'}, 'Up / normal / down fifths'), h('option', {value: 'threshold'}, 'Move bigger than %')), s.xBox);
    s.chips = h('div', {class: 'tw-mc-chips'});
    s.title = h('h2', {class: 'tw-mc-h'});
    s.plot = h('div', {class: 'tw-mc-plot'});
    s.legend = h('div', {class: 'tw-mc-legend'});
    s.extra = h('div');
    s.stats = h('div', {class: 'tw-mc-scroll-x'});
    s.error = h('div', {class: 'tw-mc-error', role: 'alert'});
    s.rows = h('tbody');
    s.tagDate = h('input', {type: 'date', class: 'tw-mc-field', 'aria-label': 'Day to tag', value: new Date().toISOString().slice(0, 10),
      onchange: () => { s.dated = true; fillTag(); }});
    s.tagText = h('input', {type: 'text', class: 'tw-mc-field', maxlength: 40, placeholder: 'bad day, OPEC meeting…', 'aria-label': 'Tag', list: 'tw-mc-tags', autocomplete: 'off'});
    s.tagList = h('datalist', {id: 'tw-mc-tags'});
    root.replaceChildren(h('section', {class: 'tw-mc', 'aria-label': 'Compare'},
      h('div', {class: 'tw-mc-tools'}, 'Group by', s.modes, h('label', {}, 'Metric ', s.metricBox), h('label', {}, 'Look back ', s.daysBox), s.ruleBox),
      s.error,
      h('div', {class: 'tw-mc-body compare'},
        h('div', {class: 'tw-mc-main'}, s.chips, s.title, s.plot, s.legend, s.extra, s.stats),
        h('div', {class: 'tw-mc-side'},
          h('form', {class: 'tw-mc-add', onsubmit: e => { e.preventDefault(); tag(s.tagText.value); }}, s.tagDate, s.tagText, s.tagList,
            h('button', {class: 'tw-mc-btn'}, 'Save tag'), h('button', {type: 'button', class: 'tw-mc-btn', onclick: () => tag('')}, 'Clear tag')),
          h('div', {class: 'tw-mc-scroll'}, h('table', {class: 'tw-mc-table'},
            h('thead', {}, h('tr', {}, h('th', {}, 'Day (UTC)'), h('th', {class: 'num'}, 'WTI'), h('th', {}, 'Group'))), s.rows))))));
    return reload();
  }
  function drop() { S.charts.forEach(c => c.destroy()); S.charts = []; }
  function unmount() { if (S) { drop(); S.root.replaceChildren(); S = null; } }

  async function tag(text) {
    const s = S;
    try {
      const saved = await api('/api/compare/tag', {date: s.tagDate.value, tag: text});
      if (S !== s) return;
      s.tagText.value = saved.tag;
      s.picked.tags = null;
      await reload();
    } catch (e) { if (S === s) s.error.textContent = e.message; }
  }
  function fillTag() { const d = S.list.find(x => x.date === S.tagDate.value); S.tagText.value = d && d.tag || ''; }

  async function reload() {
    const s = S;
    try {
      const list = await api(`/api/compare/days?days=${s.days}&rule=${s.rule}&x=${s.x}`);
      if (S !== s) return;
      s.list = list;
      // default to the latest FINISHED day: the cohort view leaves today out until it ends, so tagging it draws nothing
      if (!s.dated && list.length) { s.tagDate.value = (list.find(x => !x.partial) || list[0]).date; fillTag(); }
    } catch (e) { if (S === s) s.error.textContent = `Could not load the days. ${e.message}`; return; }
    s.dates = s.dates.filter(d => s.list.some(x => x.date === d));
    if (s.dates.length < 2) {  // start with something worth seeing: the best and the worst oil day
      const traded = s.list.filter(d => d.return_pct != null && Object.values(d.metrics).some(v => v != null)).sort((a, b) => a.return_pct - b.return_pct);
      if (traded.length > 1) s.dates = [traded[traded.length - 1].date, traded[0].date];
    }
    s.tagList.replaceChildren(...[...new Set(s.list.map(d => d.tag).filter(Boolean))].map(t => h('option', {value: t})));
    await load();
  }

  function groups() {
    const names = new Set(S.list.map(d => S.mode === 'move' ? d.auto : d.tag || 'untagged').filter(Boolean));
    const order = ['normal', 'untagged', 'down day', 'up day', 'big move'];
    return [...names].sort((a, b) => (order.indexOf(a) + 1 || 99) - (order.indexOf(b) + 1 || 99) || a.localeCompare(b));
  }
  function frame() {
    const s = S;
    s.modes.replaceChildren(...Object.entries(MODES).map(([k, t]) => button(t, s.mode === k, () => { s.mode = k; load(); })));
    s.ruleBox.hidden = s.mode !== 'move'; s.xBox.hidden = s.rule !== 'threshold';
    s.rows.replaceChildren(...s.list.map(d => {
      const on = s.mode === 'days' && s.dates.includes(d.date);
      const label = s.mode === 'tags' ? d.tag || '–' : [d.auto, d.tag && `★ ${d.tag}`].filter(Boolean).join(' ') || '–';
      return h('tr', {class: on ? 'sel' : null, onclick: () => pickDay(d.date)},
        h('td', {}, h('button', {type: 'button', class: 'tw-mc-link', 'aria-pressed': s.mode === 'days' ? String(on) : null}, d.date)),
        h('td', {class: `num ${tone(d.return_pct)}`}, pct(d.return_pct)), h('td', {}, d.partial ? `${label} (so far)` : label));
    }));
  }
  function pickDay(date) {
    const s = S;
    s.dated = true; s.tagDate.value = date; fillTag();
    if (s.mode !== 'days') return;
    if (s.dates.includes(date)) { if (s.dates.length > 2) s.dates = s.dates.filter(d => d !== date); }
    else s.dates = [...s.dates.slice(-5), date];
    load();
  }

  async function load() {
    const s = S, id = ++s.req;
    frame();
    let url;
    if (s.mode === 'days') {
      s.chips.replaceChildren(h('span', {}, 'Click days in the list to add or remove them (2 to 6).'));
      if (s.dates.length < 2) return blank('PICK TWO DAYS TO COMPARE');
      url = `/api/compare?mode=days&metric=${s.metric}&dates=${s.dates.join(',')}`;
    } else {
      const all = groups();
      let on = (s.picked[s.mode] || all.slice(0, s.mode === 'move' ? 2 : 6)).filter(g => all.includes(g));
      if (!on.length) on = all.slice(0, 2);
      s.chips.replaceChildren('Show ', ...all.map(g => h('label', {class: 'tw-mc-check'}, h('input', {type: 'checkbox', checked: on.includes(g), onchange: e => {
        const next = e.target.checked ? all.filter(x => on.includes(x) || x === g) : on.filter(x => x !== g);
        if (!next.length) { e.target.checked = true; return; }
        s.picked[s.mode] = next; load();
      }}), g)));
      if (s.mode === 'tags' && all.length < 2) s.chips.append(h('span', {}, 'Tag a few days on the right to compare them with the rest.'));
      if (!all.length) return blank('NO DAYS STORED YET');
      const p = new URLSearchParams({metric: s.metric, group: s.mode, cohorts: on.slice(0, 6).join(','), days: s.days, rule: s.rule, x: s.x});
      url = `/api/compare?${p}`;
    }
    try {
      const data = await api(url);
      if (S !== s || id !== s.req) return;
      s.error.textContent = '';
      s.mode === 'days' ? showDays(data) : showCohorts(data);
    } catch (e) { if (S === s && id === s.req) s.error.textContent = `Could not compare. ${e.message}`; }
  }
  const AXIS = {interactive: true, xDomain: [0, 1440], xStep: 60, xFormat: clock};
  function draw(el, series, more) { S.charts.push(TWMarketsChart.line(el, series, Object.assign({emptyText: 'NO DATA FOR THIS METRIC YET'}, AXIS, more))); }
  function blank(text) {
    drop(); S.title.textContent = METRICS[S.metric]; S.legend.replaceChildren(); S.extra.replaceChildren(); S.stats.replaceChildren();
    draw(S.plot, [], {emptyText: text});
  }
  const key = (color, text) => { const i = h('i'); i.style.background = color; return h('span', {class: 'tw-mc-key'}, i, text); };
  const unit = d => d.unit ? ` (${d.unit})` : '';
  const grid = (head, rows) => h('table', {class: 'tw-mc-table'}, h('thead', {}, h('tr', {}, head.map((t, i) => h('th', {class: i ? 'num' : null}, t)))), h('tbody', {}, rows));

  function showCohorts(d) {
    drop();
    S.extra.replaceChildren();
    S.title.textContent = `${d.label}${unit(d)} by hour of day, last ${d.days} days`;
    // An hour seen on only a few of the days would make the line jump, so leave it out.
    const solid = c => c.profile.filter(p => p[4] >= Math.min(c.n, Math.max(2, c.n / 2)));
    const thin = d.cohorts.some(c => solid(c).length < c.profile.length);
    draw(S.plot, d.cohorts.map((c, i) => ({name: c.name, color: COLORS[i], points: solid(c).map(p => [p[0], p[1]]), band: solid(c).map(p => [p[0], p[2], p[3]])})));
    const hours = Math.max(0, ...d.cohorts.map(c => solid(c).length));
    if (hours && hours <= 2) S.extra.replaceChildren(h('p', {class: 'tw-mc-note'}, `Only ${hours === 1 ? 'one hour' : `${hours} hours`} of the day has readings on enough days (the fleet statistics are daily snapshots), so the chart shows a point per day-hour instead of a line.`));
    S.legend.replaceChildren(...d.cohorts.map((c, i) => key(COLORS[i], `${c.name} (n=${c.n})`)), h('span', {class: 'hint'}, `Line = average, shading = lowest to highest day · hours in UTC${thin ? ' · hours with too few days are hidden' : ''}${d.excluded_today ? ' · today is left out until it ends' : ''}`));
    const rows = d.cohorts.map(c => h('tr', {}, h('td', {}, c.name), [c.n, num(c.mean), num(c.median), num(c.std)].map(v => h('td', {class: 'num'}, String(v))),
      h('td', {class: 'num'}, d.change_unit ? pct(c.change_7d) : c.change_7d == null ? '–' : `${c.change_7d > 0 ? '+' : ''}${num(c.change_7d)}`)));
    S.stats.replaceChildren(grid(['Group', 'Days', 'Mean', 'Median', 'Std dev', d.change_unit ? '% change from 7 days before' : 'Change from 7 days before'], rows),
      ...d.tests.map(t => h('p', {class: 'tw-mc-note'}, h('b', {}, `${t.b} vs ${t.a}: ${t.diff > 0 ? '+' : ''}${num(t.diff)}${t.diff_pct == null ? '' : ` (${pct(t.diff_pct)})`}${t.p == null ? '' : `, p ${t.p < 0.001 ? '< 0.001' : '= ' + t.p.toFixed(3)}`}. `), t.text)),
      d.tests.length ? h('p', {class: 'tw-mc-note small'}, 'Neighbouring days look alike, so the p-value makes differences seem surer than they are. It says nothing about which came first, the fleet change or the oil move.') : '');
  }
  function showDays(d) {
    drop();
    const name = x => `${x.date}${x.partial ? ' (so far)' : ''}${x.tag ? ` ★ ${x.tag}` : ''}`;
    S.title.textContent = `${d.label}${unit(d)}, day vs day`;
    draw(S.plot, d.days.map((x, i) => ({name: name(x), color: COLORS[i], points: x.points})));
    S.legend.replaceChildren(...d.days.map((x, i) => key(COLORS[i], name(x))), h('span', {class: 'hint'}, 'Hours in UTC'));
    const ships = h('div', {class: 'tw-mc-plot short'});
    S.extra.replaceChildren(h('h2', {class: 'tw-mc-h'}, 'Vessels tracked'), ships);
    draw(ships, d.days.map((x, i) => ({name: name(x), color: COLORS[i], points: x.vessels})));
    S.stats.replaceChildren(grid(['Day', 'WTI', 'Mean', 'Vessels'], d.days.map(x => h('tr', {}, h('td', {}, name(x)),
      h('td', {class: `num ${tone(x.return_pct)}`}, pct(x.return_pct)), h('td', {class: 'num'}, num(x.mean)), h('td', {class: 'num'}, num(x.mean_vessels))))));
  }

  (window.TWScreens = window.TWScreens || {}).compare = {title: 'TANKER.WATCH / COMPARE', mount, unmount, onMessage() {},
    show(metric) { if (METRICS[metric]) ask = metric; if (S) { S.metric = S.metricBox.value = ask; return load(); } }};  // used by the Terminal
  if (window.TW && window.TW.registerScreen) {
    window.TW.registerScreen('compare', {init() {}, enter() { return mount(document.querySelector('#screen-compare .planned-body')); },
      leave() { unmount(); }, refresh() { if (S) return reload(); }, onWs() {}});
  }
})();
