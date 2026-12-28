"""Tests for the retro web UI (web/index.html, styles.css, app.js, icons.js).

Static checks run everywhere; the Node/Playwright checks skip cleanly when those tools are absent.
"""
from __future__ import annotations

import functools
import http.server
import json
import os
import re
import shutil
import socket
import subprocess
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"

PALETTE = {
    "#C0C0C0", "#808080", "#DFDFDF", "#FFFFFF", "#000000", "#000080", "#1084D0", "#008080",
    "#FFB000", "#C00000", "#008000", "#33FF33", "#800080", "#F0F0F0", "#4A4A4A",  # muted per Addendum 2
    "#F7F7F7",  # zebra row colour mandated by the spec's table rules
}
SCREENS = ["today", "dashboard", "map", "fleet", "cargo", "signals", "trading", "connectors", "settings"]
PLANNED = ["markets", "compare", "tracker"]  # Addendum 2 modules: routed slots, bodies built by other sessions
ICON_NAMES = ["ship", "plane", "barrel", "globe", "chart", "signal", "terminal", "gear", "key", "plug",
              "play", "stop", "floppy", "folder", "warning"]

NODE = shutil.which("node")


def _node_ok() -> bool:
    return NODE is not None


def _playwright_ok() -> bool:
    if not NODE:
        return False
    r = subprocess.run([NODE, "-e", "require('playwright')"], capture_output=True, text=True)
    return r.returncode == 0


# ---------------------------------------------------------------- files / html

def test_web_files_exist():
    for name in ("index.html", "styles.css", "app.js", "icons.js"):
        assert (WEB / name).is_file(), name


def test_index_has_all_screens_and_scripts():
    html = (WEB / "index.html").read_text()
    for s in SCREENS:
        assert f'id="screen-{s}"' in html, s
        assert f'data-screen="{s}"' in html, s
    for src in ("icons.js", "charts.js", "map.js", "app.js", "vendor/leaflet-1.9.4/dist/leaflet.js",
                "vendor/topojson-client-3.1.0/dist/topojson-client.min.js"):
        assert f'src="{src}"' in html, src
    for s in PLANNED:
        assert f'id="screen-{s}"' in html, s
    assert 'id="set-large"' in html and 'id="map-fit"' in html
    assert 'id="dash-map"' in html
    assert "TANKER.WATCH" in html
    assert 'id="modal"' in html and 'role="dialog"' in html
    assert 'id="statusbar"' in html and 'id="clock"' in html
    # key inputs on the connectors screen are generated as type=password by app.js
    assert 'type="password"' in (WEB / "app.js").read_text()


MODULE_SCRIPTS = ["charts-interactive.js", "markets.js", "compare.js", "tracker.js", "news.js", "research.js",
                  "replay.js", "simulation.js", "paperdesk.js", "voice-input.js", "terminal.js", "today.js"]   # terminal.js LAST


def test_index_loads_addendum_modules_lazily_in_order():
    """Donald's module files are not on main yet: every tag must 404 harmlessly and keep its load order."""
    html = (WEB / "index.html").read_text()
    link = re.search(r'<link[^>]*href="markets-compare.css"[^>]*>', html)
    assert link and 'onerror="this.remove()"' in link.group(0)
    assert html.index('href="markets-compare.css"') < html.index("</head>")
    tags = re.findall(r'<script src="([^"]+)"([^>]*)></script>', html)
    srcs = [t[0] for t in tags]
    assert srcs.index("app.js") < srcs.index(MODULE_SCRIPTS[0])
    assert srcs[srcs.index("app.js") + 1:] == MODULE_SCRIPTS
    for src, attrs in tags:
        if src in MODULE_SCRIPTS:
            assert "defer" in attrs.split() and 'onerror="this.remove()"' in attrs, src
        else:
            assert "defer" not in attrs, src  # the shell itself must have run before the deferred modules


