/* Terminal: the assistant behind the square in the corner. Type or talk to open pages, run features and ask questions.
 * Everything runs on this PC: commands are matched by the rules below, not by an AI service.
 * It never places a trade and never changes keys, the broker or live-trading settings.
 */
(function () {
  'use strict';
  const PAGES = {dashboard: ['dashboard', 'home', 'main page', 'front page'], map: ['map', 'world map'], fleet: ['fleet', 'ships', 'vessels', 'tankers', 'ship list'],
    cargo: ['cargo', 'cargoes'], signals: ['signals', 'signal'], trading: ['trading', 'trades', 'trading desk'], connectors: ['connectors', 'connections', 'data feeds', 'feeds'],
    settings: ['settings', 'options', 'preferences'], markets: ['markets', 'market', 'prices', 'charts', 'chart'], compare: ['compare', 'comparison'], tracker: ['tracker'], news: ['news', 'headlines'], simulation: ['simulation', 'simulations', 'simulator', 'research', 'run simulation']};
  const SYMBOLS = {'CL=F': ['wti', 'crude', 'crude oil', 'oil', 'oil price', 'us oil'], 'BZ=F': ['brent'], USO: ['uso', 'oil fund'], BNO: ['bno', 'brent fund'], XOM: ['xom', 'exxon', 'exxonmobil'], CVX: ['cvx', 'chevron'],
    SHEL: ['shel', 'shell'], BP: ['bp'], TTE: ['tte', 'total', 'totalenergies'], COP: ['cop', 'conoco', 'conocophillips'], OXY: ['oxy', 'occidental'], VLO: ['vlo', 'valero'], MPC: ['mpc', 'marathon'], PSX: ['psx', 'phillips 66'],
    FRO: ['fro', 'frontline'], STNG: ['stng', 'scorpio'], DHT: ['dht'], CMBT: ['cmbt', 'cmb tech', 'euronav', 'eurn'], INSW: ['insw', 'international seaways'], TNK: ['tnk', 'teekay']};
  const RANGES = [['1d', /\b(1d|1 day|one day|today|day)\b/], ['1w', /\b(1w|1 week|one week|week)\b/], ['3m', /\b(3m|3 months?|three months?|quarter)\b/], ['1m', /\b(1m|1 month|one month|month)\b/], ['1y', /\b(1y|1 year|one year|year)\b/]];
  const TOPICS = {opec: ['opec', 'saudi'], conflict: ['conflict', 'war', 'attacks', 'attack'], sanctions: ['sanctions', 'sanction'], stocks: ['inventories', 'inventory', 'stockpiles', 'oil stocks'], outage: ['outages', 'outage', 'pipelines'],
    shipping: ['shipping', 'freight'], demand: ['demand', 'china']};
  const METRICS = {laden_bbl: ['laden', 'oil at sea', 'barrels'], floating_storage: ['floating storage', 'storage'], loadings: ['loadings', 'loading'], laden_speed: ['speed', 'speeds'], aircraft: ['aircraft', 'planes', 'flights'], signal: ['signal']};
  const HELP = ['Open a page:       "open the map", "go to news", "settings"', 'Charts:            "chart Exxon 1 year", "show me Brent this month"', 'Ships:             "track British Moon", "find Front Altair"',
    'News:              "news about OPEC", "read the news"', 'Compare days:      "compare floating storage"', 'Ask:               "price of WTI", "what is the signal", "how much oil is at sea",', '                   "how are the accounts", "status"',
    'Simulation:        "open the simulation", "speed up", "pause the simulation"',     'Practice bot:      "start the bot", "stop the bot"', 'Other:             "refresh", "large text on", "voice on", "clear", "close"', 'I never place trades. For those, use the Paper Desk on the dashboard.'];

  // ---- understanding (pure; tests/test_terminal.py) ----
  function tidy(text) {
    let t = ` ${String(text).toLowerCase().replace(/[’']/g, '').replace(/[^a-z0-9=+% ]+/g, ' ').replace(/\s+/g, ' ')} `;
    let before;
    do {
      before = t;
      t = t.replace(/^ (hey|hi|ok|okay|yo|um|uh|so|and|terminal|please|now|just|can you|could you|would you|will you|i want to|i want you to|i wanna|id like to|lets|let me|you) /, ' ').replace(/ (please|terminal|thanks|thank you|for me|now) $/, ' ');
    } while (t !== before);
    return t.trim();
  }
  const has = (t, w) => ` ${t} `.includes(` ${w} `);
  /** The key whose longest listed word appears in t, so "brent fund" beats "brent". */
  function lookup(table, t) {
    let best = null, size = 0;
    for (const [k, words] of Object.entries(table)) for (const w of words) if (w.length > size && has(t, w)) { best = k; size = w.length; }
    return best;
  }
  const range = t => (RANGES.find(([, re]) => re.test(t)) || [])[0];
  function parse(text) {
    const t = tidy(text), asks = /^(whats|what|how|is|are|tell me|give me|did|do we|does|which)\b/.test(t);
    if (!t) return {do: 'nothing'};
    if (/^(yes|yeah|yep|yup|sure|confirm|do it|go ahead)$/.test(t)) return {do: 'yes'};
    if (/^(no|nope|cancel|never ?mind|dont)$/.test(t)) return {do: 'no'};
    if (/^(help|commands|what can (you|i) (do|say))$/.test(t)) return {do: 'help'};
    if (/^(clear|cls)( (the )?screen)?$/.test(t)) return {do: 'clear'};
    if (/^(close|exit|hide|goodbye|bye|go away)$/.test(t)) return {do: 'close'};
    if (/^(refresh|reload|update)( (the |this )?(page|screen|data))?$/.test(t)) return {do: 'refresh'};
    const sw = t.match(/\b(large|big|bigger) text\b|\b(voice|speech|talking)\b/);
    if (sw && (/\b(on|off|enable|disable|normal|start|stop|mute)\b/.test(t) || sw[1])) return {do: sw[1] ? 'largeText' : 'voice', on: !/\b(off|disable|stop|mute|normal)\b/.test(t)};
    if (/\bbot\b/.test(t)) {
      if (/\b(dont|do not|not|never)\b/.test(t)) return {do: 'unknown', text: t};
      if (/\b(stop|pause|halt|turn off|switch off|kill)\b/.test(t)) return {do: 'bot', action: 'stop'};
      if (!asks && /\b(start|run|resume|turn on|switch on)\b/.test(t)) return {do: 'bot', action: 'start'};
      return {do: 'ask', about: 'accounts'};
    }
    if (/^(buy|sell|short|go long|go short|long)\b|\b(place|enter|make|put in) (a |an |the )?(trade|order)\b|\bshould (i|we) (buy|sell)\b/.test(t)) return {do: 'trade'};
    if (/\b(live|real) (trading|money)\b|\b(api )?keys?\b/.test(t)) return {do: 'hands-off'};
    if (/\b(simulat\w*|speed|faster|slower)\b/.test(t) && !/\b(dont|do not|never)\b/.test(t)) {
      if (/\b(pause|stop|freeze|halt)\b/.test(t)) return {do: 'sim', action: 'pause'};
      if (/\b(resume|unpause|continue|carry on)\b/.test(t)) return {do: 'sim', action: 'resume'};
      const n = t.match(/\b(\d+)\b/);
      if (n && /\b(speed|times|faster|x)\b|\bat \d/.test(t)) return {do: 'sim', action: 'speed', factor: +n[1]};
      if (/\b(faster|speed (\w+ ){0,2}up|speed up)\b/.test(t)) return {do: 'sim', action: 'speed', by: 2};
      if (/\b(slower|slow (\w+ ){0,2}down)\b/.test(t)) return {do: 'sim', action: 'speed', by: 0.5};
    }
    if (/\b(news|headlines?|stories)\b/.test(t)) {
      const about = (t.match(/\b(?:about|on|for|regarding)\b (?:the )?(.+)$/) || [])[1], topic = lookup(TOPICS, about || t);
      return {do: 'news', read: asks || /\b(read|tell)\b/.test(t), ...(topic ? {topic} : about ? {q: about} : {})};
    }
    const ship = t.match(/^(?:track|follow|pin|find|locate|where is|wheres|search for|look up)\b (?:the )?(?:(?:ship|tanker|vessel) )?(?:called |named )?(.+)$/);
    if (ship && !/^(map|tracker|news|fleet)$/.test(ship[1])) return {do: 'ship', name: ship[1]};
    if (/\bcompare\b|\bcomparison\b/.test(t)) return {do: 'compare', metric: lookup(METRICS, t)};
    const symbol = lookup(SYMBOLS, t.replace(/\b(oil at sea|oil on (the )?water|much oil|oil news)\b/g, ' '));
    if (/\b(chart|graph)\b/.test(t) && symbol) return {do: 'chart', symbol, range: range(t)};
    if (/\b(price|worth|trading at|cost)\b/.test(t)) return {do: 'ask', about: 'price', symbol: symbol || 'CL=F'};
    if (/\b(at sea|on (the )?water|how (much|many) (oil|barrels|ships|tankers|vessels)|floating storage|laden)\b/.test(t)) return {do: 'ask', about: 'fleet'};
    if (/\b(accounts?|balance|profit|pnl|portfolio|positions?|money|doing)\b/.test(t)) return {do: 'ask', about: 'accounts'};
    if (asks && /\bsignals?\b/.test(t)) return {do: 'ask', about: 'signal'};
    if (/\b(status|running|working|connected|online)\b/.test(t)) return {do: 'ask', about: 'status'};
    if (asks && symbol) return {do: 'ask', about: 'price', symbol};
    const target = t.replace(/^(open|show|go|take|bring|navigate|switch|jump|pull|see|view|launch|display)( me| us)?( up)?( back)?( to)?\b/, '').replace(/\b(the|a|my|our|page|screen|tab|up)\b/g, ' ').replace(/\s+/g, ' ').trim();
    const page = Object.keys(PAGES).find(k => PAGES[k].includes(target));
    if (page) return {do: 'open', page};
    if (symbol && (target !== t || SYMBOLS[symbol].includes(target.replace(/ \d?.*$/, '')) || target === '')) return {do: 'chart', symbol, range: range(t)};
    const loose = target !== t && lookup(PAGES, target);
    return loose ? {do: 'open', page: loose} : {do: 'unknown', text: t};
  }
  /** Best ship for a spoken name: exact, then starts with, then contains, then the most similar spelling. */
  function matchShip(name, ships) {
    const key = s => String(s || '').toLowerCase().replace(/[^a-z0-9]/g, ''), want = key(name);
    if (!want) return [];
    const by = test => ships.filter(v => test(key(v.name), String(v.mmsi)));
    for (const found of [by((n, m) => n === want || m === want), by(n => n.startsWith(want)), by(n => n.includes(want))]) if (found.length) return found;
    const pairs = s => { const m = new Map(); for (let i = 0; i < s.length - 1; i++) { const p = s.slice(i, i + 2); m.set(p, (m.get(p) || 0) + 1); } return m; };
    const a = pairs(want);
    const score = n => { const b = pairs(n); let same = 0; for (const [p, c] of a) same += Math.min(c, b.get(p) || 0); return 2 * same / Math.max(1, want.length + n.length - 2); };
    const top = ships.map(v => [score(key(v.name)), v]).sort((x, y) => y[0] - x[0])[0];
    return top && top[0] >= 0.6 ? [top[1]] : [];
  }
  if (typeof module === 'object' && module.exports) { module.exports = {parse, tidy, matchShip}; return; }

  // ---- window ----
  const CSS = `#tw-term-btn{position:fixed;right:18px;bottom:44px;z-index:600;width:48px;height:48px;background:#000;color:var(--phosphor,#33FF33);border:2px solid;border-color:#fff #808080 #808080 #fff;font:bold 20px/1 "Courier New","Lucida Console",monospace;cursor:pointer;padding:0;border-radius:0}
#tw-term-btn:active{border-color:#808080 #fff #fff #808080}#tw-term-btn:focus-visible,#tw-term button:focus-visible{outline:1px dotted var(--phosphor,#33FF33);outline-offset:-5px}
#tw-term{position:fixed;right:18px;bottom:44px;z-index:601;width:min(620px,calc(100vw - 36px));height:min(400px,calc(100vh - 90px));display:flex;flex-direction:column;background:#000;color:var(--phosphor,#33FF33);border:2px solid;border-color:#fff #808080 #808080 #fff;font:1rem/1.45 "Courier New","Lucida Console",monospace}
#tw-term[hidden]{display:none}
.tw-term-bar{display:flex;align-items:center;gap:6px;background:#000080;color:#fff;padding:3px 4px 3px 8px;font:bold 1rem Tahoma,Verdana,sans-serif}.tw-term-bar span{flex:1}
.tw-term-bar button{min-width:26px;height:24px;background:#C0C0C0;color:#000;border:2px solid;border-color:#fff #808080 #808080 #fff;font:bold 13.5px Tahoma,Verdana,sans-serif;cursor:pointer;padding:0 6px;border-radius:0}
.tw-term-out{flex:1;overflow-y:auto;padding:10px;white-space:pre-wrap;overflow-wrap:anywhere}.tw-term-out .me{color:#fff}.tw-term-out .bad{color:#FFB000}
.tw-term-in{display:flex;align-items:center;gap:8px;border-top:1px solid var(--green,#008000);padding:6px 10px}
#tw-term .tw-term-in input{flex:1;min-width:0;height:auto;background:#000;color:#fff;border:0;outline:0;font:inherit;caret-color:var(--phosphor,#33FF33);padding:4px 0;box-shadow:none}
.tw-term-yn{display:flex;gap:8px;margin:4px 0}.tw-term-in button,.tw-term-yn button{background:#000;color:var(--phosphor,#33FF33);border:1px solid var(--phosphor,#33FF33);font:inherit;padding:3px 12px;cursor:pointer;border-radius:0}.tw-term-in button.on{background:var(--phosphor,#33FF33);color:#000}`;
  const el = (tag, attrs, ...kids) => { const e = document.createElement(tag); for (const [k, v] of Object.entries(attrs || {})) k.startsWith('on') ? e.addEventListener(k.slice(2), v) : e.setAttribute(k, v); e.append(...kids); return e; };
  const store = {get: k => { try { return localStorage.getItem(k); } catch { return null; } }, set: (k, v) => { try { localStorage.setItem(k, v); } catch { /* private window */ } }};
  const past = [];
  let ui = null, at = 0, pending = null, speaking = store.get('tw.term.voice') === '1', listening = null;

  async function get(url, body) {
    const r = await fetch(url, body && {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)});
    const d = await r.json().catch(() => null);
    if (!r.ok) throw new Error(d && typeof d.detail === 'string' ? d.detail : `the app answered ${r.status}`);
    return d;
  }
  function print(text, cls) {
    ui.out.append(el('div', cls ? {class: cls} : {}, text));
    while (ui.out.childElementCount > 300) ui.out.firstChild.remove();
    ui.out.scrollTop = ui.out.scrollHeight;
  }
  function say(text, opts) {
    print(text, opts && opts.bad ? 'bad' : '');
    if (!speaking || !window.speechSynthesis || (opts && opts.quiet)) return;
    speechSynthesis.cancel();
    const u = new SpeechSynthesisUtterance(text), local = speechSynthesis.getVoices().filter(v => v.localService && /^en/i.test(v.lang));
    if (local.length) { u.voice = local[0]; speechSynthesis.speak(u); }  // only voices that live on this PC
  }
  /** Yes and No buttons: one-word answers are the ones speech recognition gets wrong most. */
  function choose() {
    const row = el('div', {class: 'tw-term-yn'}, ...['Yes', 'No'].map(t => el('button', {type: 'button', onclick: () => { row.remove(); run(t); }}, t)));
    ui.ask = row; ui.out.append(row); ui.out.scrollTop = ui.out.scrollHeight;
  }
  const go = page => window.TW.navigate(page);
  const ready = page => !!(window.TWScreens && window.TWScreens[page]);
  const big = n => n >= 1e9 ? `${(n / 1e9).toFixed(2)} billion` : n >= 1e6 ? `${(n / 1e6).toFixed(1)} million` : Math.round(n).toLocaleString('en-US');
  const usd = n => `${n < 0 ? '-' : ''}$${Math.abs(Math.round(n)).toLocaleString('en-US')}`;
  const nameOf = s => ({'CL=F': 'WTI crude', 'BZ=F': 'Brent crude', XOM: 'Exxon', CVX: 'Chevron', SHEL: 'Shell', COP: 'ConocoPhillips', OXY: 'Occidental', VLO: 'Valero', FRO: 'Frontline'})[s] || s;
  const status = () => get('/api/status');
  const madeUp = async () => (await status()).data_mode === 'live' ? '' : ' (The app is not fully on live data, so this may be made up.)';

  const ANSWERS = {
    async price(c) {
      const d = await get(`/api/prices?symbol=${encodeURIComponent(c.symbol)}&limit=1`), p = d.latest;
      say(p ? `${nameOf(c.symbol)} is at ${p.close.toFixed(2)} dollars, as of ${p.ts.slice(0, 16).replace('T', ' ')} UTC.${await madeUp()}` : `I have no price for ${nameOf(c.symbol)} yet.`);
    },
    async fleet() {
      const d = await get('/api/cargo/summary'), f = d.fleet || {};
      say(d.vessels_with_estimate ? `${d.by_state.laden} of ${d.vessels_with_estimate} tankers are loaded, carrying about ${big(d.laden_bbl)} barrels.${f.floating_storage_bbl == null ? '' : ` Floating storage is about ${big(f.floating_storage_bbl)} barrels.`}${await madeUp()}` : 'I have no cargo estimates yet.');
    },
    async signal() {
      const s = (await get('/api/signals?limit=1')).latest;
      say(s ? `The signal reads ${s.direction}, at ${s.value.toFixed(2)} on a scale from minus 1 to plus 1. That is a reading, not advice.${await madeUp()}` : 'There is no signal yet.');
    },
    async accounts() {
      const p = await get('/api/trading/portfolio'), list = await get('/api/trading/accounts').catch(() => null);
      const rows = Array.isArray(list) ? list : (list && list.accounts) || [];
      say(`${rows.length ? rows.map(a => `${a.account}: ${usd(a.equity)}, ${usd(a.day_pnl || 0)} today`).join('. ') : `The ${p.broker} account holds ${usd(p.equity)}, ${usd(p.daily_pnl)} today, with ${p.positions.length} open position${p.positions.length === 1 ? '' : 's'}`}. The bot is ${p.halted ? `halted: ${p.halt_reason}` : p.bot_running ? 'running' : 'stopped'}.`);
    },
    async status() {
      const s = await status(), on = s.connectors.filter(c => c.state === 'live').map(c => c.name), bad = s.connectors.filter(c => c.state === 'error' || c.state === 'degraded').map(c => c.name);
      say(`Data mode: ${s.data_mode}. Receiving: ${on.join(', ') || 'nothing yet'}.${bad.length ? ` Having trouble: ${bad.join(', ')}.` : ''}`);
    }
  };
  const ACTIONS = {
    nothing() {},
    help() { print(HELP.join('\n')); },
    clear() { ui.out.replaceChildren(); },
    close,
    refresh() { const s = window.TW.screens[(location.hash || '#dashboard').slice(1)]; if (s && s.refresh) s.refresh(); say('Refreshed.'); },
    largeText(c) { window.TW.setLargeText(c.on, true); say(`Large text ${c.on ? 'on' : 'off'}.`); },
    voice(c) { speaking = c.on; store.set('tw.term.voice', c.on ? '1' : '0'); if (!c.on && window.speechSynthesis) speechSynthesis.cancel(); say(c.on ? 'I will read my answers out loud.' : 'I will stay quiet.'); },
    open(c) { go(c.page); say(`Opening ${c.page}.`); },
    chart(c) {
      if (!ready('markets')) return say('The Markets screen is not installed in this build.', {bad: true});
      window.TWScreens.markets.show({symbol: c.symbol, range: c.range}); go('markets');
      say(`Here is ${nameOf(c.symbol)}.`);
    },
    compare(c) {
      if (!ready('compare')) return say('The Compare screen is not installed in this build.', {bad: true});
      if (c.metric) window.TWScreens.compare.show(c.metric);
      go('compare'); say('Opening compare.');
    },
    async news(c) {
      if (!ready('news')) return say('The News screen is not installed in this build.', {bad: true});
      const want = {topic: c.topic || '', q: c.q || ''};
      window.TWScreens.news.show(want); go('news');
      const d = await get(`/api/news?hours=48${want.topic ? `&topic=${want.topic}` : ''}&q=${encodeURIComponent(want.q)}`);
      const about = c.topic || c.q ? ` about ${c.topic || c.q}` : '';
      if (!d.stories.length) return say(`No stories${about} in the last two days.${d.enabled ? '' : ' The news reader only runs on live data.'}`);
      say(`${d.stories.length} ${d.stories.length === 1 ? 'story' : 'stories'}${about} in the last two days.${c.read ? ` The latest: ${d.stories.slice(0, 3).map(s => s.title).join('. ')}.` : ''}${d.stale ? ' This list may be out of date.' : ''}`);
    },
    async ship(c) {
      if (!ready('tracker')) return say('The Tracker screen is not installed in this build.', {bad: true});
      const list = await get('/api/vessels?limit=5000'), found = matchShip(c.name, list), v = found[0];
      if (!v) return say(`I cannot find a ship called ${c.name}.`, {bad: true});
      if (found.length > 1) return say(`${found.length} ships match ${c.name}: ${found.slice(0, 5).map(x => x.name).join(', ')}${found.length > 5 ? ' and more' : ''}. Say the full name.`);
      const ok = window.TWScreens.tracker.pin(v.mmsi, {name: v.name, cls: v.vessel_class});
      go('tracker');
      say(ok ? `Tracking ${v.name}, ${v.state === 'laden' ? 'loaded' : v.state || 'cargo unknown'}${v.destination ? `, heading for ${v.destination}` : ''}.` : 'You can track six ships at a time. Remove one on this page first.', {bad: !ok});
    },
    async sim(c) {
      let s;
      try { s = await get('/api/sim/status'); } catch (e) { return say('Simulation controls are not available in this build.', {bad: true}); }
      go('simulation');
      if (c.action !== 'speed') {
        await get('/api/sim/pause', {paused: c.action === 'pause'});
        return say(`The simulated fleet is ${c.action === 'pause' ? 'paused' : 'running'}.`);
      }
      const want = Math.max(1, Math.min(600, Math.round(c.factor || s.factor * c.by)));
      await get('/api/sim/speed', {factor: want});
      say(`The simulated fleet now runs at x${want}: ${want} minutes of fleet time each second.`);
    },
    async bot(c) {
      const p = await get('/api/trading/portfolio');
      if (p.broker !== 'paper') return say('The bot is not on the practice account, so I will not touch it. Use the Trading page.', {bad: true});
      if (p.bot_running === (c.action === 'start')) return say(`The bot is already ${p.bot_running ? 'running' : 'stopped'}.`);
      pending = async () => {
        if ((await get('/api/trading/portfolio')).broker !== 'paper') return say('The bot is no longer on the practice account, so I left it alone.', {bad: true});
        await get(`/api/trading/bot/${c.action}`, {}); say(`The practice bot is ${c.action === 'start' ? 'running' : 'stopped'}.`);
      };
      say(`${c.action === 'start' ? 'Start' : 'Stop'} the practice bot?`);
      choose();
    },
    trade() { go('dashboard'); say('I do not place trades or say what to buy. You can place practice trades yourself on the dashboard.'); },
    'hands-off'() { go('settings'); say('I do not change keys or live trading. Those are on the Settings page, for you to change by hand.'); },
    ask(c) { return ANSWERS[c.about](c); },
    unknown(c) { say(`I did not understand "${c.text}". Type help to see what I can do.`, {bad: true}); }
  };

  async function run(text) {
    if (!text.trim()) return;
    print(`> ${text.trim()}`, 'me');
    past.push(text.trim()); at = past.length;
    const c = parse(text), waiting = pending;
    pending = null;  // a yes only ever answers the question just before it
    if (ui.ask) { ui.ask.remove(); ui.ask = null; }
    try {
      if (c.do === 'yes') return waiting ? await waiting() : say('There is nothing to confirm.');
      if (c.do === 'no') return say(waiting ? 'Cancelled.' : 'Okay.');
      await ACTIONS[c.do](c);
    } catch (e) { say(`That did not work: ${e.message}.`, {bad: true}); }
  }
  async function talk() {
    if (listening) { listening.abort(); return; }
    const voice = window.TWVoiceInput;
    if (!voice) return say('Voice is not installed in this build yet. You can type instead.', {bad: true});
    if (window.speechSynthesis) speechSynthesis.cancel();
    const mine = listening = new AbortController();
    ui.talk.classList.add('on'); ui.talk.textContent = 'STOP';
    try {
      const s = await voice.status();
      if (!s.installed) return say(s.message, {bad: true});
      if (!s.ready) {
        pending = async () => { print('Downloading the speech model…'); const line = ui.out.lastChild; await voice.setup(p => { line.textContent = p.state === 'unpacking' ? 'Unpacking the speech model…' : `Downloading the speech model… ${p.percent}%`; }); say('Voice is ready. Press TALK and speak.'); };
        say('Voice needs a one-time download of about 108 MB. Your speech never leaves this PC. Download it?', {quiet: true});
        return choose();
      }
      print('Listening…');
      const text = await voice.listen({signal: mine.signal, onState: st => { if (st === 'hearing') ui.talk.textContent = 'HEARING'; else if (st === 'thinking') ui.talk.textContent = 'THINKING'; }});
      if (mine.signal.aborted) return;
      if (text) await run(text); else print('I did not hear anything.');
    } catch (e) { if (!mine.signal.aborted) say(e.message, {bad: true}); }
    finally { listening = null; ui.talk.classList.remove('on'); ui.talk.textContent = 'TALK'; }
  }
  function open() {
    ui.box.hidden = false; ui.btn.hidden = true; ui.btn.setAttribute('aria-expanded', 'true');
    if (!ui.out.childElementCount) print('TERMINAL ready. Type a command, or press TALK and speak.\nTry "open the map", "price of Brent" or "help".');
    ui.input.focus();
  }
  function close() {
    if (listening) listening.abort();
    if (window.speechSynthesis) speechSynthesis.cancel();
    pending = null;
    ui.box.hidden = true; ui.btn.hidden = false; ui.btn.setAttribute('aria-expanded', 'false'); ui.btn.focus();
  }
  function start() {
    document.head.append(el('style', {}, CSS));
    const input = el('input', {type: 'text', 'aria-label': 'Command', autocomplete: 'off', spellcheck: 'false', maxlength: '200', onkeydown: e => {
      if (e.key === 'Enter') { const v = input.value; input.value = ''; run(v); }
      else if (e.key === 'ArrowUp' || e.key === 'ArrowDown') { at = Math.max(0, Math.min(past.length, at + (e.key === 'ArrowUp' ? -1 : 1))); input.value = past[at] || ''; e.preventDefault(); }
      else if (e.key === 'Escape') close();
      e.stopPropagation();  // the app's own one-key shortcuts must not fire while typing here
    }});
    const out = el('div', {class: 'tw-term-out', role: 'log', 'aria-live': 'polite', tabindex: '0'}), talkBtn = el('button', {type: 'button', onclick: talk}, 'TALK');
    const box = el('section', {id: 'tw-term', role: 'dialog', 'aria-label': 'Terminal'}, el('div', {class: 'tw-term-bar'}, el('span', {}, 'Terminal'), el('button', {type: 'button', 'aria-label': 'Close Terminal', onclick: close}, '✕')),
      out, el('div', {class: 'tw-term-in'}, el('span', {'aria-hidden': 'true'}, 'C:\\>'), input, talkBtn));
    box.hidden = true;
    const btn = el('button', {id: 'tw-term-btn', type: 'button', title: 'Terminal: type or talk to the app', 'aria-label': 'Open Terminal', 'aria-expanded': 'false', onclick: open}, '>_');
    ui = {box, out, input, talk: talkBtn, btn};
    document.body.append(btn, box);
  }
  window.TWTerminal = {open: () => open(), close: () => close(), run: t => { open(); return run(t); }, parse};
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start); else start();
})();
