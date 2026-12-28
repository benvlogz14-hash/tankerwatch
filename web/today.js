/* TankerWatch — TODAY screen + plain-English help.
 *
 * The screen a person opens first. Five lines in everyday words that say what the ships are doing, what the bot
 * did with the practice money, and whether anything needs a human. Every line links to the screen that proves it.
 * Also adds a "?" to every screen header that explains that screen in two sentences (shown once by itself the
 * first time a screen is opened; "Words" lists the jargon). Reads only; never trades (Terminal rule applies).
 */
(function () {
  'use strict';
  const TW = window.TW; if (!TW) return;
  const { api, fmt, navigate } = TW;
  const START_CASH = 100000;

  const HELP = {
    today:      ['Today', 'The plain-English summary. Read the five lines, then press a button to see the screen that proves each one. Nothing here can trade.'],
    dashboard:  ['Dashboard', 'The six big numbers, a small map, the signal and the practice desk. If one number looks odd, click its screen in the toolbar. "Laden bbl at sea" means oil on the water right now.'],
    map:        ['Map', 'Every tanker we track. Red = full of oil (laden), green-blue = empty (ballast), amber = part full. Click a ship for its cargo guess. Planes hint at how much jet fuel is being used.'],
    fleet:      ['Fleet', 'The same ships as a table, sorted by how much oil we think is on board. "Confidence" is how sure the guess is. Click a row to open that ship.'],
    cargo:      ['Cargo', 'How we guess one ship\'s load: the deeper it sits in the water (its draught), the fuller it is. Speed is only a weak extra clue. The number you want is "cargo bbl"; 1 barrel is 42 US gallons.'],
    signals:    ['Signals', 'The main number behind the bot\'s trades. It mixes the ships, flights and the recent oil price. Well below zero = prices more likely to fall, well above = more likely to rise, near zero = no clear view. Each row under it shows which measurement pushed it which way.'],
    markets:    ['Markets', 'Prices of oil and oil companies. USO and BNO are the only two the bot may ever buy, and never with borrowed money. CL=F and BZ=F are oil futures, shown for reference only.'],
    compare:    ['Compare', 'What did the ships look like on days when oil fell a lot, compared with normal days? If the pattern repeats, the signal is worth something. If not, it is noise.'],
    tracker:    ['Tracker', 'Pin up to six ships and watch their path, speed and draught over time. Useful to check one ship the Fleet table says is odd.'],
    trading:    ['Trading', 'The bot\'s practice account: $100,000 of pretend money. Equity is what it is worth now. Every order shows why it was placed. Real money is off and stays off until Ryan and Ben unlock it.'],
    simulation: ['Simulation', 'Where we test. "Live runs" shows the made-up fleet moving, and tries the trading rules on many made-up or reshuffled markets; "Replay" lets Donald or Jeffrey trade past days blind; "Findings" is what the research engine learned. Nothing here is real.'],
    news:       ['News', 'Headlines tagged by topic. For reading only: news never touches the trading signal, by rule.'],
    connectors: ['Connectors', 'Where the real data comes in. Paste a key, press Save key, then press Test to see if it works. The light turns green once Settings is on live and data arrives. Keys stay on this computer and never go into the public repo.'],
    settings:   ['Settings', 'Data mode is the big one: simulation = made-up world, live = real feeds. Hybrid is only for a look around; days with simulated gaps do not count as practice.']
  };
  const WORDS = [
    ['Laden', 'a ship full of oil'], ['Ballast', 'an empty ship, carrying sea water for weight'], ['Draught', 'how deep the ship sits; deeper = heavier = fuller'],
    ['bbl', 'barrels; one barrel is 42 US gallons'], ['Floating storage', 'full ships parked at sea, waiting to sell'], ['Signal', 'the one number that says "prices up" or "prices down"'],
    ['USO / BNO', 'funds that track US and Brent oil prices; the only things the bot may buy'], ['Equity', 'what the account is worth right now, cash plus positions'],
    ['Long', 'owning shares, hoping they rise'], ['Paper / practice', 'pretend money; no broker is connected']
  ];

  function el(tag, attrs, ...kids) {
    const n = document.createElement(tag);
    for (const k in attrs || {}) { if (k === 'class') n.className = attrs[k]; else if (k.startsWith('on')) n.addEventListener(k.slice(2), attrs[k]); else if (attrs[k] != null) n.setAttribute(k, attrs[k]); }
    kids.flat().forEach((c) => { if (c == null) return; n.append(c.nodeType ? c : document.createTextNode(String(c))); });
    return n;
  }
  async function tryGet(p) { try { return await api.get(p); } catch (e) { return null; } }
  const money0 = (v) => fmt.money(v, 0);
  const bbl = (v) => (v == null ? 'an unknown amount of' : fmt.compact(v, 0));

  /* The measurement that pushed hardest in the signal's own direction: [higher than usual, lower than usual]. */
  const REASONS = {
    supply_on_water: ['oil at sea has been growing faster than usual', 'oil at sea has been growing slower than usual, or shrinking'],
    floating_storage: ['oil on parked ships has been growing faster than usual', 'oil on parked ships has been growing slower than usual, or shrinking'],
    loadings: ['more oil being loaded than usual', 'less oil being loaded than usual'],
    discharges: ['more oil being unloaded than usual', 'less oil being unloaded than usual'],
    jet_fuel: ['more flights than usual, so more jet fuel burned', 'fewer flights than usual, so less jet fuel burned'],
    momentum: ['the oil price has been rising', 'the oil price has been falling']
  };
  function reason(parts, up) {
    let best = null;
    for (const k in REASONS) { const c = (parts || {})[k]; const push = c ? Number(c.contribution) * (up ? 1 : -1) : 0; if (push > 0 && (!best || push > best.push)) best = { push, text: REASONS[k][Number(c.zscore) > 0 ? 0 : 1] }; }
    return best && best.text;
  }

  function sentences(d) {
    const out = [];
    const fleet = (d.cargo && d.cargo.fleet) || d.cargo || {};
    const laden = fleet.laden_bbl, ch = fleet.laden_bbl_change_24h, store = fleet.floating_storage_bbl, ladenN = (d.cargo && d.cargo.by_state && d.cargo.by_state.laden);
    let s1 = `About ${bbl(laden)} barrels of oil are on ships right now`;
    if (ch != null) s1 += Math.abs(ch) < 5e5 ? ', about the same as yesterday.' : `, ${bbl(Math.abs(ch))} ${ch < 0 ? 'less' : 'more'} than yesterday.`; else s1 += '.';
    if (store != null) s1 += ` ${bbl(store)} barrels are sitting on parked ships, waiting to be sold.`;
    out.push({ text: s1, go: 'map', label: 'See the ships', sub: ladenN != null ? `${ladenN} full ships of ${d.cargo.vessels_with_estimate || '?'} tracked` : '' });

    const sig = d.sig && (d.sig.latest || d.sig); const v = sig && Number(sig.value);
    let s2, sub2 = '';
    if (!sig || !isFinite(v)) s2 = 'No signal yet: it needs a day or two of data.';
    else {
      const up = v > 0, clear = sig.direction !== 'flat', why = reason(sig.components, up);
      s2 = clear ? `The signal says prices are more likely to ${up ? 'rise' : 'fall'}${Math.abs(v) >= 0.8 ? ', loudly' : ''}.`
        : Math.abs(v) < 0.05 ? 'The signal sees no push on prices either way.' : `The signal leans slightly towards ${up ? 'higher' : 'lower'} prices, but not enough to act on.`;
      if (why && Math.abs(v) >= 0.05) s2 += ` Main reason: ${why}.`;
      sub2 = `signal ${fmt.signed(v, 2)} (below zero = bearish, above = bullish)`;
    }
    out.push({ text: s2, go: 'signals', label: 'Show me why', sub: sub2 });

    const acc = Array.isArray(d.accounts) ? d.accounts : [];
    const bot = acc.find((x) => x.account === 'bot') || {}; const pf = d.portfolio || {};
    const pos = (pf.positions || []).filter((p) => Number(p.qty) !== 0);
    const pnl = (bot.equity != null ? bot.equity : pf.equity) - START_CASH;
    let s3;
    if (!d.portfolio && !bot.account) s3 = 'The practice account could not be read just now.';
    else if (bot.zero_halted || pf.zero_halted) s3 = 'The bot is stopped by the zero rule and holds nothing. Only Ryan or Ben can start it again, from the practice desk.';
    else if (bot.halted || pf.halted) s3 = `The bot stopped itself (${pf.halt_reason || 'a risk limit was hit'}) and is waiting.`;
    else if (!pos.length) s3 = `The bot is holding cash only right now${bot.bot_running === false ? ' and is switched off' : ' and buys only when the signal clearly points up'}.`;
    else { const p = pos[0]; const worth = Number(p.qty) * Number(p.market_price || p.avg_price || 0);
      s3 = `The bot owns ${fmt.int(p.qty)} shares of ${p.symbol} (an oil fund), worth about ${money0(worth)}${pos.length > 1 ? ', plus ' + (pos.length - 1) + ' more position' + (pos.length > 2 ? 's' : '') : ''}.`; }
    if (isFinite(pnl)) {
      if (Math.abs(pnl) < 1) s3 += ` It has exactly the ${money0(START_CASH)} of practice money it started with.`;
      else s3 += ` Since it started with ${money0(START_CASH)} of practice money it is ${pnl >= 0 ? 'up' : 'down'} ${money0(Math.abs(pnl))}` + (bot.day_pnl != null && Math.abs(bot.day_pnl) >= 1 ? `, ${bot.day_pnl >= 0 ? 'up' : 'down'} ${money0(Math.abs(bot.day_pnl))} today.` : '.');
    }
    out.push({ text: s3, go: 'trading', label: 'The money', sub: 'practice money, no broker connected' });

    const people = acc.filter((x) => !x.is_bot && x.account !== 'bot');
    if (people.length) {
      const bits = people.map((p) => { const d2 = p.equity - START_CASH; const name = p.account[0].toUpperCase() + p.account.slice(1); return `${name} is ${Math.abs(d2) < 1 ? 'even' : (d2 > 0 ? 'up ' : 'down ') + money0(Math.abs(d2))}${p.positions_count ? ' and holding ' + p.positions_count + ' position' + (p.positions_count > 1 ? 's' : '') : ' and holding cash'}`; });
      out.push({ text: bits.join('; ') + '.', go: 'trading', label: 'Practice desk', sub: 'each person has their own $100,000 of practice money' });
    }

    const st = d.status || {}; const br = d.briefing || {}; const stopped = bot.zero_halted || pf.zero_halted || bot.halted || pf.halted;
    let s5, sub5 = '';
    if (st.data_mode === 'simulation') s5 = 'Everything above is a simulation: the ships, the prices and the trades are made up so the app works with no internet. Real data switches on when the API keys go in.';
    else if (!d.status || !d.briefing) s5 = 'The app could not check its data just now, so do not rely on the lines above. It tries again every 30 seconds.';
    else if (br.ready !== true) s5 = `The bot will not trade: ${(br.blockers || []).join('; ') || 'a required feed is missing'}.`;
    else if (br.simulated) s5 = 'Some of the data above is made up, because a real feed is missing. Days like this do not count as practice.';
    else if (stopped) s5 = 'Live data, all required feeds fresh. The bot is stopped, so please look at line 3.';
    else s5 = 'Live data, all required feeds fresh. Nothing needs you right now.';
    if (st.data_mode === 'simulation') sub5 = 'Connectors is where the keys go';
    out.push({ text: s5, go: 'connectors', label: st.data_mode === 'simulation' ? 'Put in real keys' : 'Check the feeds', sub: sub5 });
    return out;
  }

  let body = null, timer = null;
  async function render() {
    if (!body) return;
    const [sig, cargo, accounts, portfolio, status, briefing] = await Promise.all([
      tryGet('/api/signals?limit=1'), tryGet('/api/cargo/summary'), tryGet('/api/trading/accounts'), tryGet('/api/trading/portfolio'), tryGet('/api/status'), tryGet('/api/trading/briefing')]);
    const lines = sentences({ sig, cargo, accounts, portfolio, status, briefing });
    body.innerHTML = '';
    body.append(el('p', { class: 'tw-today-lede' }, 'In plain words. Each button opens the screen that proves the line.'));
    lines.forEach((l, i) => body.append(el('div', { class: 'tw-today-line' },
      el('div', { class: 'tw-today-n' }, String(i + 1)),
      el('div', { class: 'tw-today-txt' }, el('div', {}, l.text), l.sub ? el('div', { class: 'tw-today-sub' }, l.sub) : null),
      el('button', { type: 'button', onclick: () => navigate(l.go) }, l.label))));
    body.append(el('div', { class: 'tw-today-ask' },
      el('button', { type: 'button', class: 'big', onclick: askTerminal }, 'Ask a question in plain words'),
      el('button', { type: 'button', onclick: showWords }, 'What do the words mean?'),
      el('button', { type: 'button', onclick: () => navigate('dashboard') }, 'Show me everything')));
    body.append(el('p', { class: 'tw-today-foot' }, 'This page only reads. It cannot place, suggest or change a trade.'));
  }
  function askTerminal() { const b = document.getElementById('tw-term-btn'); if (b) b.click(); else TW.alert('Terminal', 'The Terminal is not loaded on this page.'); }
  function showWords() { TW.alert('Words', WORDS.map(([w, m]) => w + ': ' + m).join('\n'), 'info'); }

  /* ---- "?" on every screen, shown once by itself ---- */
  function helpFor(id) { const h = HELP[id]; if (h) TW.alert(h[0] + ' — what this screen is', h[1], 'question'); }
  function addHelpButtons() {
    document.querySelectorAll('section.screen').forEach((sec) => {
      const id = sec.dataset.screen; const head = sec.querySelector('.module-header'); if (!id || !head || !HELP[id] || head.querySelector('.tw-help')) return;
      head.append(el('button', { type: 'button', class: 'tw-help', title: 'What is this screen?', 'aria-label': 'What is this screen?', onclick: () => helpFor(id) }, '?'));
    });
  }
  function firstTime() {
    const id = (location.hash || '#today').replace(/^#/, '').split(/[/?]/)[0];
    if (!HELP[id] || id === 'today') return;
    let seen = {}; try { seen = JSON.parse(localStorage.getItem('tw.help.seen') || '{}'); } catch (e) {}
    if (seen[id]) return; seen[id] = 1; try { localStorage.setItem('tw.help.seen', JSON.stringify(seen)); } catch (e) {}
    setTimeout(() => helpFor(id), 400);
  }

  const CSS = `
#screen-today .planned-body{max-width:900px}
.tw-today-lede{font-size:1.05rem;margin:4px 0 12px}
.tw-today-line{display:flex;gap:12px;align-items:flex-start;background:#fff;border:2px solid;border-color:#808080 #fff #fff #808080;padding:12px 14px;margin:0 0 10px}
.tw-today-n{font:bold 22px/1 "MS Sans Serif",Tahoma,Arial,sans-serif;color:#000080;min-width:26px}
.tw-today-txt{flex:1;font-size:1.1rem;line-height:1.45}
.tw-today-sub{color:#4A4A4A;font-size:1rem;margin-top:4px}
.tw-today-line button,.tw-today-ask button{min-width:140px;padding:6px 12px;font-size:1rem}
.tw-today-ask{display:flex;gap:10px;flex-wrap:wrap;margin:16px 0 8px}
.tw-today-ask button.big{font-weight:bold;min-width:260px}
.tw-today-foot{color:#4A4A4A;font-size:1rem}
.module-header .tw-help{margin-left:auto;width:28px;height:26px;font-weight:bold;font-size:1rem;padding:0}
@media (max-width:700px){.tw-today-line{flex-wrap:wrap}.tw-today-line button{width:100%}}`;

  function start() {
    document.head.append(el('style', {}, CSS));
    TW.registerScreen('today', {
      init() { body = document.querySelector('#screen-today .planned-body'); },
      enter() { render(); clearInterval(timer); timer = setInterval(render, 30000); },
      leave() { clearInterval(timer); timer = null; },
      refresh() { render(); }
    });
    addHelpButtons();
    window.addEventListener('hashchange', firstTime); firstTime();
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start); else start();
})();