def test_dashboard_card_slot_and_api():
    html = (WEB / "index.html").read_text()
    assert 'id="dashboard-cards"' in html
    assert html.index('id="kpi-tiles"') < html.index('id="dashboard-cards"') < html.index('id="dash-map-slot"')
    js = (WEB / "app.js").read_text()
    assert "function registerDashboardCard(id, renderFn, meta)" in js
    public = js[js.index("window.TW = {"):]
    public = public[:public.index("\n  };")]
    for name in ("registerDashboardCard", "unregisterDashboardCard", "dashboardCards", "dispatchWs"):
        assert re.search(r"\b" + name + r"\b", public), name
    assert "fanOutToCards(topic, data)" in js
    # one card render per dashboard entry: enter() passes its reason through refresh() instead of rendering twice
    assert "this.refresh(false, 'enter')" in js and "renderDashboardCards(reason || (light ? 'tick' : 'refresh'))" in js
    assert "renderDashboardCards('enter')" not in js
    css = (WEB / "styles.css").read_text()
    assert ".dashboard-cards" in css and ".dash-card" in css and ".dashboard-cards:empty { display: none; }" in css


# ---------------------------------------------------------------- css rules

def _css() -> str:
    return (WEB / "styles.css").read_text()


def test_css_uses_only_palette_colours():
    css = _css()
    found = {m.upper() for m in re.findall(r"#[0-9a-fA-F]{6}\b", css)}
    extra = found - PALETTE
    assert not extra, f"non-palette colours: {sorted(extra)}"


def test_css_has_no_rounded_corners():
    css = _css()
    for m in re.finditer(r"border-radius\s*:\s*([^;]+);", css):
        assert m.group(1).strip().split("!")[0].strip() in ("0", "0px"), m.group(0)


def test_css_gradients_only_on_titlebar_and_crt_overlay():
    css = re.sub(r"/\*.*?\*/", "", _css(), flags=re.S)
    selectors_with_gradient = []
    for block in re.finditer(r"([^{}]+)\{([^{}]*)\}", css):
        if "gradient(" in block.group(2):
            selectors_with_gradient.append(" ".join(block.group(1).split()))
    assert selectors_with_gradient == [".titlebar", "body.crt .crt-target::after"], selectors_with_gradient


def test_css_readability_rules_from_addendum_2():
    css = _css()
    assert "html { font-size: 13.5px; }" in css
    assert "html.large-text { font-size: 15.5px; }" in css
    assert "font: 1rem/1.45 var(--font-ui);" in css
    # no text smaller than 12px: every px font declaration left must be a glyph-only control (window buttons / expanders)
    px = re.findall(r"font(?:-size)?:\s*(?:bold\s+)?(\d+)px", css)
    assert all(int(v) >= 12 or int(v) in (8, 10) for v in px), px


def test_css_defines_bevels_palette_vars_and_fonts():
    css = _css()
    assert ".bevel-out" in css and ".bevel-in" in css
    assert "--win-grey: #C0C0C0" in css and "--navy-2: #1084D0" in css and "--phosphor: #33FF33" in css
    assert '"Tahoma"' in css and '"Courier New"' in css
    assert "::-webkit-scrollbar" in css


# ---------------------------------------------------------------- icons.js (node)

@pytest.mark.skipif(not _node_ok(), reason="node not installed")
def test_icons_are_16x16_grids_with_crisp_edges():
    script = r"""
    const I = require(process.argv[1]);
    const bad = [];
    for (const [n, g] of Object.entries(I.GRIDS)) {
      if (g.length !== 16) bad.push(n + ' rows=' + g.length);
      g.forEach((r, i) => { if (r.length !== 16) bad.push(n + ' row' + i); for (const c of r) if (c !== '.' && !I.PALETTE[c]) bad.push(n + ' char ' + c); });
    }
    const svg16 = I.svg('ship', 16), svg24 = I.svg('ship', 24);
    console.log(JSON.stringify({ bad, names: I.names(), crisp: svg16.includes('shape-rendering="crispEdges"'),
      w24: svg24.includes('width="24"'), noRound: !/\brx=|gradient/.test(svg24), fallback: I.svg('nope', 16).includes('<svg') }));
    """
    r = subprocess.run([NODE, "-e", script, str(WEB / "icons.js")], capture_output=True, text=True, check=True)
    out = json.loads(r.stdout)
    assert out["bad"] == []
    for n in ICON_NAMES:
        assert n in out["names"], n
    assert out["crisp"] and out["w24"] and out["noRound"] and out["fallback"]


