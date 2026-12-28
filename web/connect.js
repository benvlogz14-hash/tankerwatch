/* TankerWatch — the easy Connectors page: a two-step path to real data, then optional extras.
 *
 * One Connect button per card saves the key, turns that feed on and tests it, then says in plain words how it went.
 * The old table (start, stop, message counts, budget) still lives in app.js, folded under "Technical details".
 * Keys are typed into password fields, go only to PUT /api/config on this computer, and are never shown back.
 * Nothing here places a trade or turns real money on.
 */
(function () {
  'use strict';
  const TW = window.TW; if (!TW || !TW.screens || !TW.screens.connectors) return;
  const { api, store, toast } = TW;
  const root = document.getElementById('cx'); if (!root) return;

  function el(tag, attrs, ...kids) {
    const n = document.createElement(tag);
    for (const k in (attrs || {})) { const v = attrs[k]; if (v == null || v === false) continue; if (k.startsWith('on')) n.addEventListener(k.slice(2), v); else n.setAttribute(k, v === true ? '' : v); }
    n.append(...kids.flat().filter((x) => x != null)); return n;
  }
  const icon = (name) => { const s = el('span', { class: 'cx-ico', 'aria-hidden': 'true' }); if (window.TWIcons && TWIcons.has(name)) s.innerHTML = TWIcons.svg(name, 32); return s; };

  /* conn: the feed in /api/connectors. enable: feeds that ship switched off. checked: false when the test cannot prove the key. */
  const SHIPS = { id: 'ships', conn: 'aisstream', icon: 'ship', title: 'Ships', cost: 'Free', time: '5 minutes',
    what: 'Live positions of oil tankers. This is the one key TankerWatch really needs.',
    url: 'https://aisstream.io', site: 'aisstream.io',
    how: ['Press the button below and sign in with a GitHub account.', 'Open "API Keys" and create a new key.', 'Copy the whole key and paste it here.'],
    keys: [['aisstream', 'Your AISStream key']] };
  const EXTRAS = [
    { id: 'planes', conn: 'flights', icon: 'plane', title: 'More planes', cost: 'Free', time: '5 minutes', what: 'Planes already work without a key. This lets us check them more often.',
      url: 'https://opensky-network.org', site: 'opensky-network.org', how: ['Register and confirm your email.', 'On your account page, create an "API Client".', 'Copy the client id and the secret.'],
      keys: [['opensky_client_id', 'Client id'], ['opensky_client_secret', 'Client secret']], checked: false },
    { id: 'eia', conn: 'prices', icon: 'barrel', title: 'US oil stocks', cost: 'Free', time: '2 minutes', what: 'Official US government oil numbers. Everyday prices already work without it.',
      url: 'https://www.eia.gov/opendata/register.php', site: 'eia.gov', how: ['Type your name and email.', 'The key arrives by email.'], keys: [['eia', 'Your EIA key']], checked: false },
    { id: 'alpha', conn: 'prices', icon: 'chart', title: 'Backup prices', cost: 'Free', time: '1 minute', what: 'A spare source of prices, for when the main one is down.',
      url: 'https://www.alphavantage.co/support/#api-key', site: 'alphavantage.co', how: ['Fill in the short form.', 'The key shows on the page.'], keys: [['alphavantage', 'Your Alpha Vantage key']], checked: false },
    { id: 'alpaca', conn: 'alpaca', icon: 'dollar', title: 'Practice broker', cost: 'Free', time: '10 minutes', what: 'Alpaca is a real broker with a pretend-money account. The bot can practise there.',
      url: 'https://alpaca.markets', site: 'alpaca.markets', how: ['Sign up, then switch the page from Live to Paper. Paper means pretend money.', 'Open "API Keys" and press Generate.', 'Copy both now. The secret is only shown once.'],
      keys: [['alpaca_key', 'Key id'], ['alpaca_secret', 'Secret']] },
    { id: 'aishub', conn: 'aishub', icon: 'globe', title: 'Second ship feed', cost: 'Free if you share', time: 'needs a receiver', what: 'More ship positions. Only for people with their own ship-radio receiver.',
      url: 'https://www.aishub.net/join-us', site: 'aishub.net', how: ['Join by sharing your receiver\'s data.', 'They send you a username.'], keys: [['aishub_username', 'Your AISHub username']], enable: true },
    { id: 'datalastic', conn: 'datalastic', icon: 'list', title: 'Ship details', cost: 'About $49 a month', time: '5 minutes', what: 'Exact ship sizes, for better cargo guesses. Skip this one until you want it.',
      url: 'https://datalastic.com/pricing', site: 'datalastic.com', how: ['Pick a plan. This one costs money.', 'Copy the key from your dashboard.'], keys: [['datalastic', 'Your Datalastic key']], enable: true }
  ];
  const AUTO = [['prices', 'Oil and stock prices'], ['flights', 'Planes'], ['weather', 'Weather at sea'], ['news', 'News headlines']];

  const refs = {}, results = {};   // results: what the last Connect or Check said, kept while the app is open
  const connOf = (name) => (store.connectors || []).find((c) => c.name === name);
  const savedKeys = () => (store.config && store.config.keys) || {};
  const saved = (d) => d.keys.every(([k]) => !!savedKeys()[k]);
  const mode = () => (store.config && store.config.data_mode) || store.dataMode || 'simulation';

  /** The state of one card: [css class, words]. Never says "working" unless a test passed or data is arriving. */
  function stateOf(d) {
    const r = results[d.id], c = connOf(d.conn);
    if (r && r.busy) return ['busy', 'Checking…'];
    if (!saved(d)) return ['off', 'Not connected'];
    if (r && r.ok === false) return ['bad', 'Needs a look'];
    if (d.conn !== 'alpaca' && d.checked !== false && mode() !== 'simulation' && c) {
      if (c.state === 'live') return ['ok', 'Working'];
      if (c.state === 'error') return ['bad', 'Needs a look'];
    }
    if (r && r.ok && d.checked !== false) return ['ok', 'Key works'];
    return ['saved', 'Key saved'];
  }

  function plainError(detail) {
    const t = String(detail || '');
    if (/proxy|transport error|connect failed|timed? ?out|unreachable|resolve|network/i.test(t)) return 'The key was saved, but the site could not be reached. Check your internet, then press "Check again".';
    if (/no messages|40[13]|unauthor|forbidden|invalid|not accepted/i.test(t)) return 'The key was saved, but the site did not accept it or sent nothing back. Copy the whole key again and retry.';
    return 'The key was saved, but the check did not pass.';
  }

  async function check(d) {
    results[d.id] = { busy: true }; paint();
    try {
      const r = await api.post('/api/connectors/' + encodeURIComponent(d.conn) + '/test');
      const ok = !!(r && r.ok);
      if (d.checked === false) results[d.id] = { ok: true, text: 'Key saved. This site gives us no quick way to check a key, so watch for its data after you switch to real data.' };
      else results[d.id] = ok ? { ok, text: 'It works. The site accepted your key.' } : { ok, text: plainError(r && r.detail), detail: r && r.detail };
    } catch (e) { results[d.id] = { ok: false, text: plainError(e.message), detail: e.message }; }
    paint();
  }

  async function connect(d) {
    const inputs = refs[d.id].inputs; const keys = {};
    inputs.forEach((i) => { const v = i.value.trim(); if (v) keys[i.dataset.key] = v; });
    const missing = inputs.find((i) => !keys[i.dataset.key] && !savedKeys()[i.dataset.key]);
    if (missing) { results[d.id] = { ok: null, text: d.keys.length > 1 ? 'Paste both parts first.' : 'Paste your key first.' }; paint(); missing.focus(); return; }
    if (!Object.keys(keys).length) { check(d); return; }
    results[d.id] = { busy: true }; paint();
    const body = { keys }; if (d.enable) body.connectors = { [d.conn]: { enabled: true } };
    try {
      const cfg = await api.put('/api/config', body);
      inputs.forEach((i) => { i.value = ''; });
      if (cfg && cfg.keys) store.config = cfg;
    } catch (e) { results[d.id] = { ok: false, text: 'The key could not be saved. Nothing was changed.', detail: e.message }; paint(); return; }
    await check(d);
    TW.screens.connectors.refresh();
  }

  function card(d, step) {
    const inputs = d.keys.map(([k, label]) => el('input', { type: 'password', 'data-key': k, 'aria-label': label, placeholder: label, autocomplete: 'off', spellcheck: 'false',
      onkeydown: (e) => { if (e.key === 'Enter') { e.preventDefault(); connect(d); } } }));
    const r = refs[d.id] = { inputs, badge: el('span', { class: 'cx-badge' }), msg: el('div', { class: 'cx-msg', role: 'status' }), go: el('button', { type: 'button', class: 'cx-btn cx-primary', onclick: () => connect(d) }, 'Connect') };
    const body = el('div', { class: 'cx-how' },
      el('ol', {}, d.how.map((t) => el('li', {}, t))),
      el('div', { class: 'cx-form' }, el('a', { class: 'cx-btn', href: d.url, target: '_blank', rel: 'noopener noreferrer' }, 'Get my key at ' + d.site), inputs, r.go), r.msg);
    if (d.id === 'alpaca') { r.use = el('button', { type: 'button', class: 'cx-btn', hidden: true, onclick: useAlpaca }, 'Let the bot practise there'); body.append(r.use); }
    const head = [icon(d.icon), el('span', { class: 'cx-name' }, el('b', {}, step ? step + '. ' + d.title : d.title), el('span', {}, d.what)), el('span', { class: 'cx-side' }, r.badge, el('span', { class: 'cx-cost' }, d.cost + ' · ' + d.time))];
    r.box = step ? el('section', { class: 'cx-card cx-step', id: 'cx-' + d.id }, el('div', { class: 'cx-head' }, head), body)
      : el('details', { class: 'cx-card', id: 'cx-' + d.id }, el('summary', { class: 'cx-head' }, head), body);
    return r.box;
  }

  async function useAlpaca() {
    const ok = await TW.confirm('Practise at Alpaca', 'Send the bot\'s practice orders to your Alpaca paper account? It is still pretend money.', 'Yes, practise there', 'dollar');
    if (!ok) return;
    try { store.config = await api.put('/api/config', { trading: { broker: 'alpaca' } }); toast('The bot now practises at Alpaca'); }
    catch (e) { toast('Could not switch: ' + e.message, true); }
    paint();
  }

  async function setMode(to) {
    const live = to === 'live';
    const ok = await TW.confirm(live ? 'Switch to real data' : 'Back to the made-up world',
      live ? 'Swap the made-up ships and prices for real ones? Trading stays on pretend money. You can switch back any time.' : 'Go back to made-up ships and prices? Your keys and your real data are kept.', live ? 'Use real data' : 'Go back', 'globe');
    if (!ok) return;
    refs.go.disabled = true; refs.goMsg.textContent = 'Switching. This can take a minute…';
    try { store.config = await api.put('/api/config', { data_mode: to }); refs.goMsg.textContent = ''; }
    catch (e) { refs.goMsg.textContent = 'Could not switch: ' + e.message; }
    refs.go.disabled = false; TW.screens.connectors.refresh();
  }

  function build() {
    refs.title = el('h3', { id: 'cx-title' }); refs.sub = el('p', { id: 'cx-sub' }); refs.bar = el('div', { class: 'cx-bar', 'aria-hidden': 'true' }, Array.from({ length: 20 }, () => el('i')));
    refs.next = el('button', { type: 'button', class: 'cx-btn cx-primary', id: 'cx-next' });
    refs.next.addEventListener('click', () => { const t = document.getElementById(refs.next.dataset.to); if (!t) { TW.navigate('map'); return; } t.scrollIntoView({ block: 'center' }); const f = t.querySelector('input,button'); if (f) f.focus({ preventScroll: true }); });
    refs.go = el('button', { type: 'button', class: 'cx-btn cx-primary', id: 'cx-go' }); refs.go.addEventListener('click', () => setMode(refs.go.dataset.to));
    refs.goBadge = el('span', { class: 'cx-badge' }); refs.goText = el('p', {}); refs.goMsg = el('div', { class: 'cx-msg', role: 'status' });
    refs.auto = el('div', { class: 'cx-auto' });
    root.append(
      el('section', { class: 'cx-hero' }, icon('plug'), el('div', {}, refs.title, refs.sub, refs.bar), refs.next),
      card(SHIPS, 1),
      el('section', { class: 'cx-card cx-step', id: 'cx-live' }, el('div', { class: 'cx-head' }, icon('globe'), el('span', { class: 'cx-name' }, el('b', {}, '2. Switch to real data'), el('span', {}, 'Swaps the made-up world for the real one. Trading stays on pretend money.')), el('span', { class: 'cx-side' }, refs.goBadge)),
        el('div', { class: 'cx-how' }, refs.goText, refs.go, refs.goMsg)),
      el('h3', { class: 'cx-h' }, 'These need nothing from you'), refs.auto,
      el('h3', { class: 'cx-h' }, 'Extras, only if you want them'), el('div', { class: 'cx-grid' }, EXTRAS.map((d) => card(d))),
      el('p', { class: 'cx-safe' }, icon('key'), 'Your keys stay on this computer. They are never shown again in full, and never go into the public code.'));
  }

  function paint() {
    const m = mode(), real = m !== 'simulation', offline = !store.config;
    for (const d of [SHIPS, ...EXTRAS]) {
      const r = refs[d.id], [cls, words] = stateOf(d), res = results[d.id] || {}, c = connOf(d.conn);
      r.badge.className = 'cx-badge ' + cls; r.badge.textContent = words; r.box.classList.toggle('done', cls === 'ok');
      r.go.disabled = !!res.busy; r.go.textContent = res.busy ? 'Checking…' : saved(d) ? 'Check again' : 'Connect';
      r.inputs.forEach((i) => { const k = d.keys.find((x) => x[0] === i.dataset.key); i.placeholder = savedKeys()[k[0]] ? k[1] + ' (saved, paste to replace)' : k[1]; });
      const detail = res.detail || (cls === 'bad' && !res.text && c ? c.detail : '');
      r.msg.className = 'cx-msg ' + (cls === 'bad' ? 'bad' : cls === 'ok' ? 'ok' : '');
      r.msg.replaceChildren(...[res.text || (cls === 'bad' ? 'This feed is not getting through right now.' : ''), detail ? el('div', { class: 'cx-raw' }, 'What the app saw: ' + detail) : ''].filter(Boolean));
      if (r.use) {
        const t = (store.config && store.config.trading) || {};
        r.use.hidden = !saved(d) || !res.ok || t.alpaca_paper === false || t.live_enabled === true || t.broker === 'alpaca';
        if (t.broker === 'alpaca' && !res.text) r.msg.textContent = 'The bot\'s orders go to Alpaca.';
      }
    }
    const keyed = saved(SHIPS), ship = connOf('aisstream') || {}, bad = keyed && stateOf(SHIPS)[0] === 'bad', done = (keyed && !bad ? 1 : 0) + (real ? 1 : 0), flowing = real && ship.state === 'live';
    refs.goBadge.className = 'cx-badge ' + (real ? 'ok' : 'off'); refs.goBadge.textContent = m === 'hybrid' ? 'Mixed' : real ? 'On' : 'Not yet';
    refs.goText.textContent = m === 'hybrid' ? 'You are on a mix: real where we have it, made up where we do not. Days like this do not count as practice.'
      : real ? 'You are on real data.' : bad ? 'Your ship key did not pass its check. Fix step 1 first, or switch anyway and it will keep trying.' : keyed ? 'Your ship key is saved. You are ready.' : 'Do step 1 first. Without a ship key there would be no ships on the map.';
    refs.go.dataset.to = m === 'live' ? 'simulation' : 'live'; refs.go.textContent = m === 'live' ? 'Go back to the made-up world' : 'Use real data'; refs.go.classList.toggle('cx-primary', m !== 'live');
    if (!refs.goMsg.textContent) refs.go.disabled = offline || (m !== 'live' && !keyed);
    const H = offline ? ['The app is not answering', 'Your connections could not be read just now.', '', '']
      : flowing ? ['You are connected', 'Real ships are coming in right now.', 'See them on the map', '-']
      : !keyed ? ['Two steps to real ships', 'Right now ' + (real ? 'no real ships can arrive, because there is no ship key.' : 'everything you see is made up.') + ' Step 1 is free and takes about 5 minutes.', 'Start step 1', 'cx-ships']
      : bad ? ['The ship feed needs a look', 'Your key is saved, but real ships are not getting through. Step 1 says what went wrong.', 'Look at step 1', 'cx-ships']
      : !real ? ['One step left', 'Your ship key is saved. Now switch to real data.', 'Go to step 2', 'cx-live']
      : ['Both steps are done', 'Waiting for the first real ships to arrive. This can take a few minutes.', 'Check the ship key', 'cx-ships'];
    refs.title.textContent = H[0]; refs.sub.textContent = H[1]; refs.next.textContent = H[2]; refs.next.dataset.to = H[3]; refs.next.hidden = !H[2];
    [...refs.bar.children].forEach((b, i) => b.classList.toggle('on', i < done * 10));
    refs.auto.replaceChildren(...AUTO.map(([n, label]) => { const c = connOf(n) || {}; const s = !real ? ['saved', 'Ready'] : c.state === 'live' ? ['ok', 'Working'] : c.state === 'error' ? ['bad', 'Not answering'] : c.state === 'disabled' ? ['off', 'Off'] : ['saved', 'Starting'];
      return el('div', { class: 'cx-autoitem' }, label, el('span', { class: 'cx-badge ' + s[0] }, s[1])); }));
  }

  const CSS = `#cx{font:1rem/1.45 Tahoma,Verdana,"MS Sans Serif","Segoe UI",sans-serif;color:#000;max-width:980px}
#cx *{box-sizing:border-box}#cx [hidden]{display:none}
.cx-hero,.cx-card{background:#C0C0C0;border:2px solid;border-color:#fff #808080 #808080 #fff;margin-bottom:10px}
.cx-hero{display:flex;align-items:center;gap:16px;padding:16px;background:#000080;color:#fff}
.cx-hero>div{flex:1;min-width:0}.cx-hero h3{margin:0;font-size:1.6rem;line-height:1.2;color:#fff}.cx-hero p{margin:4px 0 10px;color:#fff}
.cx-bar{display:flex;gap:2px;background:#fff;border:2px solid;border-color:#808080 #fff #fff #808080;padding:2px;height:22px}.cx-bar i{flex:1;background:#DFDFDF}.cx-bar i.on{background:#008080}
.cx-ico{flex:none;width:40px;height:40px;background:#fff;border:2px solid;border-color:#808080 #fff #fff #808080;display:grid;place-items:center}.cx-ico svg{width:32px;height:32px;display:block}
.cx-head{display:flex;align-items:center;gap:12px;padding:10px 12px}summary.cx-head{cursor:pointer;list-style:none}summary.cx-head::-webkit-details-marker{display:none}
.cx-name{flex:1;min-width:0;display:flex;flex-direction:column}.cx-name b{font-size:1.15rem}.cx-step .cx-name b{font-size:1.3rem}
.cx-side{max-width:200px;display:flex;flex-direction:column;align-items:flex-end;gap:4px;text-align:right}.cx-cost{color:#333}
.cx-badge{font-weight:bold;padding:1px 8px;border:1px solid #000;background:#fff;color:#000;white-space:nowrap}.cx-badge.ok{background:#006400;color:#fff}.cx-badge.bad{background:#C00000;color:#fff}.cx-badge.saved{background:#000080;color:#fff}.cx-badge.busy{background:#FFB000}
.cx-how{background:#fff;border:2px solid;border-color:#808080 #fff #fff #808080;margin:0 10px 10px;padding:10px 12px}.cx-how ol{margin:0 0 10px;padding-left:24px}.cx-how p{margin:0 0 10px}
.cx-form{display:flex;flex-wrap:wrap;gap:8px;align-items:stretch}.cx-form input{flex:1 1 220px;min-width:0;font:inherit;padding:7px 8px;border:2px solid;border-color:#808080 #fff #fff #808080;outline:1px solid #808080;background:#fff;color:#000}
.cx-btn{font:inherit;color:#000;background:#C0C0C0;border:2px solid;border-color:#fff #808080 #808080 #fff;outline:1px solid #000;padding:7px 14px;cursor:pointer;text-decoration:none;display:inline-block}.cx-btn:active{border-color:#808080 #fff #fff #808080}
.cx-primary{background:#FFB000;font-weight:bold}.cx-btn:disabled{background:#C0C0C0;color:#555;cursor:default}#cx .cx-btn:focus-visible,#cx input:focus-visible,#cx summary:focus-visible{outline:3px solid #1084D0}
.cx-msg:not(:empty){margin-top:10px;padding:6px 10px;border-left:6px solid #000080;background:#F0F0F0}.cx-msg.ok{border-color:#006400}.cx-msg.bad{border-color:#C00000}.cx-raw{color:#4A4A4A;overflow-wrap:anywhere}#cx-alpaca .cx-how>.cx-btn{margin-top:10px}
.cx-h{margin:18px 0 8px;font-size:1.15rem}.cx-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,420px),1fr));gap:10px;align-items:start}.cx-grid .cx-card{margin:0}
.cx-auto{display:flex;flex-wrap:wrap;gap:8px}.cx-autoitem{display:flex;gap:10px;align-items:center;background:#fff;border:1px solid #808080;padding:6px 10px}
.cx-safe{display:flex;align-items:center;gap:10px;margin:16px 0}#conn-advanced>summary{cursor:pointer;padding:6px 0;font-size:1rem}
@media(max-width:640px){.cx-hero{flex-wrap:wrap}.cx-hero .cx-btn{width:100%}.cx-head{flex-wrap:wrap}.cx-name{flex-basis:calc(100% - 60px)}.cx-side{flex-direction:row;flex-wrap:wrap;align-items:center;width:100%;max-width:none;text-align:left}.cx-form>*{flex:1 1 100%;text-align:center}}`;

  document.head.append(el('style', { id: 'tw-connect-css' }, CSS));
  build(); paint();
  const scr = TW.screens.connectors, orig = scr.render;
  scr.render = function () { orig.apply(this, arguments); paint(); };
})();
