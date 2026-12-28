/* Dashboard "Paper Desk" card: practice trades only. Registers through TW.registerDashboardCard('paperdesk', render).
 * Every order carries origin 'dashboard', which the server forces onto the paper broker; the card also refuses to
 * send when the account it is showing belongs to any other broker.
 */
(function () {
  'use strict';
  const SYMBOLS = ['USO', 'BNO'];  // oil funds bought with cash: the only choices here that can never take an account below zero
  const MULTIPLIER = {'CL=F': 1000, 'BZ=F': 1000, 'MCL=F': 100};
  const NAMES = {donald: 'Donald', jeffrey: 'Jeffrey', bot: 'Signal bot'};
  const STORE = 'tankerwatch.paperdesk.account', POLL_MS = 15000;
  const CSS = `.tw-pd{color:#000;font:1rem/1.45 Tahoma,Verdana,"MS Sans Serif","Segoe UI",sans-serif;display:flex;flex-direction:column;gap:9px;padding:9px;background:#F0F0F0}
.tw-pd *{box-sizing:border-box;border-radius:0}.tw-pd [hidden]{display:none!important}
.tw-pd-row{display:flex;flex-wrap:wrap;align-items:end;gap:8px 10px}
.tw-pd label{display:flex;flex-direction:column;gap:2px}
.tw-pd select,.tw-pd input{font:inherit;color:#000;background:#fff;border:2px solid;border-color:#808080 #fff #fff #808080;padding:3px 5px;height:auto;line-height:1.3}
.tw-pd input{width:84px}
.tw-pd button{font:inherit;color:#000;background:#C0C0C0;border:2px solid;border-color:#fff #808080 #808080 #fff;padding:4px 13px;cursor:pointer}
.tw-pd button:active,.tw-pd button.on{border-color:#808080 #fff #fff #808080;background:#DFDFDF}
.tw-pd button:disabled{color:#4A4A4A;text-shadow:1px 1px 0 #fff;cursor:default}
.tw-pd button.buy,.tw-pd button.sell{font-weight:bold;min-width:74px}
.tw-pd button.buy:enabled{color:#004C00}.tw-pd button.sell:enabled{color:#A00000}
.tw-pd :focus-visible{outline:1px dotted #000;outline-offset:-4px}
.tw-pd-tag{background:#FFB000;font-weight:bold;padding:2px 8px}
.tw-pd-accts{display:grid;grid-template-columns:repeat(auto-fit,minmax(128px,1fr));gap:6px}
.tw-pd-accts button{text-align:left;padding:6px 9px}.tw-pd-accts b{display:block}
.tw-pd .num{font-family:"Courier New","Lucida Console",monospace;white-space:nowrap}
.tw-pd .up{color:#004C00}.tw-pd .down{color:#A00000}
.tw-pd table{width:100%;border-collapse:collapse;background:#fff}.tw-pd-x{overflow-x:auto}
.tw-pd th,.tw-pd td{border:1px solid #808080;padding:4px 7px;text-align:left}.tw-pd th{background:#C0C0C0}
.tw-pd td.num,.tw-pd th.num{text-align:right}
.tw-pd-msg{min-height:20px}.tw-pd-msg.bad{color:#A00000;font-weight:bold}.tw-pd .muted{color:#4A4A4A}`;

  // ---- pure helpers (tests/test_paperdesk.py) ----
  const finite = v => typeof v === 'number' && isFinite(v);
  function money(v, sign) {
    if (!finite(v)) return '–';
    const r = Math.round(v);
    return `${r < 0 ? '-' : sign && r > 0 ? '+' : ''}$${Math.abs(r).toLocaleString('en-US')}`;
  }
  /** Whole contracts for futures; ETFs may be whole shares too. Returns a number or an error text. */
  function parseQty(text) {
    const n = Number(String(text).trim());
    if (!String(text).trim() || !Number.isInteger(n) || n < 1) return 'Enter a whole number of 1 or more.';
    return n > 100000 ? 'That is more than this desk allows (100,000).' : n;
  }
  const describe = q => !q ? 'flat' : `${q > 0 ? 'long' : 'short'} ${Math.abs(q)}`;
  function preview(symbol, held, qty, price) {
    const unit = MULTIPLIER[symbol] ? (qty === 1 ? 'contract' : 'contracts') : (qty === 1 ? 'share' : 'shares');
    const worth = finite(price) ? `, worth about ${money(qty * price * (MULTIPLIER[symbol] || 1))}` : '';
    return `${qty} ${unit}${worth}. You are ${describe(held)}; buying makes you ${describe(held + qty)}${held >= qty ? `, selling ${describe(held - qty)}` : ''}.`;
  }
  const rows = (data, key) => Array.isArray(data) ? data : data && Array.isArray(data[key]) ? data[key] : [];
  const newest = (list, n) => [...list].sort((a, b) => Date.parse(b.ts) - Date.parse(a.ts)).slice(0, n);
  const isPaper = p => !!p && p.broker === 'paper';
  const worth = (symbol, qty, price) => Math.abs(qty) * price * (MULTIPLIER[symbol] || 1);
  /** Founders' rules: never borrow, never go below zero. So funds only, never sold short, all worth at most the account.
   *  Returns why the trade is refused, or null. Trades that only shrink a position are always allowed. */
  function refuse(symbol, side, qty, positions, equity, price) {
    const at = positions.find(x => x.symbol === symbol), held = at ? at.qty : 0, next = held + (side === 'buy' ? qty : -qty);
    if (held * next >= 0 && Math.abs(next) <= Math.abs(held)) return null;
    if (!SYMBOLS.includes(symbol)) return `${symbol} can lose more than the account holds, so this desk only closes it.`;
    if (next < 0) return `Selling more ${symbol} than you own would mean borrowing shares.`;
    if (!finite(price) || price <= 0 || !finite(equity)) return 'Waiting for a price to check the no-borrowing rule.';
    const others = positions.filter(x => x.symbol !== symbol && x.qty);
    if (others.some(x => !finite(x.market_price))) return 'Waiting for a price to check the no-borrowing rule.';
    const total = others.reduce((sum, x) => sum + worth(x.symbol, x.qty, x.market_price), worth(symbol, next, price));
    return total > equity + 0.005 ? `That would bring this account to ${money(total)} of positions with only ${money(equity)} in it. No borrowing.` : null;
  }
  const helpers = {refuse, money, parseQty, describe, preview, rows, newest, isPaper};
  if (typeof module === 'object' && module.exports) { module.exports = helpers; return; }

  // ---- card ----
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
  async function call(url, body) {
    const r = await fetch(url, body && {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)});
    const data = await r.json().catch(() => null);
    if (!r.ok) throw new Error(data && typeof data.detail === 'string' ? data.detail : `Request failed (${r.status})`);
    return data;
  }
  const tone = v => !finite(v) || Math.round(v) === 0 ? '' : v > 0 ? 'up' : 'down';
  const clock = ts => { const d = new Date(ts); return isNaN(d) ? '–' : d.toISOString().slice(5, 16).replace('T', ' '); };
  const recall = () => { try { return localStorage.getItem(STORE); } catch { return null; } };
  const remember = v => { try { localStorage.setItem(STORE, v); } catch { /* private window */ } };
  const live = new Set();

  function render(el) {
    if (!document.getElementById('tw-paperdesk-css')) document.head.append(h('style', {id: 'tw-paperdesk-css'}, CSS));
    const s = {el, account: recall() || 'donald', accounts: [], portfolio: null, fills: [], botNote: '', marks: {}, busy: false, req: 0, timer: 0, soon: 0};
    const saved = window.TW && window.TW.config && window.TW.config.trading && window.TW.config.trading.instrument;
    s.tiles = h('div', {class: 'tw-pd-accts', role: 'group', 'aria-label': 'Practice account'});
    s.symbol = h('select', {onchange: () => { mark(); draw(); }}, SYMBOLS.map(x => h('option', {value: x, selected: x === (SYMBOLS.includes(saved) ? saved : 'USO')}, x)));
    s.qty = h('input', {type: 'number', min: 1, step: 1, value: 1, inputmode: 'numeric', oninput: () => draw()});
    s.buy = h('button', {type: 'button', class: 'buy', onclick: () => send('buy')}, 'BUY');
    s.sell = h('button', {type: 'button', class: 'sell', onclick: () => send('sell')}, 'SELL');
    s.preview = h('div', {class: 'muted'});
    s.msg = h('div', {class: 'tw-pd-msg', role: 'status'});
    s.handoff = h('button', {type: 'button', class: 'tw-ho-small tw-ho-open', hidden: true, title: 'Opens your broker\'s page for this symbol in a new tab. You type the amount there.', onclick: () => { if (window.TW && window.TW.handoff && s.lastFill) window.TW.handoff.open(s.lastFill); }}, 'Do the same in my broker');
    s.position = h('div');
    s.bot = h('button', {type: 'button', onclick: toggleBot});
    s.botText = h('span', {class: 'muted'}); s.botBriefText = h('div', {class: 'muted'});
    s.resetHalt = h('button', {type: 'button', hidden: true, onclick: resetHalt}, 'Reset zero halt');
    s.fillRows = h('tbody');
    el.replaceChildren(h('section', {class: 'tw-pd', 'aria-label': 'Paper Desk'},
      h('div', {class: 'tw-pd-row'}, h('span', {class: 'tw-pd-tag'}, 'PRACTICE MONEY'), h('span', {class: 'muted'}, 'No order from this card can reach a real broker.')),
      s.tiles,
      h('div', {class: 'tw-pd-row'}, h('label', {}, 'Instrument', s.symbol), h('label', {}, 'Quantity', s.qty), s.buy, s.sell),
      s.preview, h('div', {class: 'tw-pd-row'}, s.msg, s.handoff), s.position,
      h('div', {class: 'tw-pd-x'}, h('table', {}, h('thead', {}, h('tr', {}, ['Time (UTC)', 'Trade', 'Price', 'Fee'].map((t, i) => h('th', {class: i > 1 ? 'num' : null}, t)))), s.fillRows)),
      h('div', {class: 'tw-pd-row'}, s.bot, s.resetHalt, s.botText), s.botBriefText));

    const say = (text, bad) => { s.msg.textContent = text; s.msg.classList.toggle('bad', !!bad); };
    const held = () => { const p = rows(s.portfolio, 'positions').find(x => x.symbol === s.symbol.value); return p ? p.qty : 0; };
    const refusal = (side, qty) => refuse(s.symbol.value, side, qty, rows(s.portfolio, 'positions'), s.portfolio.equity, s.marks[s.symbol.value]);
    const alive = () => { if (el.contains(s.tiles)) return true; stop(); return false; };
    function stop() { clearInterval(s.timer); clearTimeout(s.soon); live.delete(s); }

    function draw() {
      const p = s.portfolio, paper = isPaper(p), qty = parseQty(s.qty.value), name = NAMES[s.account] || s.account;
      s.tiles.replaceChildren(...s.accounts.map(a => h('button', {type: 'button', class: a.account === s.account ? 'on' : null, 'aria-pressed': String(a.account === s.account),
        onclick: () => { s.account = a.account; remember(a.account); s.portfolio = null; s.fills = []; say(''); draw(); load(); }},
        h('b', {}, NAMES[a.account] || a.account), h('span', {class: 'num'}, money(a.equity)), ' ', h('span', {class: `num ${tone(a.day_pnl)}`}, `${money(a.day_pnl, true)} today`))));
      const manual = s.account !== 'bot';
      for (const x of rows(p, 'positions')) {  // an old position elsewhere can still be closed from here
        if (x.qty && ![...s.symbol.options].some(o => o.value === x.symbol)) s.symbol.append(h('option', {value: x.symbol}, x.symbol));
      }
      const off = s.busy || !paper || !manual || typeof qty === 'string', why = off ? {} : {buy: refusal('buy', qty), sell: refusal('sell', qty)};
      s.buy.disabled = off || !!why.buy; s.sell.disabled = off || !!why.sell;
      s.preview.textContent = !p ? '' : !paper ? `This account uses the ${p.broker || 'unknown'} broker, so trading from this card is off.`
        : !manual ? 'The signal bot trades this account by itself. Pick Donald or Jeffrey to place a trade.'
        : typeof qty === 'string' ? qty : [`Cash to spend: ${money(p.cash)}.`, preview(s.symbol.value, held(), qty, s.marks[s.symbol.value]),
          why.buy && why.buy === why.sell ? why.buy : [why.buy && `Buy is off: ${why.buy}`, why.sell && `Sell is off: ${why.sell}`].filter(Boolean).join(' ')].filter(Boolean).join(' ');
      const open = rows(p, 'positions').filter(x => x.qty);
      s.position.replaceChildren(!p ? 'Loading the account…' : !open.length ? `${name} has no open positions.` : h('div', {class: 'tw-pd-x'}, h('table', {},
        h('thead', {}, h('tr', {}, ['Open position', 'Average', 'Now', 'Profit / loss'].map((t, i) => h('th', {class: i ? 'num' : null}, t)))),
        h('tbody', {}, open.map(x => h('tr', {}, h('td', {}, `${x.symbol} ${describe(x.qty)}`), h('td', {class: 'num'}, x.avg_price.toFixed(2)),
          h('td', {class: 'num'}, x.market_price.toFixed(2)), h('td', {class: `num ${tone(x.unrealized_pnl)}`}, money(x.unrealized_pnl, true))))))));
      s.fillRows.replaceChildren(...(s.fills.length ? s.fills.map(f => h('tr', {}, h('td', {class: 'num'}, clock(f.ts)), h('td', {}, `${f.side === 'buy' ? 'Bought' : 'Sold'} ${f.qty} ${f.symbol}`),
        h('td', {class: 'num'}, f.price.toFixed(2)), h('td', {class: 'num'}, `$${(f.commission || 0).toFixed(2)}`))) : [h('tr', {}, h('td', {colspan: 4}, `No trades by ${name} yet.`))]));
      const b = s.botState;
      s.bot.disabled = s.busy || !b || !isPaper(b);
      s.bot.textContent = b && b.bot_running ? 'Stop bot' : 'Start bot';
      s.botText.textContent = !b ? '' : b.halted ? `Bot halted: ${b.halt_reason || 'risk limit reached'}` : `Bot is ${b.bot_running ? 'running' : 'stopped'}.${s.botNote ? ` Last decision: ${s.botNote}.` : ''}`;
      s.botBriefText.textContent = b && !b.halted && s.botBrief ? `Data check: ${s.botBrief}` : '';
      const zero = !!(b && b.zero_halted) || !!(p && p.zero_halted);  // R4: only a founder clears it, from here, after confirming
      s.resetHalt.hidden = !zero; s.resetHalt.disabled = s.busy || !zero;
    }

    async function load() {
      if (!alive()) return;
      const id = ++s.req, acct = encodeURIComponent(s.account);
      try {
        const [accounts, portfolio, fills, bot, orders, brief] = await Promise.all([call('/api/trading/accounts'), call(`/api/trading/portfolio?account=${acct}`),
          call(`/api/trading/fills?account=${acct}`), call('/api/trading/portfolio?account=bot'), call('/api/trading/orders?account=bot'),
          call('/api/trading/briefing').catch(() => null)]);
        if (id !== s.req || !alive()) return;
        s.accounts = rows(accounts, 'accounts'); s.portfolio = portfolio; s.fills = newest(rows(fills, 'fills'), 5); s.botState = bot;
        const last = newest(rows(orders, 'orders'), 1)[0];
        const plain = window.TW && window.TW.plainOrderNote ? window.TW.plainOrderNote(last) : (last && last.note);
        s.botNote = last ? (plain && plain !== '—' ? plain : `${last.side} ${last.qty} ${last.symbol} (${last.status})`) : '';
        s.botBrief = brief && typeof brief.summary === 'string' ? brief.summary : '';
        for (const x of rows(portfolio, 'positions')) if (x.market_price) s.marks[x.symbol] = x.market_price;
        if (s.failed) { s.failed = false; say(''); }
      } catch (e) { if (id === s.req) { s.failed = true; say(`Could not load the practice accounts. ${e.message}`, true); } }
      draw(); mark();
    }
    async function mark() {  // the no-borrowing check needs a price, so without one the buttons stay off
      const sym = s.symbol.value;
      if (s.marks[sym]) return;
      try { const d = await call(`/api/prices?symbol=${encodeURIComponent(sym)}`), last = newest([...rows(d, 'points'), ...rows(Array.isArray(d) ? null : d, 'prices')], 1)[0]; if (last && !s.marks[sym]) { s.marks[sym] = last.close; draw(); } } catch { /* tried again with the next refresh */ }
    }
    async function send(side) {
      const qty = parseQty(s.qty.value), symbol = s.symbol.value, account = s.account;
      if (s.busy || typeof qty === 'string' || !isPaper(s.portfolio) || account === 'bot' || refusal(side, qty)) return;
      s.busy = true; say('Sending…'); draw();
      try {
        const o = await call('/api/trading/order', {symbol, side, qty, type: 'market', origin: 'dashboard', account});
        const ok = o && (o.status === 'filled' || o.status === 'partial');
        const text = `${side === 'buy' ? 'Buy' : 'Sell'} ${qty} ${symbol} for ${NAMES[account] || account}`;
        say(o && o.status === 'rejected' ? `${text} was refused. ${o.note || ''}` : ok ? `${text}: ${o.status}.` : `${text}: sent, not filled yet.`, o && o.status === 'rejected');
        s.lastFill = ok ? (o.id ? {order_id: o.id} : {symbol, side, qty}) : null; s.handoff.hidden = !(ok && window.TW && window.TW.handoff);
      } catch (e) { say(`The order was not confirmed. ${e.message} Check the trades below before trying again.`, true); }
      s.busy = false;
      await load();
    }
    async function toggleBot() {
      if (s.busy || !isPaper(s.botState)) return;
      s.busy = true; draw();
      try { await call(`/api/trading/bot/${s.botState.bot_running ? 'stop' : 'start'}`, {}); say(''); } catch (e) { say(`The bot did not change. ${e.message}`, true); }
      s.busy = false;
      await load();
    }
    async function resetHalt() {  // R4 founder reset: confirm dialog, then the acknowledgement the server insists on
      if (s.busy) return;
      const ask = window.TW && window.TW.confirm ? window.TW.confirm('Reset zero halt', 'Every account hit the R4 stop (equity at zero or cash below zero): positions were closed and every order is refused. Clear the halt? The accounts stay as they are and the bot stays stopped until you start it again. Only a founder should do this, after understanding why it happened.', 'Reset', 'warning')
        : Promise.resolve(window.confirm('Clear the R4 zero halt? Positions were already closed; the bot stays stopped.'));
      if (!(await ask)) return;
      s.busy = true; say('Resetting…'); draw();
      try { await call('/api/trading/reset_halt', {confirm: 'RESET', note: 'Paper Desk reset button'}); say('Zero halt cleared. Start the bot again when you are ready.'); }
      catch (e) { say(`The halt was not cleared. ${e.message}`, true); }
      s.busy = false;
      await load();
    }
    s.message = (topic, data) => {
      if (!alive()) return;
      if (topic === 'price' && data && [...s.symbol.options].some(o => o.value === data.symbol)) { s.marks[data.symbol] = data.close; if (data.symbol === s.symbol.value && !s.busy) draw(); }
      if ((topic === 'order' || topic === 'fill') && !s.soon) s.soon = setTimeout(() => { s.soon = 0; load(); }, 300);
    };
    live.add(s);
    s.timer = setInterval(load, POLL_MS);
    draw(); mark();
    return load();
  }

  window.TWPaperDesk = {render, onMessage: (topic, data) => live.forEach(s => s.message(topic, data)), ...helpers};
  if (window.TW && window.TW.registerDashboardCard) window.TW.registerDashboardCard('paperdesk', render, {title: 'Paper Desk', wide: true, onWs: (topic, data) => window.TWPaperDesk.onMessage(topic, data)});
})();
