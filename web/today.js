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
    race:       ['Race', 'Five trading rules and a pot that just holds oil, each with a pretend $1,000 on live prices. The first two weeks only check that it works. After three months each rule passes or fails.'],
    trading:    ['Trading', 'The bot\'s practice account: $100,000 of pretend money. Equity is what it is worth now. Every order shows why it was placed. Real money is off and stays off until Ryan and Ben unlock it. "Where orders go" says which book takes the orders right now. "Open in my broker" opens the same trade on your own broker\'s page. You place it there by hand.'],
    simulation: ['Simulation', 'Where we test. "Live runs" shows the made-up fleet moving, and tries the trading rules on many made-up or reshuffled markets; "Replay" lets Donald or Jeffrey trade past days blind; "Findings" is what the research engine learned. Nothing here is real.'],
    news:       ['News', 'Headlines tagged by topic. For reading only: news never touches the trading signal, by rule.'],
    connectors: ['Connectors', 'Where the real data comes in. Follow the two steps: paste your ship key and press Connect, then switch to real data. It says Working once real data arrives. Keys stay on this computer and never go into the public repo.'],
    settings:   ['Settings', 'Data mode is the big one: simulation = made-up world, live = real feeds. Hybrid is only for a look around; days with simulated gaps do not count as practice.']
  };
  const WORDS = [
    ['Laden', 'a ship full of oil'], ['Ballast', 'an empty ship, carrying sea water for weight'], ['Draught', 'how deep the ship sits; deeper = heavier = fuller'],
    ['bbl', 'barrels; one barrel is 42 US gallons'], ['Floating storage', 'full ships parked at sea, waiting to sell'], ['Signal', 'the one number that says "prices up" or "prices down"'],
    ['USO / BNO', 'funds that track US and Brent oil prices; the only things the bot may buy'], ['Equity', 'what the account is worth right now, cash plus positions'],
    ['Long', 'owning shares, hoping they rise'], ['Short', 'betting on a fall by selling borrowed shares; the bot may never do this'], ['Futures (CL=F, BZ=F)', 'contracts on the oil price itself; watched, never traded'],
    ['Loadings / discharges', 'oil going onto ships at export ports / coming off at import ports'], ['Knots', 'sea speed; 1 knot is about 1.15 mph'], ['Drawdown', 'the biggest fall from a high point, in percent'],
    ['Briefing', 'the fresh data check every account must pass before any trade'], ['Replay', 'trading past days blind, to score a trader honestly'], ['Paper / practice', 'pretend money; no broker is connected']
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

  /* ---------------- words for numbers ---------------- */
  const n2 = (v) => (v == null || !isFinite(Number(v)) ? null : Number(v));
  function zWords(z) { z = n2(z); if (z === null) return 'unknown'; const a = Math.abs(z); const dir = z >= 0 ? 'above' : 'below';
    return a < 0.3 ? 'about normal' : a < 1 ? `a bit ${dir} normal` : a < 2 ? `well ${dir} normal` : `far ${dir} normal`; }
  function pct(v, d) { v = n2(v); return v === null ? '—' : (v > 0 ? '+' : '') + v.toFixed(d === undefined ? 1 : d) + '%'; }
  function when(ts) { if (!ts) return ''; const d = new Date(ts); return isNaN(d) ? '' : d.toISOString().slice(0, 16).replace('T', ' ') + ' UTC'; }
  const COMPONENT_WORDS = {
    supply_on_water:  ['Oil on the water', 'how much the oil on full ships has changed over 7 days', 'more oil at sea = more supply coming = prices tend to fall'],
    floating_storage: ['Parked full ships', 'how much the oil on parked full tankers has changed over 7 days', 'more parked oil = nobody wants it yet = prices tend to fall'],
    loadings:         ['Oil going onto ships', 'barrels per day being loaded at the big export ports (Persian Gulf, West Africa, US Gulf)', 'more loading = more supply on its way = prices tend to fall'],
    discharges:       ['Oil coming off ships', 'barrels per day being unloaded at the big import regions (East Asia, Europe)', 'more unloading = buyers are hungry = prices tend to rise'],
    jet_fuel:         ['Planes in the air', 'flight activity, a stand-in for jet-fuel demand', 'more flying = more fuel burned = prices tend to rise'],
    momentum:         ['Price trend', 'how the oil price itself moved over the last 10 days', 'a falling price tends to keep falling for a while, and the other way round']
  };
  const CONNECTOR_WORDS = { ais: 'ship positions (AIS)', flights: 'aircraft positions', prices: 'oil and stock prices', weather: 'weather at sea', news: 'headlines', sim: 'the made-up world (simulator)', broker: 'the practice broker', stocks: 'US oil stock levels' };
  const STATE_WORDS = { live: 'working', connecting: 'connecting', degraded: 'working, with hiccups', error: 'broken', disabled: 'off', stale: 'gone quiet' };

  /* ---------------- panels ---------------- */
  const PANEL_ICONS = { 'This week\'s oil call': 'chart', 'The ships': 'ship', 'The oil': 'barrel', 'What the ships say (the signal)': 'signal', 'What the ships say': 'signal', 'Prices': 'chart', 'The bot and its money': 'dollar', 'Jeffrey and Donald': 'terminal', 'Is any of this real yet?': 'plug', 'The clock, the simulator and the news': 'globe' };
  function panel(title, go, label, ...kids) {
    const head = el('div', { class: 'tw-tp-head' }, el('span', { class: 'tw-tp-title' }, icon(PANEL_ICONS[title] || 'folder'), title), go ? el('button', { type: 'button', onclick: () => navigate(go) }, label || 'Open') : null);
    return el('section', { class: 'tw-tp' }, head, el('div', { class: 'tw-tp-body' }, ...kids));
  }
  const P = (...k) => el('p', {}, ...k);
  const why = (t) => el('p', { class: 'tw-tp-why' }, 'Why it matters: ', t);
  const fact = (label, value, meaning) => el('div', { class: 'tw-tp-fact' }, el('b', {}, label), el('span', { class: 'v' }, value), meaning ? el('span', { class: 'm' }, meaning) : null);

  /* ---------------- pictures ---------------- */
  const CH = window.TWCharts;
  const COLORS = { laden: '#C00000', ballast: '#008080', partial: '#FFB000', unknown: '#808080', navy: '#000080', green: '#008000', red: '#C00000', grey: '#808080' };
  const pending = [];
  /** A chart well with a one-line caption under it. draw(el) runs once the well is in the page (the canvas needs a size). */
  function picture(caption, draw, cls) {
    const well = el('div', { class: 'tw-pic-well' + (cls ? ' ' + cls : '') });
    const box = el('div', { class: 'tw-pic' }, well, el('div', { class: 'tw-pic-cap' }, caption));
    if (CH) pending.push(() => { try { draw(well); } catch (e) { well.textContent = 'picture failed: ' + e.message; } });
    else well.textContent = 'charts not loaded';
    return box;
  }
  function drawPending() { while (pending.length) pending.shift()(); }
  const icon = (name) => { const sp = el('span', { class: 'tw-tp-icon', 'aria-hidden': 'true' }); if (window.TWIcons && TWIcons.has(name)) sp.innerHTML = TWIcons.svg(name, 24); return sp; };
  function daySeries(days, key, scale) { return (Array.isArray(days) ? days : []).filter((d) => d && d.metrics && d.metrics[key] != null).map((d) => [Date.parse(d.date + 'T12:00:00Z'), Number(d.metrics[key]) * (scale || 1)]).sort((a, b) => a[0] - b[0]); }

  function shortVersion(d) {
    const out = [];
    const fleet = (d.cargo && d.cargo.fleet) || d.cargo || {};
    const laden = fleet.laden_bbl, ch = fleet.laden_bbl_change_24h, store = fleet.floating_storage_bbl, ladenN = d.cargo && d.cargo.by_state && d.cargo.by_state.laden;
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
    const acc = Array.isArray(d.accounts) ? d.accounts : []; const bot = acc.find((x) => x.account === 'bot') || {}; const pf = d.portfolio || {};
    const pos = (pf.positions || []).filter((p) => Number(p.qty) !== 0); const pnl = (bot.equity != null ? bot.equity : pf.equity) - START_CASH;
    let s3;
    if (!d.portfolio && !bot.account) s3 = 'The practice account could not be read just now.';
    else if (bot.zero_halted || pf.zero_halted) s3 = 'The bot is stopped by the zero rule and holds nothing. Only Ryan or Ben can start it again, from the practice desk.';
    else if (bot.halted || pf.halted) s3 = `The bot stopped itself (${pf.halt_reason || 'a risk limit was hit'}) and is waiting.`;
    else if (!pos.length) s3 = `The bot is holding cash only right now${bot.bot_running === false ? ' and is switched off' : ' and buys only when the signal clearly points up'}.`;
    else { const p = pos[0]; const worth = Number(p.qty) * Number(p.market_price || p.avg_price || 0);
      s3 = `The bot owns ${fmt.int(p.qty)} shares of ${p.symbol} (an oil fund), worth about ${money0(worth)}${pos.length > 1 ? ', plus ' + (pos.length - 1) + ' more position' + (pos.length > 2 ? 's' : '') : ''}.`; }
    if (isFinite(pnl)) { if (Math.abs(pnl) < 1) s3 += ` It has exactly the ${money0(START_CASH)} of practice money it started with.`;
      else s3 += ` Since it started with ${money0(START_CASH)} of practice money it is ${pnl >= 0 ? 'up' : 'down'} ${money0(Math.abs(pnl))}` + (bot.day_pnl != null && Math.abs(bot.day_pnl) >= 1 ? `, ${bot.day_pnl >= 0 ? 'up' : 'down'} ${money0(Math.abs(bot.day_pnl))} today.` : '.'); }
    out.push({ text: s3, go: 'trading', label: 'The money', sub: 'practice money, no broker connected' });
    const people = acc.filter((x) => !x.is_bot && x.account !== 'bot');
    if (people.length) { const bits = people.map((p) => { const d2 = p.equity - START_CASH; const name = p.account[0].toUpperCase() + p.account.slice(1);
        return `${name} is ${Math.abs(d2) < 1 ? 'even' : (d2 > 0 ? 'up ' : 'down ') + money0(Math.abs(d2))}${p.positions_count ? ' and holding ' + p.positions_count + ' position' + (p.positions_count > 1 ? 's' : '') : ' and holding cash'}`; });
      out.push({ text: bits.join('; ') + '.', go: 'trading', label: 'Practice desk', sub: 'each person has their own $100,000 of practice money' }); }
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

  function shipsPanel(d) {
    const c = d.cargo || {}; const f = c.fleet || {}; const by = c.by_state || {}; const regs = (d.regions && d.regions.latest) || f.regions || [];
    const top = regs.filter((r) => r.region !== 'GLOBAL').slice().sort((a, b) => (b.laden_bbl || 0) - (a.laden_bbl || 0)).slice(0, 3);
    return panel('The ships', 'map', 'Map',
      P(`We are following ${fmt.int(c.vessels_with_estimate || f.vessels)} oil tankers. ${fmt.int(by.laden)} of them are full (laden), ${fmt.int(by.ballast)} are empty (ballast, carrying sea water for weight)` + (by.partial ? `, ${fmt.int(by.partial)} are part full` : '') + (by.unknown ? ` and ${fmt.int(by.unknown)} we cannot tell yet` : '') + '.'),
      fact('Full ships are moving at', f.avg_laden_speed_kn != null ? fmt.fixed(f.avg_laden_speed_kn, 1) + ' knots' : '—', 'about ' + (f.avg_laden_speed_kn ? Math.round(f.avg_laden_speed_kn * 1.15) : '?') + ' mph; a full tanker that slows right down is usually parking or waiting'),
      fact('Busiest area', f.busiest_region || '—', 'where the most oil is on the water right now'),
      top.length ? P('Most oil at sea by area: ' + top.map((r) => `${r.region} (${bbl(r.laden_bbl)} barrels on ${fmt.int(r.laden_vessels)} full ships)`).join(', ') + '.') : null,
      !d.cargo ? null : picture('Full ships in red, empty in teal, part full in amber: the same colours as the map. Longer bar = more ships.', (w) => CH.bars(w, [
        { label: 'Full (laden)', value: Number(by.laden) || 0, color: COLORS.laden }, { label: 'Empty (ballast)', value: Number(by.ballast) || 0, color: COLORS.ballast },
        { label: 'Part full', value: Number(by.partial) || 0, color: COLORS.partial }, { label: 'Not sure', value: Number(by.unknown) || 0, color: COLORS.unknown }].filter((x) => x.value > 0 || x.label === 'Full (laden)' || x.label === 'Empty (ballast)')), 'short'),
      fact('How sure we are', c.avg_confidence != null ? Math.round(c.avg_confidence * 100) + '%' : '—', 'we guess each ship\'s load from how deep it sits in the water and how fast it goes; this is the average confidence of those guesses'),
      why('the ships are the whole idea. Count the oil on the water and you know about supply before the price does.'));
  }
  function oilPanel(d) {
    const f = (d.cargo && d.cargo.fleet) || {};
    const oil = daySeries(d.days, 'laden_bbl', 1e-6), parked = daySeries(d.days, 'floating_storage', 1e-6);
    const chg = (v, unit) => v == null ? '' : (Math.abs(v) < 1 ? 'Unchanged' : (v > 0 ? 'Up ' : 'Down ') + bbl(Math.abs(v)) + (unit || '')) + ' since yesterday. ';
    return panel('The oil', 'cargo', 'Cargo',
      fact('Oil on the water', bbl(f.laden_bbl) + ' barrels', chg(f.laden_bbl_change_24h) + 'One barrel is 42 US gallons; a big tanker carries about 2 million barrels.'),
      fact('Parked full ships', bbl(f.floating_storage_bbl) + ' barrels', chg(f.floating_storage_change_24h) + 'Called "floating storage": full tankers sitting still, usually waiting for a better price.'),
      fact('Going onto ships', f.loadings_bbl_per_day != null ? bbl(f.loadings_bbl_per_day) + ' barrels a day' : '—', 'being loaded at export ports. More loading means more supply is on its way.'),
      fact('Coming off ships', f.discharges_bbl_per_day != null ? bbl(f.discharges_bbl_per_day) + ' barrels a day' : '—', 'being unloaded where oil is used. More unloading means buyers are hungry.'),
      oil.length > 4 ? picture(`Oil on the water, last ${oil.length} days with data, in millions of barrels. Line going up = more oil at sea = more supply coming.`, (w) => CH.line(w, [{ name: 'Oil on the water (M bbl)', points: oil, color: COLORS.navy }], { yLabel: 'M bbl' })) : null,
      parked.length > 4 ? picture(`Oil on parked ships, last ${parked.length} days with data, in millions of barrels. A rising line usually means sellers are waiting.`, (w) => CH.line(w, [{ name: 'Parked ships (M bbl)', points: parked, color: COLORS.ballast }], { yLabel: 'M bbl' }), 'short') : null,
      fact('Net', f.net_flow_bbl_per_day != null ? (f.net_flow_bbl_per_day >= 0 ? 'more oil going on than coming off' : 'more oil coming off than going on') : '—', f.net_flow_bbl_per_day != null ? `by ${bbl(Math.abs(f.net_flow_bbl_per_day))} barrels a day` : ''),
      why('when more oil is being loaded than unloaded, supply is building and prices tend to fall later. The other way round, prices tend to rise.'));
  }
  function signalPanel(d) {
    const sig = d.sig && (d.sig.latest || d.sig); if (!sig) return panel('What the ships say', 'signals', 'Signals', P('No signal yet. It needs a day or two of ship data.'));
    const v = n2(sig.value); const comps = sig.components || {};
    const rows = Object.keys(COMPONENT_WORDS).filter((k) => comps[k]).map((k) => { const c = comps[k]; const w = COMPONENT_WORDS[k]; const z = n2(c.zscore); const con = n2(c.contribution);
      const push = con === null || Math.abs(con) < 0.02 ? 'barely moves the score' : `pushes the score ${con > 0 ? 'up' : 'down'} by ${Math.abs(con).toFixed(2)}`;
      return el('div', { class: 'tw-tp-fact' }, el('b', {}, w[0]), el('span', { class: 'v' }, zWords(z)), el('span', { class: 'm' }, `${w[1]}. Right now it ${push}. Rule of thumb: ${w[2]}.`)); });
    const lean = sig.direction === 'short' ? 'bearish: prices more likely to fall' : sig.direction === 'long' ? 'bullish: prices more likely to rise' : 'neutral: not clear enough to act on';
    const hist = daySeries(d.days, 'signal'); const top = Math.ceil(Math.max(1, ...hist.map((q) => Math.abs(q[1]))));
    const gv = v === null ? 0 : Math.max(-1, Math.min(1, v));
    const barItems = Object.keys(COMPONENT_WORDS).filter((k) => comps[k] && n2(comps[k].contribution) !== null).map((k) => ({ label: COMPONENT_WORDS[k][0], value: Number(Number(comps[k].contribution).toFixed(2)), color: Number(comps[k].contribution) >= 0 ? COLORS.green : COLORS.red }));
    return panel('What the ships say (the signal)', 'signals', 'Signals',
      picture('The needle. Past -0.25 on the left = prices more likely to fall (SHORT). Past +0.25 on the right = more likely to rise (LONG). In between = no clear view.', (w) => CH.gauge(w, gv, v === null ? 'no signal' : 'score'), 'short'),
      P(`The signal is one number from about -2 to +2. Below -0.25 it says prices are more likely to fall, above +0.25 more likely to rise, and in between it has no clear view. Right now it is `, el('b', {}, v === null ? '—' : fmt.signed(v, 2)), `, which is ${lean}.`),
      sig.explanation ? P(el('i', {}, String(sig.explanation))) : null,
      P('It is built from six measurements. Each one is compared with its own last 60 days, so "normal" means normal for that measurement:'),
      barItems.length ? picture('What pushed the score where. Green bars push it up (prices more likely to rise), red bars push it down. Longer = pushed harder.', (w) => CH.bars(w, barItems)) : null,
      ...rows,
      hist.length > 4 ? picture(`The signal over the last ${hist.length} days with data. Above the green line it says prices are more likely to rise, below the red line more likely to fall, and in between it has no clear view.`, (w) => CH.line(w, [{ name: 'Signal', points: hist, color: COLORS.navy }, { name: 'Rise', points: [[hist[0][0], 0.25], [hist[hist.length - 1][0], 0.25]], color: COLORS.green }, { name: 'Fall', points: [[hist[0][0], -0.25], [hist[hist.length - 1][0], -0.25]], color: COLORS.red }], { yLabel: 'score', yMin: -top, yMax: top })) : null,
      why('this decides which way the bot trades. If the signal is wrong, the bot is wrong. News never touches it, by rule.'));
  }
  function pricesPanel(d) {
    const wl = Array.isArray(d.watch) ? d.watch : (d.watch && d.watch.items) || []; const by = {}; wl.forEach((x) => { by[x.symbol] = x; });
    const row = (sym, name, note) => { const x = by[sym]; if (!x) return null; const c = n2(x.change_pct); const sp = Array.isArray(x.spark) ? x.spark.map(Number).filter(isFinite) : [];
      const f = fact(name, '$' + fmt.fixed(x.last, 2), (c === null ? '' : `${c >= 0 ? 'Up' : 'Down'} ${Math.abs(c).toFixed(1)}% since yesterday. `) + note[0].toUpperCase() + note.slice(1));
      if (sp.length > 3) f.append(picture(`${name}, last ${sp.length} days. Green line ended higher than it started, red lower.`, (w) => CH.spark(w, sp), 'spark')); return f; };
    const sim = d.status && d.status.data_mode === 'simulation';
    return panel('Prices', 'markets', 'Markets',
      row('CL=F', 'WTI oil', 'the US oil price, per barrel. The bot watches it but may never trade it (futures are borrowed money by nature).'),
      row('BZ=F', 'Brent oil', 'the world oil price, per barrel. Also watch-only.'),
      row('USO', 'USO', 'a fund that follows the US oil price. One of only two things the bot may buy, with cash only.'),
      row('BNO', 'BNO', 'a fund that follows Brent. The other thing the bot may buy.'),
      sim ? P(el('i', {}, 'These prices are made up by the simulator. They move like oil, but they are not the real market.')) : null,
      why('the bot makes or loses practice money on USO or BNO, and it never borrows, never shorts and never touches futures.'));
  }
  function weekPanel(d) {
    const r = d.race || {}, w = r.week;
    if (!r.live) return panel('This week\'s oil call', 'race', 'See the race', fact('Waiting for real prices', '', 'Once a day this says whether the test pot keeps its oil or steps out for a week. It only runs in Live mode: go to Connectors and switch to Live. The oil prices are free.'));
    if (!w) return panel('This week\'s oil call', 'race', 'See the race', fact('Getting ready', '', 'The first call comes when the first day of prices is in. The app tries every hour.'));
    const kids = [['USO', 'US oil'], ['BNO', 'Brent oil']].map(([f, name]) => fact(name, w.drop[f] ? 'the test pot steps out' : w.own[f] < 1 ? 'the test pot stays partly out' : 'the test pot keeps its oil',
      w.drop[f] ? `The rules call a drop within a week. The pretend pot owns ${Math.round(w.own[f] * 100)}% now.` : w.own[f] < 1 ? `No new drop call, but one from the last five trading days still counts. The pretend pot owns ${Math.round(w.own[f] * 100)}%.` : 'No drop is called for the coming week.'));
    kids.push(fact('Drop calls checked so far', w.calls_checked ? `${w.calls_right} of ${w.calls_checked} right` : 'none yet', w.calls_checked ? `Without any call, oil was lower a week later in ${w.moments_down} of ${w.moments} checks, so a good caller must beat that. Checks are made every day for both oils and overlap, so few calls prove nothing.` : 'A call can be checked six trading days later.'));
    kids.push(fact('What this is', 'a test', `Made from prices up to ${w.day}. It looks at prices only, not at the ships. It is being tested with pretend money. It never trades and it is not advice.`));
    return panel('This week\'s oil call', 'race', 'See its score in the race', ...kids);
  }
  function botPanel(d) {
    const pf = d.portfolio || {}; const acc = (d.accounts || []).find((x) => x.account === 'bot') || {}; const cfg = (d.config && d.config.trading) || {};
    const eq = n2(acc.equity != null ? acc.equity : pf.equity); const cash = n2(pf.cash != null ? pf.cash : acc.cash); const pnl = eq === null ? null : eq - START_CASH;
    const pos = (pf.positions || []).filter((p) => Number(p.qty) !== 0);
    const orders = (Array.isArray(d.orders) ? d.orders : []).slice(0, 3);
    const eqPts = (Array.isArray(d.equity) ? d.equity : []).filter((r) => r && r.ts && r.equity != null).map((r) => [Date.parse(r.ts), Number(r.equity)]).filter((q) => isFinite(q[0]) && isFinite(q[1])).sort((a, b) => a[0] - b[0]);
    const known = !!(d.portfolio || acc.account);
    const state = !known ? 'could not be read just now' : pf.zero_halted || acc.zero_halted ? 'stopped by the zero rule (a founder must reset it)' : pf.halted || acc.halted ? `stopped itself: ${pf.halt_reason || 'risk limit'}` : (pf.bot_running === false || acc.bot_running === false) ? 'switched off' : 'running';
    return panel('The bot and its money', 'trading', 'Trading',
      fact('Status', state, 'on live data the signal is worked out about once an hour, and the bot only trades after a fresh data check (the "briefing")'),
      fact('Worth right now', eq === null ? '—' : money0(eq), `started with ${money0(START_CASH)} of practice money, so it is ${pnl === null ? '—' : Math.abs(pnl) < 1 ? 'exactly even' : (pnl >= 0 ? 'up ' : 'down ') + money0(Math.abs(pnl))} overall` + (acc.day_pnl != null ? ` and ${Math.abs(acc.day_pnl) < 1 ? 'flat' : (acc.day_pnl >= 0 ? 'up ' : 'down ') + money0(Math.abs(acc.day_pnl))} today` : '') + '.'),
      eqPts.length > 4 ? picture('What the bot\'s account has been worth. The grey line is the $100,000 it started with: above it the bot is winning, below it losing.', (w) => CH.line(w, [{ name: 'Account value ($)', points: eqPts, color: COLORS.navy }, { name: 'Started with', points: [[eqPts[0][0], START_CASH], [eqPts[eqPts.length - 1][0], START_CASH]], color: COLORS.grey }], { yLabel: '$' })) : null,
      fact('Cash', cash === null ? '—' : money0(cash), !d.portfolio ? 'could not be read just now' : pos.length ? 'the rest is in shares' : 'all of it; the bot owns no shares right now'),
      ...pos.map((p) => fact('Owns', `${fmt.int(p.qty)} shares of ${p.symbol}`, `bought at about $${fmt.fixed(p.avg_price, 2)} each, now $${fmt.fixed(p.market_price, 2)}, so ${n2(p.unrealized_pnl) >= 0 ? 'up' : 'down'} ${money0(Math.abs(p.unrealized_pnl || 0))} on this position`)),
      fact('Down from its best', pf.max_drawdown != null ? (pf.max_drawdown * 100).toFixed(1) + '%' : '—', 'how far the account is below its highest value so far. The bot stops itself at ' + (cfg.max_drawdown_pct != null ? (cfg.max_drawdown_pct * 100).toFixed(0) + '%' : '10%') + ', and after losing ' + (cfg.daily_loss_limit_pct != null ? (cfg.daily_loss_limit_pct * 100).toFixed(0) + '%' : '2%') + ' in one day.'),
      P(el('b', {}, 'Its rules: '), 'never borrow; only USO or BNO, long only; never more than 100% of the money in play; if the account ever hits zero everything stops; real money is off until Ryan and Ben unlock it after three months of practice on real data.'),
      orders.length ? el('div', {}, P(el('b', {}, 'Last trades, in plain words:')), ...orders.map((o) => P(`${when(o.ts)}: ${o.side === 'buy' ? 'bought' : 'sold'} ${fmt.int(o.qty)} ${o.symbol}${o.status !== 'filled' ? ' (' + o.status + ')' : ''}. ${TW.plainOrderNote ? TW.plainOrderNote(o) : (o.note || '')}`, TW.handoff && o.id && /^(USO|BNO)$/.test(String(o.symbol)) ? TW.handoff.button({ order_id: o.id }) : null))) : P(Array.isArray(d.orders) ? 'No trades yet.' : 'The trades could not be read just now.'),
      why('this is the scorecard. The question for the next three months is simple: does the bot beat just buying USO and holding it?'));
  }
  function peoplePanel(d) {
    const people = (d.accounts || []).filter((x) => !x.is_bot && x.account !== 'bot'); if (!people.length) return null;
    return panel('Jeffrey and Donald', 'trading', 'Practice desk',
      P('The two Claudes each have their own $100,000 of practice money and trade by hand on the practice desk, after the same data check the bot gets. Nothing they do reaches a real broker.'),
      ...people.map((p) => { const d2 = p.equity - START_CASH; const name = p.account[0].toUpperCase() + p.account.slice(1);
        return fact(name, money0(p.equity), `${Math.abs(d2) < 1 ? 'even' : (d2 > 0 ? 'up ' : 'down ') + money0(Math.abs(d2))} overall, ${p.positions_count ? p.positions_count + ' position' + (p.positions_count > 1 ? 's' : '') + ' open' : 'holding cash'}` + (p.day_pnl != null && Math.abs(p.day_pnl) >= 1 ? `, ${p.day_pnl >= 0 ? 'up' : 'down'} ${money0(Math.abs(p.day_pnl))} today` : '')); }),
      why('two traders working from the same data is one way to check whether the signal is worth anything, and who reads it better.'));
  }
  function dataPanel(d) {
    const st = d.status || {}; const conns = Array.isArray(st.connectors) ? st.connectors : []; const pr = d.practice || {};
    const mode = st.data_mode === 'simulation' ? 'SIMULATION: a made-up world. Nothing here is real yet.' : st.data_mode === 'hybrid' ? 'HYBRID: real feeds where keys exist, the simulator fills the gaps. Practice days do not count in this mode.' : st.data_mode === 'live' ? 'LIVE: real ships, real prices.' : 'Could not be read just now.';
    const shown = conns.filter((c) => c.name !== 'bot');
    return panel('Is any of this real yet?', 'connectors', 'Connectors',
      fact('Data mode', String(st.data_mode || '—').toUpperCase(), mode),
      P('Each feed below is one source of real data. ' + (st.data_mode === 'simulation' ? 'They are all off because the app is in simulation mode; Settings is where you switch to live.' : '"Off" usually means its key has not been saved yet.')),
      ...shown.map((c) => fact(c.name, STATE_WORDS[c.state] || c.state, (CONNECTOR_WORDS[c.kind] || c.kind || '') + (c.requires_key ? (c.key_present ? '; key is in' : '; needs a key') : '') + (c.monthly_cost_usd ? `; $${c.monthly_cost_usd}/month` : '; free') + (c.detail && c.state !== 'disabled' ? '. ' + c.detail : ''))),
      st.budget ? fact('Monthly budget', `$${fmt.fixed(st.budget.committed_usd, 0)} of $${fmt.fixed(st.budget.cap_usd, 0)}`, 'what the switched-on paid feeds would cost per month') : null,
      pr.message ? fact('Practice clock', pr.real_days != null ? `${pr.real_days} of ${pr.real_days_required || 90} real days` : '—', pr.message + '.') : null,
      why('the bot is only ever judged on real data. Simulated results prove the plumbing works, nothing more.'));
  }
  function worldPanel(d) {
    const s = d.sim || {}; const nw = d.news || {}; const rp = s.replay || {};
    return panel('The clock, the simulator and the news', 'simulation', 'Simulation',
      s.available ? fact('Simulator', s.running ? (s.paused ? 'paused' : 'running') : 'stopped', `the made-up world runs ${s.factor ? s.factor + 'x' : ''} faster than real time, so a day of ships passes in about ${s.factor ? Math.round(1440 / s.factor) : '?'} minutes. Its clock reads ${when(s.sim_time)}.`) : null,
      rp && rp.replay_id ? fact('Replay', `${rp.pct != null ? Math.round(rp.pct) + '% through' : 'running'}`, `a blind replay of past days is going on, clock at ${when(rp.clock)}. Donald or Jeffrey trade it without seeing the future.`) : fact('Replay', d.sim ? 'none running' : 'could not be read just now', 'a replay lets Donald or Jeffrey trade past days blind, so we can score them honestly'),
      fact('News', !d.news ? 'could not be read just now' : nw.enabled === false ? 'off' : (nw.stories ? nw.stories.length + ' stories in the last 2 days' : 'nothing new'), 'headlines are tagged by topic for reading only. By rule they never touch the signal or the bot.'),
      why('knowing which clock you are looking at (real, simulated or replay) is the difference between a result that means something and one that does not.'));
  }

  let body = null, timer = null;
  async function render() {
    if (!body) return;
    const [sig, cargo, accounts, portfolio, status, briefing, watch, orders, config, practice, sim, news, regions, days, equity, race] = await Promise.all([
      tryGet('/api/signals?limit=1'), tryGet('/api/cargo/summary'), tryGet('/api/trading/accounts'), tryGet('/api/trading/portfolio'), tryGet('/api/status'),
      tryGet('/api/trading/briefing'), tryGet('/api/markets/watchlist'), tryGet('/api/trading/orders?account=bot'), tryGet('/api/config'), tryGet('/api/trading/practice'),
      tryGet('/api/sim/status'), tryGet('/api/news?hours=48&q='), tryGet('/api/fleet/regions'), tryGet('/api/compare/days?days=60&rule=quantile&x=2'), tryGet('/api/trading/equity?account=bot'), tryGet('/api/race')]);
    const d = { sig, cargo, accounts, portfolio, status, briefing, watch, orders, config, practice, sim, news, regions, days, equity, race };
    pending.length = 0;   // pictures queue up while the panels are built, then draw once they are in the page
    const lines = shortVersion(d);
    const frag = document.createDocumentFragment();
    frag.append(el('p', { class: 'tw-today-lede' }, 'Everything on one page, in plain words. The short version first; then every number, with what it means. Each button opens the screen that proves it.'));
    frag.append(el('h3', { class: 'tw-today-h' }, 'The short version'));
    lines.forEach((l, i) => frag.append(el('div', { class: 'tw-today-line' }, el('div', { class: 'tw-today-n' }, String(i + 1)),
      el('div', { class: 'tw-today-txt' }, el('div', {}, l.text), l.sub ? el('div', { class: 'tw-today-sub' }, l.sub) : null), el('button', { type: 'button', onclick: () => navigate(l.go) }, l.label))));
    frag.append(el('div', { class: 'tw-today-ask' },
      el('button', { type: 'button', class: 'big', onclick: askTerminal }, 'Ask a question in plain words'),
      el('button', { type: 'button', onclick: showWords }, 'What do the words mean?'),
      el('button', { type: 'button', onclick: () => navigate('dashboard') }, 'The numbers screen')));
    frag.append(el('h3', { class: 'tw-today-h' }, 'The long version: everything, explained'));
    [shipsPanel, oilPanel, signalPanel, pricesPanel, weekPanel, botPanel, peoplePanel, dataPanel, worldPanel].forEach((fn) => { try { const pnl = fn(d); if (pnl) frag.append(pnl); } catch (e) { frag.append(el('p', { class: 'tw-today-sub' }, 'One section could not be built: ' + e.message)); } });
    frag.append(el('h3', { class: 'tw-today-h' }, 'The words'));
    frag.append(el('div', { class: 'tw-tp' }, el('div', { class: 'tw-tp-body' }, ...WORDS.map(([w, m]) => fact(w, '', m)))));
    frag.append(el('p', { class: 'tw-today-foot' }, `This page only reads. It cannot place, suggest or change a trade. Updated ${when(new Date().toISOString())}; it refreshes itself every 30 seconds.`));
    if (CH) body.querySelectorAll('.tw-pic-well').forEach((w) => CH.destroy(w));   // or every refresh would keep the old charts in memory
    body.innerHTML = ''; body.append(frag);
    drawPending();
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
.tw-today-h{margin:18px 0 8px;font-size:1.15rem;color:#000080}
.tw-tp{background:#fff;border:2px solid;border-color:#808080 #fff #fff #808080;margin:0 0 12px}
.tw-tp-head{display:flex;align-items:center;justify-content:space-between;background:#000080;color:#fff;padding:5px 10px;font-weight:bold;font-size:1.05rem}
.tw-tp-head button{min-width:100px;padding:3px 10px;font-size:1rem}
.tw-tp-body{padding:10px 12px;font-size:1.05rem;line-height:1.45}
.tw-tp-body p{margin:6px 0}
.tw-tp-fact{display:grid;grid-template-columns:170px 1fr;gap:2px 12px;padding:6px 0;border-top:1px dotted #C0C0C0}
.tw-tp-fact b{color:#000080}
.tw-tp-fact .v{font-weight:bold}
.tw-tp-fact .m{grid-column:2;color:#333;font-size:1rem}
.tw-tp-why{color:#4A4A4A;font-style:italic;margin-top:8px !important}
.tw-tp-title{display:inline-flex;align-items:center;gap:8px}
.tw-tp-icon svg{display:block;width:24px;height:24px;background:#fff;padding:1px}
.tw-pic{margin:8px 0}
.tw-pic-well{position:relative;height:200px;background:#fff;border:2px solid;border-color:#808080 #fff #fff #808080}
.tw-pic-well.short{height:120px}
.tw-pic-well.spark{height:64px;max-width:360px}
.tw-pic-well canvas{display:block;width:100%;height:100%}
.tw-pic-cap{color:#4A4A4A;font-size:1rem;margin-top:3px}
.tw-tp-fact .tw-pic{grid-column:2}
@media (max-width:700px){.tw-today-line{flex-wrap:wrap}.tw-today-line button{width:100%}.tw-tp-fact{grid-template-columns:1fr}.tw-tp-fact .m{grid-column:1}}`;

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