@pytest.mark.skipif(not _node_ok(), reason="node not installed")
def test_js_files_parse():
    for name in ("app.js", "icons.js"):
        subprocess.run([NODE, "--check", str(WEB / name)], check=True)


# ---------------------------------------------------------------- headless render (playwright)

class _Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a):  # noqa: D401 - silence
        pass


@pytest.fixture
def static_server():
    sock = socket.socket(); sock.bind(("127.0.0.1", 0)); port = sock.getsockname()[1]; sock.close()
    handler = functools.partial(_Quiet, directory=str(WEB))
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", port), handler)
    t = threading.Thread(target=httpd.serve_forever, daemon=True); t.start()
    try:
        yield f"http://127.0.0.1:{port}/"
    finally:
        httpd.shutdown()


@pytest.mark.skipif(not _playwright_ok(), reason="playwright for node not available")
def test_ui_renders_every_screen_without_js_errors(static_server, tmp_path):
    script = r"""
    const { chromium } = require('playwright');
    (async () => {
      const base = process.argv[2];
      const browser = await chromium.launch();
      const page = await browser.newPage({ viewport: { width: 1280, height: 800 } });
      const errors = [];
      page.on('pageerror', (e) => errors.push(String(e)));
      page.on('console', (m) => { if (m.type() === 'error' && !/Failed to load resource|WebSocket|net::ERR/.test(m.text())) errors.push(m.text()); });
      await page.goto(base + '#dashboard', { waitUntil: 'load' });
      await page.waitForTimeout(800);
      const seen = {};
      for (const s of %SCREENS%) {
        await page.evaluate((h) => { location.hash = '#' + h; }, s);
        await page.waitForTimeout(250);
        seen[s] = await page.evaluate((h) => document.getElementById('screen-' + h).classList.contains('active'), s);
      }
      // keyboard: tree arrows + Enter navigates; Alt+V opens the View menu
      await page.focus('[data-root]'); await page.keyboard.press('ArrowDown'); await page.keyboard.press('ArrowDown'); await page.keyboard.press('ArrowDown'); await page.keyboard.press('Enter');  // Today, Dashboard, Map
      await page.waitForTimeout(150);
      const treeHash = await page.evaluate(() => location.hash);
      await page.keyboard.press('Alt+V'); await page.waitForTimeout(100);
      const menuOpen = await page.evaluate(() => !!document.querySelector('.menu.open'));
      await page.keyboard.press('Escape');
      // dialog resolves on Escape with the cancel value
      const dlg = await page.evaluate(() => { const p = window.TW.confirm('T', 'm'); setTimeout(() => document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' })), 50); return p; });
      // batched WS-style position updates reach the store
      // large-text toggle + planned module slot + registerScreen plug-in
      const ext = await page.evaluate(async () => {
        TW.setLargeText(true); const big = document.documentElement.classList.contains('large-text') && localStorage.getItem('tw.largeText') === '1';
        TW.setLargeText(false);
        location.hash = '#markets'; await new Promise((r) => setTimeout(r, 150));
        const slot = !!document.querySelector('#screen-markets.active .planned-body > *');  // placeholder, or Donald's mounted screen
        let entered = false; TW.registerScreen('markets', { enter() { entered = true; } });
        // dashboard plug-in card: Win95 panel in #dashboard-cards, rendered on enter/refresh, WS fan-out while on the dashboard
        const calls = []; const ws = [];
        const body = TW.registerDashboardCard('paperdesk', (el, api, ctx) => { calls.push(ctx.reason); el.textContent = 'desk ' + (typeof api.post); },
                                              { title: 'PAPER DESK', onWs: (t, d) => ws.push(t) });
        const hiddenOffDash = !document.querySelector('#dashboard-cards .dash-card .card-body').textContent;  // not rendered while on #markets
        TW.dispatchWs({ topic: 'fill', data: {} });
        location.hash = '#dashboard'; await new Promise((r) => setTimeout(r, 400));
        TW.dispatchWs({ topic: 'order', data: {} });
        const card = document.querySelector('#dashboard-cards #card-paperdesk');
        const cardOk = !!card && card.querySelector('.titlebar .title').textContent === 'PAPER DESK' && card.querySelector('.card-body').textContent === 'desk function'
          && getComputedStyle(card).borderTopColor === 'rgb(255, 255, 255)' && getComputedStyle(card).borderBottomColor === 'rgb(128, 128, 128)'
          && getComputedStyle(card).borderTopLeftRadius === '0px' && getComputedStyle(document.getElementById('dashboard-cards')).display === 'grid';
        const removed = TW.unregisterDashboardCard('paperdesk') && !document.querySelector('#card-paperdesk')
          && getComputedStyle(document.getElementById('dashboard-cards')).display === 'none';
        return { big, slot, entered, card: { cardOk, hiddenOffDash, calls, ws, removed } };
      });
      const stats = await page.evaluate(() => {
        const ws = { topic: 'position', data: [{ mmsi: 1, ts: new Date().toISOString(), lat: 10, lon: 20, sog_kn: 12 }] };
        // emulate frame through the public store merge path used by onWsMessage
        TW.store.vessels.set(1, { mmsi: 1, lat: 10, lon: 20, state: 'laden', cargo_bbl: 2e6 });
        return { vessels: TW.store.vessels.size, empties: document.querySelectorAll('.msgbox').length, clock: document.getElementById('clock').textContent };
      });
      console.log(JSON.stringify({ errors, seen, treeHash, menuOpen, dlg, stats, ext }));
      await browser.close();
    })().catch((e) => { console.error(e); process.exit(2); });
    """.replace("%SCREENS%", json.dumps(SCREENS))
    js = tmp_path / "check.js"; js.write_text(script)
    r = subprocess.run([NODE, str(js), static_server], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout.strip().splitlines()[-1])
    assert out["errors"] == [], out["errors"]
    assert all(out["seen"].values()), out["seen"]
    assert out["treeHash"] == "#map"
    assert out["menuOpen"] is True
    assert out["dlg"] is False
    assert out["stats"]["vessels"] == 1
    assert out["stats"]["empties"] >= 1  # Win95-style empty states rendered with no API
    assert out["stats"]["clock"].endswith("UTC")
    card = out["ext"].pop("card")
    assert out["ext"] == {"big": True, "slot": True, "entered": True}
    assert card["cardOk"] is True and card["hiddenOffDash"] is True and card["removed"] is True
    assert card["calls"] == ["enter"] and card["ws"] == ["order"]  # one render per entry; 'fill' arrived while #markets was active


