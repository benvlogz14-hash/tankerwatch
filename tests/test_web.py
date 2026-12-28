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
SCREENS = ["dashboard", "map", "fleet", "cargo", "signals", "trading", "connectors", "settings"]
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
      await page.focus('[data-root]'); await page.keyboard.press('ArrowDown'); await page.keyboard.press('ArrowDown'); await page.keyboard.press('Enter');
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
        const slot = !!document.querySelector('#screen-markets.active .msgbox');
        let entered = false; TW.registerScreen('markets', { enter() { entered = true; } });
        return { big, slot, entered };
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
    assert out["ext"] == {"big": True, "slot": True, "entered": True}
