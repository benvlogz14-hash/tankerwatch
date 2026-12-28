/* TankerWatch — "Trade it with my own broker" (hand-off) + the "Where orders go" route card.
 *
 * What this does: shows a trade in plain words and gives one button per broker app. Each button only opens that
 * broker's own page for the symbol (USO or BNO) in a new tab. The person types the amount there and presses the
 * broker's own button. TankerWatch sends nothing through these links; it never has the person's broker login.
 * What this never does: place, send or suggest a trade. Every hand-off mirrors a trade that already exists in the
 * orders table, or one the person typed in themselves (and then it says so). The Terminal is not wired here.
 *
 *   TW.handoff.open({ order_id })             — hand off an existing order
 *   TW.handoff.open({ symbol, side, qty })    — hand off something the person typed
 *   TW.handoff.button(spec, label)            — a small button that calls open()
 *   TW.handoff.renderRoute(container)         — the "Where orders go" card (GET /api/trading/route)
 */
(function () {
  'use strict';
  const TW = window.TW; if (!TW) return;
  const { api, toast } = TW;

  const FOOTER = 'These buttons only open your broker\'s page for the symbol. You type the amount and press the broker\'s own button. TankerWatch sends nothing through them.';
  const NOT_ON_SYMBOL = 'If the page does not open on the symbol, search for it there.';
  const APPS = [['none', 'None yet'], ['alpaca', 'Alpaca'], ['robinhood', 'Robinhood'], ['webull', 'Webull'], ['schwab', 'Schwab'], ['fidelity', 'Fidelity'], ['etrade', 'E*TRADE'], ['ibkr', 'Interactive Brokers']];

  const CSS = `.tw-ho-backdrop{position:fixed;inset:0;background:rgba(0,0,0,.35);display:flex;align-items:center;justify-content:center;z-index:1200;padding:8px}
.tw-ho{color:#000;font:1rem/1.45 Tahoma,Verdana,"MS Sans Serif","Segoe UI",sans-serif;background:#C0C0C0;border:2px solid;border-color:#fff #808080 #808080 #fff;box-shadow:1px 1px 0 #000;width:100%;max-width:560px;max-height:96vh;overflow:auto}
.tw-ho *{box-sizing:border-box;border-radius:0}
.tw-ho-title{display:flex;align-items:center;justify-content:space-between;background:#000080;color:#fff;font-weight:bold;padding:4px 8px}
.tw-ho-title button{font:inherit;color:#000;background:#C0C0C0;border:2px solid;border-color:#fff #808080 #808080 #fff;width:24px;height:22px;line-height:1;cursor:pointer;padding:0}
.tw-ho-body{padding:10px 12px;display:flex;flex-direction:column;gap:10px}
.tw-ho-trade{background:#fff;border:2px solid;border-color:#808080 #fff #fff #808080;padding:8px 10px;font-size:1.15rem;font-weight:bold}
.tw-ho-sub{color:#4A4A4A}
.tw-ho button.tw-ho-btn{font:inherit;color:#000;background:#C0C0C0;border:2px solid;border-color:#fff #808080 #808080 #fff;padding:5px 12px;cursor:pointer;text-align:left}
.tw-ho button.tw-ho-btn:active{border-color:#808080 #fff #fff #808080;background:#DFDFDF}
.tw-ho a.tw-ho-link{display:block;color:#000;text-decoration:none;background:#C0C0C0;border:2px solid;border-color:#fff #808080 #808080 #fff;padding:6px 12px;font-weight:bold}
.tw-ho a.tw-ho-link:active{border-color:#808080 #fff #fff #808080}
.tw-ho a.tw-ho-link.mine{background:#DFDFDF}
.tw-ho-mine{background:#FFB000;color:#000;font-weight:bold;padding:0 6px;margin-left:8px}
.tw-ho-app{display:flex;flex-direction:column;gap:2px}
.tw-ho-note{color:#4A4A4A;padding-left:4px}
.tw-ho-warn{background:#fff;border-left:6px solid #C00000;padding:6px 10px}
.tw-ho-foot{border-top:1px solid #808080;padding-top:8px;color:#4A4A4A}
.tw-ho :focus-visible{outline:1px dotted #000;outline-offset:-4px}
.tw-ho-small{font:inherit;font-size:1rem;color:#000;background:#C0C0C0;border:2px solid;border-color:#fff #808080 #808080 #fff;padding:1px 8px;cursor:pointer;white-space:nowrap;margin-left:6px}
.tw-ho-small:active{border-color:#808080 #fff #fff #808080}
.tw-route{background:#C0C0C0;border:2px solid;border-color:#fff #808080 #808080 #fff;padding:10px 12px;margin-bottom:8px;font-size:1rem;line-height:1.45}
.tw-route h3{margin:0 0 6px;font-size:1.1rem}
.tw-route-mode{background:#fff;border:2px solid;border-color:#808080 #fff #fff #808080;padding:6px 10px;font-weight:bold;margin-bottom:6px}
.tw-route p{margin:4px 0}
.tw-route label{display:flex;flex-wrap:wrap;align-items:center;gap:8px;margin-top:6px}
.tw-route select{font:inherit;color:#000;background:#fff;border:2px solid;border-color:#808080 #fff #fff #808080;padding:3px 5px}
.tw-route .off{color:#A00000}
.tw-route .muted{color:#4A4A4A}
@media (max-width:700px){.tw-ho-body{padding:8px}.tw-ho-trade{font-size:1.05rem}}`;

  function el(tag, attrs, ...kids) {
    const n = document.createElement(tag);
    for (const k in attrs || {}) { if (k === 'class') n.className = attrs[k]; else if (k.startsWith('on')) n.addEventListener(k.slice(2), attrs[k]); else if (attrs[k] != null) n.setAttribute(k, attrs[k]); }
    kids.flat().forEach((c) => { if (c == null) return; n.append(c.nodeType ? c : document.createTextNode(String(c))); });
    return n;
  }
  const esc = (s) => String(s == null ? '' : s);
  const SAFE_HTTPS = (u) => /^https:\/\/[A-Za-z0-9.-]+\//.test(String(u || ''));   // links come from the server's whitelist; still refuse anything that is not https

  async function copyText(text) {
    try { if (navigator.clipboard && navigator.clipboard.writeText) { await navigator.clipboard.writeText(text); return true; } } catch (e) { /* fall through */ }
    try {
      const ta = document.createElement('textarea'); ta.value = text; ta.setAttribute('readonly', ''); ta.style.cssText = 'position:fixed;left:-9999px;top:0';
      document.body.append(ta); ta.select(); const ok = document.execCommand && document.execCommand('copy'); ta.remove(); return !!ok;
    } catch (e) { return false; }
  }

  function specToQuery(spec) {
    spec = spec || {};
    if (spec.order_id != null) return '?order_id=' + encodeURIComponent(spec.order_id);
    return '?symbol=' + encodeURIComponent(String(spec.symbol || '').toUpperCase()) + '&side=' + encodeURIComponent(String(spec.side || '').toLowerCase()) + '&qty=' + encodeURIComponent(spec.qty);
  }

  let openEl = null;
  function close() { if (openEl) { openEl.remove(); openEl = null; } document.removeEventListener('keydown', onKey, true); }
  function onKey(e) { if (e.key === 'Escape') { e.preventDefault(); close(); } }

  function show(h) {
    close();
    const links = !h.blocked && Array.isArray(h.links) ? h.links.filter((l) => SAFE_HTTPS(l.url)) : [];
    const sideWord = h.side === 'sell' ? 'Sell' : 'Buy';
    const copyBtn = el('button', { type: 'button', class: 'tw-ho-btn', id: 'tw-ho-copy', onclick: async () => { const ok = await copyText(h.text || ''); copyBtn.textContent = ok ? 'Copied' : 'Could not copy; select the words above'; if (toast) toast(ok ? 'Order copied' : 'Copy failed', !ok); } }, 'Copy the order');
    const box = el('div', { class: 'tw-ho', role: 'dialog', 'aria-modal': 'true', 'aria-labelledby': 'tw-ho-title' },
      el('div', { class: 'tw-ho-title' }, el('span', { id: 'tw-ho-title' }, 'Do this trade in your own broker'), el('button', { type: 'button', 'aria-label': 'Close', onclick: close }, '✕')),
      el('div', { class: 'tw-ho-body' },
        el('div', { class: 'tw-ho-trade', id: 'tw-ho-text' }, esc(h.text || `${sideWord.toUpperCase()} ${h.qty} ${h.symbol}`)),
        el('div', { class: 'tw-ho-sub' }, h.source && h.source.order_id ? `This mirrors order ${String(h.source.order_id).slice(-8)} from the ${h.source.account || 'practice'} account${h.source.has_briefing ? ', which had a fresh data check (briefing) behind it' : ''}.` : 'This is something you typed in yourself.'),
        h.blocked ? el('div', { class: 'tw-ho-warn', id: 'tw-ho-blocked' }, el('b', {}, 'Do not copy this trade. '), esc(h.blocked)) : copyBtn,
        ...(Array.isArray(h.warnings) ? h.warnings : []).map((w) => el('div', { class: 'tw-ho-warn' }, esc(w))),
        h.blocked ? null : el('div', { class: 'tw-ho-sub' }, links.length ? `Open ${h.symbol} in a broker app, then type ${h.qty} and press ${sideWord} there. ${NOT_ON_SYMBOL}` : 'No broker links came back.'),
        ...links.map((l) => el('div', { class: 'tw-ho-app' },
          el('a', { class: 'tw-ho-link' + (l.mine ? ' mine' : ''), href: l.url, target: '_blank', rel: 'noopener noreferrer' }, esc(l.name), l.mine ? el('span', { class: 'tw-ho-mine' }, 'your app') : null),
          l.note ? el('div', { class: 'tw-ho-note' }, esc(l.note)) : null)),
        h.blocked ? null : el('div', { class: 'tw-ho-foot' }, FOOTER)));
    openEl = el('div', { class: 'tw-ho-backdrop', id: 'tw-ho-modal', onclick: (e) => { if (e.target === openEl) close(); } }, box);
    document.body.append(openEl);
    document.addEventListener('keydown', onKey, true);
    const first = box.querySelector('a.tw-ho-link, button'); if (first) first.focus();
  }

  async function open(spec) {
    try {
      const h = await api.get('/api/trading/handoff' + specToQuery(spec));
      if (!h || !h.symbol) throw new Error('empty answer');
      show(h);
    } catch (e) {
      const msg = (e && e.message) || 'unknown error';
      if (TW.alert) TW.alert('Could not prepare the hand-off', 'TankerWatch could not build the broker hand-off for this trade. ' + msg + '. Nothing was sent anywhere.', 'warning');
      else if (toast) toast('Hand-off failed: ' + msg, true);
    }
  }

  /** Small inline button for tables and lists. */
  function button(spec, label) {
    return el('button', { type: 'button', class: 'tw-ho-small tw-ho-open', title: 'Opens your broker\'s page for this symbol in a new tab. You type the amount there.', onclick: (e) => { e.stopPropagation(); open(spec); } }, label || 'Open in my broker');
  }

  /* ---------------- "Where orders go" card ---------------- */
  async function renderRoute(container) {
    if (!container) return;
    let r = null; try { r = await api.get('/api/trading/route'); } catch (e) { r = null; }
    if (!r) { container.replaceChildren(el('div', { class: 'tw-route', id: 'tw-route-card' }, el('h3', {}, 'Where orders go'), el('p', { class: 'muted' }, 'Could not be read just now.'))); return; }
    const current = r.my_broker_app || 'none';
    const sel = el('select', { id: 'tw-route-app', 'aria-label': 'My broker app' }, APPS.map(([v, n]) => el('option', { value: v, selected: v === current ? '' : null }, n)));
    sel.value = current;
    sel.addEventListener('change', async () => {
      const v = sel.value;
      try {
        const res = await api.put('/api/config', { trading: { my_broker_app: v } });
        if (res && typeof res === 'object' && res.trading && TW.store) TW.store.config = res;
        if (toast) toast(v === 'none' ? 'Broker app cleared' : 'Broker app saved');
      } catch (e) { if (toast) toast('Save failed: ' + e.message, true); sel.value = current; }
    });
    // Real money is ON only when the broker itself is on a live account. The three R7 locks alone do not move money.
    const live = r.mode === 'alpaca_live' || r.mode === 'ibkr_live';
    const whyOff = [];
    if (!live && r.real_money_possible === false) {
      const VERDICT_WORDS = { 'health-check': 'the bot is still in its first checks', running: 'the 90-day practice run is still going', unavailable: 'no practice report yet' };
      if (!r.live_enabled) whyOff.push('the live switch is off');
      if (!r.live_ack_ok) whyOff.push('the words "I UNDERSTAND" have not been typed');
      if (r.practice_verdict !== 'eligible') whyOff.push('the practice period is not finished (' + (VERDICT_WORDS[r.practice_verdict] || 'no verdict yet') + ')');
    }
    let moneyLine;
    if (live) moneyLine = el('p', { class: 'off' }, 'Real money is ON. Every order below is real.');
    else if (r.real_money_possible) moneyLine = el('p', { class: 'off', id: 'tw-route-off' }, 'Real money is OFF: this screen is set to practice money (Settings > Broker / Alpaca paper). The three real-money locks are open, so switching the broker would move real money.');
    else moneyLine = el('p', { class: 'off', id: 'tw-route-off' }, 'Real money is OFF' + (whyOff.length ? ' because ' + whyOff.join(', and ') : '') + '. Everything here is practice money.');
    const keysLabel = r.broker === 'ibkr' ? '. IBKR address set: ' : '. Alpaca keys saved: ';
    container.replaceChildren(el('div', { class: 'tw-route', id: 'tw-route-card' },
      el('h3', {}, 'Where orders go'),
      el('div', { class: 'tw-route-mode', id: 'tw-route-mode' }, esc(r.label || r.mode || '—')),
      el('p', {}, el('b', {}, 'Next step: '), el('span', { id: 'tw-route-next' }, esc(r.next_step || '—'))),
      el('p', { class: 'muted' }, 'Broker setting: ', esc(r.broker || 'paper'), keysLabel, r.keys_present ? 'yes' : 'no', '. (Keys are never shown here.)'),
      moneyLine,
      el('label', {}, 'My broker app', sel, el('span', { class: 'muted' }, 'Your app goes first on the "Open in my broker" buttons. TankerWatch never logs into it.'))));
  }

  function start() {
    document.head.append(el('style', { id: 'tw-handoff-css' }, CSS));
    TW.handoff = { open, button, renderRoute, close, FOOTER, APPS };
    // Trading screen: the route card above the orders table, refreshed whenever the screen is entered or refreshed.
    const slot = document.getElementById('route-card');
    if (slot && TW.screens && TW.screens.trading) {
      const tr = TW.screens.trading; const origEnter = tr.enter;
      tr.enter = function () { renderRoute(slot); return origEnter ? origEnter.apply(this, arguments) : undefined; };
      if (document.getElementById('screen-trading') && document.getElementById('screen-trading').classList.contains('active')) renderRoute(slot);
    }
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start); else start();
})();