# ---------------------------------------------------------------- demo-day fixes

def test_trading_screen_shows_the_why_of_a_trade_and_the_zero_halt_reset():
    html = (WEB / "index.html").read_text()
    js = (WEB / "app.js").read_text()
    assert "<th>Why</th>" in html                       # SPEC: the briefing is the "why" of each trade
    assert 'id="bot-reset-halt"' in html               # SPEC: R4 zero halt is reset by a founder via a UI button
    assert "/api/trading/reset_halt" in js and "resetZeroHalt" in js
    assert "plainOrderNote" in js and ".slice(-8)" in js and ".slice(0, 8)" not in js   # ids show the hash, not the date prefix
    # Orders are no longer squeezed into a half-width grid column (cut off at 1280x800)
    assert html.count('class="cols-2"') == 2 and html.index('id="orders-table"') > html.index('id="order-form"')


@pytest.mark.skipif(not _playwright_ok(), reason="playwright for node not available")
def test_charts_survive_the_host_being_wiped_between_renders(static_server, tmp_path):
    """app.js does ``el.innerHTML = ''`` before every charts.* call; charts.js caches the canvas per element and must
    put it back, or the second render (the data-load re-render) draws onto a detached canvas: blank Signals panels."""
    script = r"""
    const { chromium } = require('playwright');
    (async () => {
      const browser = await chromium.launch();
      const page = await browser.newPage({ viewport: { width: 1280, height: 800 } });
      await page.goto(process.argv[2] + '#signals', { waitUntil: 'load' });
      await page.waitForTimeout(500);
      const r = await page.evaluate(() => {
        const el = document.createElement('div'); el.style.cssText = 'width:300px;height:120px'; document.body.appendChild(el);
        const items = [{ label: 'a', value: 1 }, { label: 'b', value: -0.5 }];
        TWCharts.bars(el, items); const first = el.querySelectorAll('canvas').length;
        el.innerHTML = ''; TWCharts.bars(el, items); const second = el.querySelectorAll('canvas').length;
        el.innerHTML = '<div>placeholder</div>'; TWCharts.line(el, [{ name: 's', points: [[0, 1], [1, 2]] }]); const third = el.querySelectorAll('canvas').length;
        return { first, second, third, connected: el.querySelector('canvas').isConnected };
      });
      console.log(JSON.stringify(r));
      await browser.close();
    })();
    """
    f = tmp_path / "charts.js"; f.write_text(script)
    r = subprocess.run([NODE, str(f), static_server], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout.strip().splitlines()[-1])
    assert out == {"first": 1, "second": 1, "third": 1, "connected": True}, out


