/* Blind replay (SPEC Addendum 3, "Replay training mode"): play stored history forward with the future hidden, trade it on
   the practice accounts, then see the score. Shown as the Replay tab of the Simulation screen (simulation.js).
   Only starts and stops the replay; trades are placed on the Paper Desk, never here. */
(function () {
  'use strict';
  const SPEEDS = {0: 'One day at a time', 60: 'x60', 200: 'x200', 600: 'x600'};   // 0: the clock waits after each trading day
  const CHOICES = {'': 'Choose one', buy: 'Buy', sell: 'Sell', hold: 'Hold, no trade'};
  const WHO = {donald: 'Donald (blind)', bot: 'The bot', jeffrey: 'Jeffrey', benchmark_uso: 'Just holding USO'};
  const path = id => `/api/sim/replay/${encodeURIComponent(id)}`;
  const CSS = `.tw-rp{color:#000;font:1rem/1.45 Tahoma,Verdana,"MS Sans Serif","Segoe UI",sans-serif;background:#F0F0F0;padding:10px;display:flex;flex-direction:column;gap:12px;max-width:62em}
.tw-rp *{box-sizing:border-box;border-radius:0}.tw-rp [hidden]{display:none!important}.tw-rp h3{font-size:1.07rem;margin:0 0 6px}.tw-rp p{margin:0 0 6px}
.tw-rp .warn{background:#FFB000;border:1px solid #000;padding:8px 10px}.tw-rp .err{background:#fff;border:2px solid #C00000;padding:8px 10px}
.tw-rp .box{background:#C0C0C0;border:2px solid;border-color:#fff #808080 #808080 #fff;padding:10px}
.tw-rp form{display:flex;flex-wrap:wrap;gap:8px 14px;align-items:end}.tw-rp label{display:flex;flex-direction:column;gap:3px}
.tw-rp textarea{width:100%;min-height:4.4em;resize:vertical}.tw-rp .note{display:flex;flex-direction:column;gap:8px}.tw-rp .bar{display:flex;flex-wrap:wrap;gap:8px;align-items:center}
.tw-rp ol{margin:0;padding:0;list-style:none;max-height:18em;overflow:auto;background:#fff;border:1px solid #808080}.tw-rp li{padding:6px 8px;border-top:1px solid #DFDFDF;white-space:pre-wrap;overflow-wrap:anywhere}
.tw-rp button{font:inherit;color:#000;background:#C0C0C0;border:2px solid;border-color:#fff #808080 #808080 #fff;padding:3px 10px}.tw-rp button:active:enabled{border-color:#808080 #fff #fff #808080}.tw-rp button:disabled{color:#4A4A4A;text-shadow:1px 1px 0 #fff}
.tw-rp input,.tw-rp select,.tw-rp textarea{font:inherit;color:#000;background:#fff;border:2px solid;border-color:#808080 #fff #fff #808080;padding:3px 5px;height:auto}
.tw-rp .ok,.tw-rp .bad{display:inline-block;padding:2px 8px;border:1px solid #000;margin-bottom:6px}.tw-rp .ok{background:#008000;color:#fff}.tw-rp .bad{background:#C00000;color:#fff}
.tw-rp progress{width:100%;height:16px;accent-color:#000080}.tw-rp .clock{font:bold 1.45rem/1.3 "Courier New","Lucida Console",monospace}
.tw-rp table{border-collapse:collapse;width:100%;background:#fff}.tw-rp th,.tw-rp td{border:1px solid #808080;padding:6px 8px;text-align:right}.tw-rp th{background:#C0C0C0}
.tw-rp th:first-child,.tw-rp td:first-child{text-align:left}`;
  const h = (tag, attrs, ...kids) => {
    const e = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) if (k.startsWith('on')) e.addEventListener(k.slice(2), v); else if (v === true) e.setAttribute(k, ''); else if (v !== false && v != null) e.setAttribute(k, v);
    e.append(...kids.flat().filter(k => k != null));
    return e;
  };
  const num = v => typeof v === 'number' && Number.isFinite(v) ? v : null;
  const pct = (v, sign) => num(v) == null ? 'n/a' : `${sign && v > 0 ? '+' : ''}${v.toFixed(1)}%`   /* the score is already in percent */;
  const when = v => { const t = Date.parse(v); return Number.isFinite(t) ? new Date(t).toISOString().slice(0, 16).replace('T', ' ') + ' UTC' : 'n/a'; };
  const dayEnd = v => { const t = when(v); return t.slice(11, 16) === '23:59' ? `End of ${t.slice(0, 10)}` : t; };
  // The app's clock can run days ahead of the PC's (simulated fleet), and history goes up to that clock.
  const appNow = () => { const t = window.TW && window.TW.nowMs ? window.TW.nowMs() : Date.now(); return Number.isFinite(t) ? t : Date.now(); };
  const daysAgo = n => new Date(appNow() - n * 864e5).toISOString().slice(0, 10);
  const KEY = 'tw-replay-id';
  function recall() { try { return localStorage.getItem(KEY); } catch { return null; } }
  function keep(id) { kept.id = id; try { id == null ? localStorage.removeItem(KEY) : localStorage.setItem(KEY, id); } catch { /* private window */ } }
  let S = null;
  const kept = {start: daysAgo(30), end: '', speed: '0', id: recall(), choice: '', reason: '', wrong: '', noted: null};   // survives a visit to the dashboard to trade

  async function call(path, body) {
    const r = await fetch(path, body ? {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)} : undefined);
    const d = await r.json().catch(() => ({}));
    if (r.status === 405 || (r.status === 404 && (typeof d.detail !== 'string' || d.detail === 'Not Found'))) return {missing: true};
    if (!r.ok) throw Object.assign(new Error(typeof d.detail === 'string' ? d.detail : (d.detail && d.detail.error) || `Request failed (${r.status})`), {status: r.status});
    return d;
  }
  const fail = (s, text) => { s.err.hidden = !text; s.err.textContent = text || ''; };
  async function act(path, body) {
    const s = S;
    s.busy = true; draw(s);
    try {
      const d = await call(path, body);
      if (S !== s) return;
      fail(s, d.missing ? 'Replay is not in this version of the app yet.' : '');
      if (d.replay_id != null && d.replay_id !== kept.id) { keep(d.replay_id); kept.noted = null; s.score = null; }
    } catch (e) { if (S === s) fail(s, `That did not work. ${e.message}`); }
    s.busy = false;
    return load();
  }
  async function load() {
    const s = S;
    if (!s) return;
    try {
      const id = kept.id;
      // with no replay to ask about there is nothing to poll; a missing engine shows itself on Start
      const d = id == null ? {} : await call(path(id)).catch(e => { if (e.status !== 404) throw e; return {}; });
      if (S !== s || id !== kept.id) return;
      if (id != null && !d.missing && d.pct === undefined) keep(null);      // the app no longer knows this replay
      s.missing = !!d.missing; s.now = d.missing ? {} : d;
      s.on = kept.id != null && !s.missing && (typeof d.status === 'string' ? d.status === 'running' : !(num(d.pct) >= 100));
      if (s.lost) { s.lost = false; fail(s); }
      if (d.status === 'error') fail(s, `The replay broke off, so its score does not count. ${d.error || ''}`);
      if (!s.missing && kept.id != null && !s.on && !s.score) {
        const score = await call(`${path(kept.id)}/score`);
        if (S !== s) return;
        if (!score.missing) s.score = score;
      }
    } catch (e) { if (S === s) { s.lost = true; fail(s, `Could not read the replay. ${e.message}`); } }
    if (S === s) draw(s);
    if (S === s && s.on && s.now.waiting) return readBriefing(s, s.now.clock);
  }
  /** The data check at the held clock. Orders are refused without it, so it stands above the decision. */
  async function readBriefing(s, clock) {
    if (s.told && s.told.clock === clock && (s.told.ready || performance.now() - s.toldAt < 10000)) return;
    let told;
    try {
      const d = await call('/api/briefing?symbol=USO');
      told = d.missing ? {clock, error: 'The data check is not in this version of the app.'} : {...d, clock};
    } catch (e) { told = {clock, error: `The data check could not be read. ${e.message}`}; }
    if (S !== s || s.now.clock !== clock) return;      // the day moved on while this was loading
    s.told = told; s.toldAt = performance.now(); draw(s);
  }
  const mayTrade = s => !!(s.told && s.told.clock === s.now.clock && s.told.ready === true);
  function drawBriefing(s) {
    const b = s.told && s.told.clock === s.now.clock ? s.told : null, ok = mayTrade(s);
    s.check.textContent = !s.now.waiting ? 'Waiting for the day to end.' : !b ? 'Reading the data.' : ok ? 'Data check: ready' : 'Data check: not ready, so no trade today';
    s.check.className = ok ? 'ok' : b ? 'bad' : '';
    s.checkText.textContent = b ? b.error || b.summary || '' : '';
    for (const o of s.choice.options) o.disabled = !ok && (o.value === 'buy' || o.value === 'sell');
    if (b && !ok && (kept.choice === 'buy' || kept.choice === 'sell')) s.choice.value = kept.choice = '';
    if (s.shown === b) return;
    s.shown = b;
    s.checkList.hidden = !b || !(b.sources || []).length;
    s.checkRows.replaceChildren(...((b && b.sources) || []).map(x => h('li', {}, h('b', {}, `${x.label || x.name}: ${x.status || "n/a"}${x.required ? " (needed to trade)" : ""}`), `\n${x.summary || ''}`)));
  }
  function draw(s) {
    s.none.hidden = !s.missing;
    if (s.startDate) { s.startDate.max = daysAgo(1); s.endDate.max = daysAgo(0); }
    s.fields.disabled = s.go.disabled = !!(s.missing || s.on || s.busy || s.missing === undefined);
    s.stop.disabled = !s.on || !!s.busy;
    s.run.hidden = !s.on;
    if (s.on) {
      s.clock.textContent = dayEnd(s.now.clock); s.bar.value = num(s.now.pct) || 0;
      s.span.textContent = `From ${when(s.now.start)} to ${when(s.now.end)}, ${s.now.mode === 'step' ? 'one trading day at a time' : `at x${s.now.speed}`}.`;
    }
    const step = s.on && s.now.mode === 'step', done = kept.noted === s.now.clock;
    s.step.hidden = !step;
    if (step) {
      drawBriefing(s);
      s.noteSet.disabled = !s.now.waiting || done || !!s.busy;
      s.next.disabled = !s.now.waiting || !done || !!s.busy;
      s.wait.textContent = !s.now.waiting ? 'Playing the day.' : done ? 'Note saved. Place any trade on the Paper Desk now, then go to the next day.' : 'The clock is waiting. Write the decision down, then trade it.';
    }
    const notes = s.score && Array.isArray(s.score.notes) ? s.score.notes : [];
    s.notesBox.hidden = !notes.length || s.on;
    if (!s.notesBox.hidden) s.notes.replaceChildren(...notes.map(n => h('li', {}, h('b', {}, `${when(n.ts)}, ${WHO[n.account] || n.account || 'unknown'}`), `\n${n.text ?? ''}`)));
    s.result.hidden = !s.score || s.on;
    if (!s.result.hidden) {
      s.body.replaceChildren(...Object.entries(WHO).map(([k, name]) => { const r = (k === 'benchmark_uso' ? s.score[k] : (s.score.accounts || {})[k]) || {}; return h('tr', {}, h('td', {}, name), h('td', {}, k === 'benchmark_uso' && num(r.bars) != null && r.bars < 2 ? 'n/a (buys at the first close after the start day; needs 2 closes)' : pct(r.return_pct, true)), h('td', {}, pct(num(r.max_drawdown_pct) == null ? null : Math.abs(r.max_drawdown_pct))),
        h('td', {}, num(r.n_trades) ?? (k === 'benchmark_uso' ? '' : 'n/a'))); }));
      s.verdict.textContent = typeof s.score.verdict === 'string' ? s.score.verdict : '';
    }
  }
  /** Saved before the clock can move, so a reason can never be written after seeing the result. */
  async function saveNote() {
    const s = S, clock = s.now.clock;
    if (!kept.choice || !kept.reason.trim() || !kept.wrong.trim()) return fail(s, 'Fill in all three: the decision, the reason, and what would prove it wrong.');
    s.busy = true; draw(s);
    try {
      const d = await call(`${path(kept.id)}/note`, {account: 'donald', text: `Decision: ${CHOICES[kept.choice]}\nReason: ${kept.reason.trim()}\nWrong if: ${kept.wrong.trim()}`});
      if (d.missing) throw new Error('Notes are not in this version of the app yet.');
      Object.assign(kept, {noted: clock, choice: '', reason: '', wrong: ''});
      if (S === s) { fail(s); for (const e of [s.choice, s.reason, s.wrong]) e.value = ''; }
    } catch (e) { if (S === s) fail(s, `The note was not saved. ${e.message}`); }
    s.busy = false;
    if (S === s) draw(s);
  }
  /** docs/REPLAY-PROTOCOL.md step 3: ask the app whether anything later than the replay clock is visible. Reads only. */
  async function leakCheck() {
    const s = S;
    s.leak.disabled = true; s.leakOut.textContent = 'Checking every screen...';
    try {
      const r = await call(`${path(kept.id)}/leakcheck`);
      if (S !== s) return;
      if (r.missing) throw new Error('The leak check is not in this version of the app yet.');
      const bad = (Array.isArray(r.checks) ? r.checks : []).filter(c => c.status === 'leak' || c.status === 'error').map(c => `${c.name} (${c.status})`);
      s.leakOut.textContent = r.ok ? `Leak check at ${when(r.clock)}: nothing later than the clock.`
        : `Leak check at ${when(r.clock)}: ${num(r.leaks) ?? '?'} leak(s), ${num(r.errors) ?? '?'} error(s): ${bad.join(', ')}. One leak means no session.`;
    } catch (e) { if (S === s) s.leakOut.textContent = `The leak check did not run. ${e.message}`; }
    if (S === s) s.leak.disabled = false;
  }
  function mount(root) {
    unmount();
    if (!document.getElementById('tw-replay-css')) document.head.append(h('style', {id: 'tw-replay-css'}, CSS));
    const s = S = {root, now: {}};
    const field = (name, e, k) => { e.value = kept[k]; e.addEventListener('input', () => { kept[k] = e.value; }); return h('label', {}, name, e); };
    s.err = h('div', {class: 'err', role: 'alert', hidden: true});
    s.none = h('div', {class: 'err', role: 'status', hidden: true}, 'Replay is not in this version of the app yet, so these controls are off.');
    s.go = h('button', {type: 'submit'}, 'Start replay'); s.stop = h('button', {type: 'button', onclick: () => act(`${path(kept.id)}/stop`, {})}, 'Stop');
    s.fields = h('fieldset', {style: 'border:0;padding:0;margin:0;display:flex;flex-wrap:wrap;gap:8px 14px'},
      field('Start on', s.startDate = h('input', {type: 'date', required: true, max: daysAgo(1)}), 'start'), field("End on (blank for the app's today)", s.endDate = h('input', {type: 'date', max: daysAgo(0)}), 'end'),
      field('Pace', h('select', {}, Object.entries(SPEEDS).map(([v, t]) => h('option', {value: v}, t))), 'speed'));
    s.clock = h('div', {class: 'clock'}); s.bar = h('progress', {max: 100, value: 0, 'aria-label': 'Replay progress'}); s.span = h('p', {});
    s.run = h('div', {class: 'box', hidden: true}, h('h3', {}, 'Replay clock'), s.clock, s.bar, s.span, h('p', {}, 'Nothing after this moment is shown anywhere in the app. ', h('a', {href: '#dashboard'}, 'Trade it on the Paper Desk.')));
    s.choice = h('select', {}, Object.entries(CHOICES).map(([v, t]) => h('option', {value: v}, t))); s.reason = h('textarea', {maxlength: 1500}); s.wrong = h('textarea', {maxlength: 1500});
    s.noteSet = h('fieldset', {class: 'note', style: 'border:0;padding:0;margin:0;min-width:0'}, field('Decision', s.choice, 'choice'), field('Reason', s.reason, 'reason'), field('What would prove it wrong', s.wrong, 'wrong'),
      h('div', {class: 'bar'}, h('button', {type: 'button', onclick: saveNote}, 'Save note')));
    s.next = h('button', {type: 'button', onclick: () => act(`${path(kept.id)}/step`, {})}, 'Next day'); s.wait = h('span', {role: 'status'});
    s.check = h('b', {role: 'status'}); s.checkText = h('p', {}); s.checkRows = h('ol', {tabindex: 0}); s.checkList = h('details', {}, h('summary', {}, 'Everything the check read'), s.checkRows);
    s.leak = h('button', {type: 'button', onclick: leakCheck}, 'Leak check'); s.leakOut = h('span', {role: 'status'});
    s.step = h('div', {class: 'box note', hidden: true}, h('h3', {}, "Today's decision"), h('div', {}, s.check, s.checkText, s.checkList), s.noteSet, h('div', {class: 'bar'}, s.next, s.wait), h('div', {class: 'bar'}, s.leak, s.leakOut));
    s.notes = h('ol', {tabindex: 0}); s.notesBox = h('div', {class: 'box', hidden: true}, h('h3', {}, 'Decisions, as written at the time'), s.notes);
    s.body = h('tbody'); s.verdict = h('p', {style: 'margin-top:8px'});
    s.result = h('div', {class: 'box', hidden: true}, h('h3', {}, 'Score of the last replay'), h('table', {}, h('thead', {}, h('tr', {}, ['Account', 'Return', 'Worst drop', 'Trades'].map(t => h('th', {scope: 'col'}, t)))), s.body), s.verdict);
    root.replaceChildren(h('div', {class: 'tw-rp'},
      h('div', {class: 'warn'}, h('p', {}, h('b', {}, 'Practice money only. '), 'One replay says little: a good score can be luck. Judge many replays from different dates.')),
      s.err, s.none,
      h('div', {class: 'box'}, h('h3', {}, 'Blind replay'), h('p', {}, 'Plays stored history forward with the future hidden. Donald trades it without knowing what comes next, and the bot runs alongside.'),
        h('form', {onsubmit: e => {
          e.preventDefault();
          if (kept.end && kept.end <= kept.start) return fail(s, 'The end date must be after the start date.');
          act('/api/sim/replay', {start: kept.start, ...(kept.end ? {end: kept.end} : {}), ...(+kept.speed ? {speed: +kept.speed} : {mode: 'step'})});
        }}, s.fields, s.go, s.stop)),
      s.run, s.step, s.result, s.notesBox));
    draw(s);
    s.timer = setInterval(load, 2000);
    return load();
  }
  function unmount() { if (S) { clearInterval(S.timer); S.root.replaceChildren(); S = null; } }

  (window.TWScreens = window.TWScreens || {}).replay = {title: 'TANKER.WATCH / REPLAY', mount, unmount, refresh: load};
})();
