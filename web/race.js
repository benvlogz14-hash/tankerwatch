/* The Race: five rules, one pot that just holds, pretend money, live prices. Reads GET /api/race and never trades. */
(function () {
  'use strict';
  const COLORS = { hold: '#000000', calm_down: '#C00000', calm_market: '#000080', new_high: '#008000', curve: '#B05000', week: '#800080' };
  const el = (t, a, ...k) => { const e = document.createElement(t); for (const [n, v] of Object.entries(a || {})) if (v != null) e.setAttribute(n, v); e.append(...k.flat().filter(x => x != null)); return e; };
  const money = v => (v < 0 ? '-$' : '$') + Math.abs(v).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const pct = v => Math.round(v * 100) + '%';
  let root = null, timer = 0;

  function chart(d) {
    const NS = 'http://www.w3.org/2000/svg', W = 900, H = 260, L = 70, all = d.pots.flatMap(p => p.line), lo = Math.min(...all), hi = Math.max(...all), pad = Math.max(2, (hi - lo) * 0.1);
    const x = i => L + (W - L - 10) * (d.days < 2 ? 0 : i / (d.days - 1)), y = v => 10 + (H - 40) * (1 - (v - lo + pad) / (hi - lo + 2 * pad));
    const s = (t, a, txt) => { const e = document.createElementNS(NS, t); for (const [k, v] of Object.entries(a)) e.setAttribute(k, v); if (txt) e.textContent = txt; return e; };
    const svg = s('svg', { viewBox: `0 0 ${W} ${H}`, class: 'tw-race-chart', role: 'img', 'aria-label': 'Money in each pot, day by day' });
    for (const v of [lo, (lo + hi) / 2, hi]) svg.append(s('line', { x1: L, x2: W - 10, y1: y(v), y2: y(v), stroke: '#C0C0C0' }), s('text', { x: L - 6, y: y(v) + 5, 'text-anchor': 'end', 'font-size': 16 }, '$' + v.toFixed(0)));
    for (const p of d.pots) svg.append(s('polyline', { points: p.line.map((v, i) => `${x(i)},${y(v)}`).join(' '), fill: 'none', stroke: COLORS[p.id] || '#808080', 'stroke-width': 3 }));
    svg.append(s('text', { x: L, y: H - 6, 'font-size': 16 }, d.dates[0]), s('text', { x: W - 10, y: H - 6, 'text-anchor': 'end', 'font-size': 16 }, d.dates[d.dates.length - 1]));
    return svg;
  }
  function headline(d) {
    if (d.stage === 'off') return ['The race is waiting for real prices', 'It only runs in Live mode, because made-up prices prove nothing. Go to Connectors and switch to Live. The oil prices are free and need no key.'];
    if (d.stage === 'waiting') return ['Getting ready', d.error ? 'The prices did not arrive yet. The app tries again every hour.' : 'The first prices are on their way. This takes a few minutes.'];
    if (d.stage === 'checking') return [`Warm-up: day ${d.days_traded} of ${d.check_days}`, 'The first two weeks only check that everything works. Who is ahead now is mostly luck.'];
    if (d.stage === 'running') return [`Race day ${d.days_traded} of ${d.full_days}`, 'Three months only show that everything works: prices arrive, wishes are saved in time, costs are right. They cannot show which rule is good.'];
    if (!d.verdict) return ['Waiting for prices before the verdict', 'The three months are done, but a price is missing. The verdict comes when it arrives.'];
    const w = d.pots.filter(p => p.passed);
    return w.length ? [`${w.map(p => p.label).join(' and ')} passed on day ${d.full_days}`, 'More money than holding, and better than at least 95 of 100 lucky copies. But in our tests on old prices, a worthless rule passes this just as often as our best one: about 1 time in 20. So this is no reason to use real money.'] : ['No rule passed on day ' + d.full_days, 'No rule beat both holding and luck, so no real money on these. It does not prove they are bad: our best rule fails this 19 times in 20 on old prices. The pots keep running, and even five years may not settle it. A rule that never stepped out just matched holding, which proves nothing either way.'];
  }
  function draw(d) {
    const [big, small] = headline(d), box = el('section', { class: 'tw-race' }, el('h3', {}, big), el('p', {}, small));
    if (d.pots && d.pots.length) {
      box.append(chart(d), el('div', { class: 'tw-race-scroll' }, el('table', {}, el('thead', {}, el('tr', {}, ...['Pot', 'Money now', 'Against holding', 'Worst drop', 'In oil now', 'Beats lucky copies'].map(t => el('th', {}, t)))),
        el('tbody', {}, d.pots.map(p => el('tr', { 'data-pot': p.id }, el('td', {}, el('i', { style: `background:${COLORS[p.id]}` }), el('b', {}, p.label), el('div', {}, p.about), p.id !== 'hold' && d.days_traded > 0 && Math.abs(p.ahead) < 0.005 ? el('div', {}, 'Same as holding so far. That is not a fail: it has not stepped out yet.') : null), el('td', { class: 'n' }, money(p.money)),
          el('td', { class: 'n' }, p.id === 'hold' ? '–' : (p.ahead >= 0 ? '+' : '') + money(p.ahead)), el('td', { class: 'n' }, pct(p.worst_fall)), el('td', { class: 'n' }, pct((p.in_oil.USO + p.in_oil.BNO) / 2)),
          el('td', { class: 'n' }, p.beats_copies == null ? '–' : `${p.beats_copies} of 100`)))))));
      const h = d.health, bad = [];
      if (h.late_days) bad.push(`${h.late_days} day(s) were written down late, because the app was off`);
      if (h.holes.length) bad.push(`days are missing: ${h.holes.join(', ')}`);
      if (h.lost_days && h.lost_days.length) bad.push(`no complete price for: ${h.lost_days.join(', ')}`);
      if (h.no_curve) bad.push(`the curve rule had no futures price on ${h.no_curve} day(s) and kept what it had`);
      if (h.stale) bad.push('there has been no new price for more than five days');
      if (h.wild_days.length) bad.push(`very big price jumps to check: ${h.wild_days.join(', ')}`);
      if (h.prices_missing) bad.push(`${h.prices_missing} price(s) are missing`);
      if (d.error) bad.push('the last price check failed, the app tries again every hour');
      box.append(el('p', { class: bad.length ? 'warn' : 'good', id: 'race-health' }, bad.length ? 'Look at this: ' + bad.join('; ') + '.' : 'All good: every day was written down on time.'));
    }
    box.append(el('p', { class: 'small' }, 'Every pot started with a pretend $1,000, half USO and half BNO. Nothing here places a trade or tells you to. Keep the app running, or open it once every trading day.'));
    root.replaceChildren(box);
  }
  function drawPulse(d) {
    if (!root || d.stage === 'off') return;
    const what = { quiet: 'fewer loaded ships than usual', waiting: 'loaded ships lying still', rush: 'more loaded ships than usual' };
    const text = d.stage === 'waiting' ? 'Waiting for the first ships.' : d.stage === 'learning' ? `Learning what is normal: ${d.readings} of ${d.need} hourly readings. No bets before that. Keep the computer on: a reading only counts after 24 hours without a gap.`
      : `${d.finished} finished bets, ${d.won} won` + (d.average == null ? '.' : `, ${(d.average * 100).toFixed(2)}% each on average.`);
    const table = (head, rows) => el('div', { class: 'tw-race-scroll' }, el('table', {}, el('thead', {}, el('tr', {}, ...head.map(t => el('th', {}, t)))), el('tbody', {}, rows.map(r => el('tr', {}, ...r.map(c => el('td', {}, String(c))))))));
    const box = el('section', { class: 'tw-race', id: 'ship-pulse' }, el('h3', {}, 'Quick bets on ships'), el('p', {}, text));
    if (d.places.length) box.append(table(['Place', 'Tankers heard', 'Loaded', 'Lying still', 'Came through in 24 hours'], d.places.map(p => [p.place, p.heard, p.loaded, p.still, p.passed])));
    if (d.trades.length) box.append(table(['When', 'Where', 'What happened', 'Bet', 'Result'], d.trades.map(t => [t.ts.slice(0, 16).replace('T', ' '), t.place, what[t.event], `oil will ${t.bet}`, t.gain == null ? 'still running' : `${(t.gain * 100).toFixed(2)}%`])));
    box.append(el('p', { class: 'small' }, 'Pretend money only, held three days. Betting on a fall is only counted here; no account in this app can do it.'));
    root.append(box);
  }
  function drawWednesday(d) {
    if (!root || d.stage === 'off') return;
    const n = v => Math.round(v).toLocaleString('en-US'), when = t => t.slice(0, 16).replace('T', ' ');
    const names = { blend: 'Our ships and the old numbers', j3: 'Our ships, simple rule', plain: 'The old numbers only', average13: 'Average of 13 weeks', average4: 'Average of 4 weeks', last_week: 'Same as last week', last_year: 'Same as last year' };
    const text = d.stage === 'learning' ? 'Listening first. A guess needs a few whole weeks of ships, and a count of gas ships that matches the official one.'
      : d.stage === 'running' ? `${d.finished} of ${d.need} counted weeks finished. No verdict before all ${d.need} are in.`
        : d.passed ? 'Passed: with our ships we came closer than all the simple guesses.' : 'Not passed: our ships did not beat the simple guesses clearly enough.';
    const table = (head, rows) => el('div', { class: 'tw-race-scroll' }, el('table', {}, el('thead', {}, el('tr', {}, ...head.map(t => el('th', {}, t)))), el('tbody', {}, rows.map(r => el('tr', {}, ...r.map(c => el('td', {}, String(c))))))));
    const box = el('section', { class: 'tw-race', id: 'wednesday' }, el('h3', {}, 'Can our ships see the official oil number early?'), el('p', {}, text));
    if (d.finished) box.append(table(['Guess', 'Misses by, on average'], Object.keys(names).map(k => [names[k], n(d.miss[k])])));
    if (d.lines.length) box.append(table(['Week to', 'Saved (UTC)', 'Official number due (UTC)', 'Our guess', 'Real number'], d.lines.map(g => [g.week, when(g.saved), when(g.due), g.counted ? n(g.blend) : `not counted: ${g.why}`, !g.counted ? '–' : g.actual == null ? 'not out yet' : n(g.actual)])));
    if (d.not_counted) box.append(el('p', {}, `${d.not_counted} week(s) not counted so far.`));
    box.append(el('p', { class: 'small' }, 'US crude oil that comes in by sea minus what goes out, in thousand barrels a day. On old weeks (2023 to 2025) our ships called up or down right about 5 points more often than the best simple guess. That is a small lead, and it earned no money in our tests. Nothing here places a trade or tells you to.'));
    root.append(box);
  }
  async function load() {
    try { const r = await fetch('/api/race'); if (!r.ok) throw new Error(r.status); const d = await r.json(); if (root) draw(d); const q = await fetch('/api/pulse'); if (q.ok) drawPulse(await q.json()); const w = await fetch('/api/wednesday'); if (w.ok) drawWednesday(await w.json()); }
    catch (e) { if (root) root.replaceChildren(el('p', { role: 'alert' }, 'Could not load the race. Is the app still running?')); }
  }
  if (window.TW && window.TW.registerScreen) window.TW.registerScreen('race', { init() {}, enter() { root = document.querySelector('#screen-race .planned-body'); clearInterval(timer); timer = setInterval(load, 60000); return load(); }, leave() { clearInterval(timer); root = null; } });
}());