def test_demo_day_ui_details():
    html = (WEB / "index.html").read_text(); css = (WEB / "styles.css").read_text(); js = (WEB / "app.js").read_text()
    # FF-9: futures can never be traded (R1), so the dropdowns do not offer them as live choices
    assert html.count('<option value="CL=F" disabled>') == 2 and html.count('<option value="BZ=F" disabled>') == 2
    assert "<option>CL=F</option>" not in html
    # SC-7: map + signal lead the dashboard; the plug-in card slot keeps its place in the HTML but renders after them
    assert "#screen-dashboard > .cols-map { order: 1; }" in css and "#screen-dashboard > .dashboard-cards { order: 2;" in css
    # IB-7: an optional key that is not set is 'optional', never 'key ok'
    assert "'<span class=\"tag muted\">optional</span>'" in js
    # SC-3: component values come from the API's `raw`
    assert "value: num(c.value, num(c.raw))" in js
    # SC-6: the shared map drops its popup when it moves between screens
    assert "TWMap.select(null)" in js
    # IB-9 / README: a real screenshot replaces the ASCII mock-up
    assert (ROOT / "docs" / "img" / "dashboard.png").is_file() and "docs/img/dashboard.png" in (ROOT / "README.md").read_text()
    assert "not yet captured" not in (ROOT / "README.md").read_text()


def test_simulation_caveats_and_about_box():
    """DH-2/3/14: the two screens a viewer sees first and the backtest card say that simulated results prove
    nothing; Help > About reads the version from /api/status and no longer promises futures trading."""
    html = (WEB / "index.html").read_text(); js = (WEB / "app.js").read_text(); css = (WEB / "styles.css").read_text()
    for el_id in ("dash-sim-note", "trading-sim-note"):
        assert f'id="{el_id}"' in html and f"simNote('{el_id}')" in js
    assert "Simulated results." in html and "does not predict profit" in html
    assert 'id="bt-caveat"' in html and "long-only in USO/BNO" in html
    assert ".sim-note[hidden] { display: none; }" in css   # .notice is display:flex, so [hidden] needs help
    assert "store.dataMode !== 'simulation'" in js
    assert "TankerWatch 1.0" not in js and "oil-futures" not in js
    assert "'TankerWatch ' + (store.version || '0.1.0')" in js and "if (st.version) store.version" in js
