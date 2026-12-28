/* News screen: oil headlines collected by the app itself. Adds its own page to the shell through TW.registerScreen. */
(function () {
  'use strict';
  const TOPICS = {opec: 'OPEC', conflict: 'Conflict', sanctions: 'Sanctions', stocks: 'Oil stocks', outage: 'Outages', shipping: 'Shipping', demand: 'Demand'};
  const SPANS = {24: '24 hours', 48: '2 days', 168: '7 days', 720: '30 days'};
  const CSS = `.tw-nw{color:#000;font:1rem/1.45 Tahoma,Verdana,"MS Sans Serif","Segoe UI",sans-serif;background:#F0F0F0;padding:10px;display:flex;flex-direction:column;gap:10px}
.tw-nw *{box-sizing:border-box;border-radius:0}.tw-nw [hidden]{display:none!important}
.tw-nw-bar{display:flex;flex-wrap:wrap;gap:8px 12px;align-items:center}
.tw-nw select,.tw-nw input{font:inherit;color:#000;background:#fff;border:2px solid;border-color:#808080 #fff #fff #808080;padding:3px 5px;min-width:0;height:auto}
.tw-nw ul{list-style:none;margin:0;padding:0;background:#fff;border:2px solid;border-color:#808080 #fff #fff #808080}
.tw-nw li{display:grid;grid-template-columns:7.2em 1fr;gap:2px 12px;padding:8px 10px;border-bottom:1px solid #C0C0C0}.tw-nw li:last-child{border:0}
.tw-nw a{color:#000080;overflow-wrap:anywhere}.tw-nw a:visited{color:#5A005A}.tw-nw a:focus-visible{outline:1px dotted #000}
.tw-nw .lean{font-weight:bold}.tw-nw .up{color:#006000}.tw-nw .down{color:#A00000}.tw-nw .muted{color:#4A4A4A}
.tw-nw .note{background:#FFB000;padding:4px 9px}
@media(max-width:560px){.tw-nw li{grid-template-columns:1fr}}`;
  let S = null;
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
  const when = ts => `${ts.slice(5, 10)} ${ts.slice(11, 16)}`;
  const want = {hours: '48', topic: '', q: ''};

  function mount(root) {
    unmount();
    if (!document.getElementById('tw-news-css')) document.head.append(h('style', {id: 'tw-news-css'}, CSS));
    const s = S = {root, req: 0, wait: 0};
    s.hours = h('select', {onchange: () => { want.hours = s.hours.value; load(); }}, Object.entries(SPANS).map(([k, t]) => h('option', {value: k}, t)));
    s.topic = h('select', {onchange: () => { want.topic = s.topic.value; load(); }}, h('option', {value: ''}, 'All topics'), Object.entries(TOPICS).map(([k, t]) => h('option', {value: k}, t)));
    s.q = h('input', {type: 'search', placeholder: 'Word in headline', 'aria-label': 'Search headlines', maxlength: 100,
      oninput: () => { want.q = s.q.value; clearTimeout(s.wait); s.wait = setTimeout(load, 250); }});
    s.note = h('div', {class: 'note', role: 'status', hidden: true});
    s.count = h('div', {class: 'muted'});
    s.list = h('ul');
    root.replaceChildren(h('div', {class: 'tw-nw'}, h('div', {class: 'tw-nw-bar'}, h('label', {}, 'Show ', s.hours), s.topic, s.q), s.note, s.count, s.list,
      h('div', {class: 'muted'}, 'Up and down are keyword guesses from the headline alone. They are not part of the trading signal. Times in UTC.')));
    s.timer = setInterval(load, 60000);
    return load();
  }
  function unmount() { if (S) { clearInterval(S.timer); clearTimeout(S.wait); S.root.replaceChildren(); S = null; } }

  async function load() {
    const s = S;
    if (!s) return;
    const id = ++s.req;
    s.hours.value = want.hours; s.topic.value = want.topic; if (s.q.value !== want.q) s.q.value = want.q;
    let d;
    try {
      const r = await fetch(`/api/news?hours=${want.hours}${want.topic ? `&topic=${want.topic}` : ''}&q=${encodeURIComponent(want.q.trim())}`);
      if (!r.ok) throw new Error(`Request failed (${r.status})`);
      d = await r.json();
    } catch (e) { if (S === s && id === s.req) { s.note.hidden = false; s.note.textContent = `Could not load the news. ${e.message}`; } return; }
    if (S !== s || id !== s.req) return;
    s.note.hidden = d.enabled && !d.stale;
    s.note.textContent = d.data_mode === 'simulation' ? 'The app is on made-up data, so the news reader is off. It starts when you switch to live data in Settings.'
      : !d.enabled ? 'The news reader is switched off in Settings.'
      : d.checked ? `No news source has answered since ${when(d.checked)} UTC, so this list may be out of date.` : 'Waiting for the first news check.';
    if (d.replay) { s.note.hidden = false; s.note.textContent = `Replay running: news is shown as of ${when(d.clock)} UTC. Nothing later is shown.`; }   /* blind replay: the list stops at the replay clock */
    s.count.textContent = d.stories.length ? `${d.stories.length} ${d.stories.length === 1 ? 'story' : 'stories'}. Headlines pointing to higher oil: ${d.lean.up}, lower: ${d.lean.down}, unclear: ${d.lean.unclear}.` : '';
    s.list.replaceChildren(...(d.stories.length ? d.stories.map(n => h('li', {}, h('span', {class: 'muted'}, when(n.ts)),
      h('div', {}, h('a', {href: /^https?:\/\//.test(n.url) ? n.url : null, target: '_blank', rel: 'noopener noreferrer'}, n.title),
        h('div', {class: 'muted'}, [n.source, ...n.topics.map(t => TOPICS[t] || t)].join(' · '),
          n.lean ? h('span', {class: `lean ${n.lean > 0 ? 'up' : 'down'}`}, n.lean > 0 ? ' ▲ higher' : ' ▼ lower') : null)))) : [h('li', {}, h('span'), 'No stories match.')]));
  }
  /** Used by the command bar: show({topic, q, hours}) */
  function show(opts) { Object.assign(want, {hours: '48', topic: '', q: ''}, opts); return load(); }
  const onMessage = topic => { if (topic === 'news') load(); };

  (window.TWScreens = window.TWScreens || {}).news = {title: 'TANKER.WATCH / NEWS', mount, unmount, onMessage, show};
  if (window.TW && window.TW.registerScreen) {
    if (!document.getElementById('screen-news')) {
      const after = document.getElementById('screen-tracker') || document.querySelector('.screen:last-of-type');
      after.after(h('section', {class: 'screen', id: 'screen-news', 'data-screen': 'news', 'aria-labelledby': 'h-news'},
        h('header', {class: 'module-header'}, h('h2', {id: 'h-news'}, 'TANKER.WATCH/NEWS')), h('div', {class: 'planned-body'})));
    }
    window.TW.registerScreen('news', {init() {}, enter() { return mount(document.querySelector('#screen-news .planned-body')); }, leave: unmount, refresh: load, onWs: onMessage},
      {label: 'News', icon: 'list', key: 'W'});
  }
})();
